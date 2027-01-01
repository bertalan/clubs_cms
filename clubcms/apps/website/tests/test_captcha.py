"""Turnstile and hCaptcha on the contact form and on the newsletter subscription."""

import re
import threading
import time

import httpx
import pytest
from django.core.exceptions import ValidationError
from wagtail.models import Page, Site

from apps.factories import ContactPageFactory, NewsletterSubscriptionFactory
from apps.website import captcha
from apps.website.blocks.content import NewsletterSignupBlock
from apps.website.models import (
    ContactMessage,
    HomePage,
    NewsletterPage,
    NewsletterSubscription,
    SiteSettings,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

VISITOR = "ada@example.org"
SECRET = "the-secret-key"
SITE_KEY = "the-site-key"
REFUSED = "The anti-spam check was not passed or has expired."
FIELD = {"turnstile": "cf-turnstile-response", "hcaptcha": "h-captcha-response"}
HOST = {"turnstile": "challenges.cloudflare.com", "hcaptcha": "js.hcaptcha.com"}
PASSED = {"success": True}


def failed(*codes):
    return {"success": False, "error-codes": list(codes)}


class Service:
    """Turnstile or hCaptcha, without the network."""

    def __init__(self):
        self.requests = []
        self.answer(PASSED)

    def answer(self, content, status=200):
        self.next = content, status

    def post(self, url, *, data, timeout):
        assert timeout
        self.requests.append((url, data))
        content, status = self.next
        if isinstance(content, Exception):
            raise content
        kind = "text" if isinstance(content, str) else "json"
        return httpx.Response(status, **{kind: content})


@pytest.fixture
def service(monkeypatch):
    service = Service()
    monkeypatch.setattr(captcha.httpx, "post", service.post)
    return service


@pytest.fixture
def choose(service):
    def save(provider, site_key=SITE_KEY, secret_key=SECRET):
        site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        site_settings.email = "club@example.com"
        site_settings.captcha_provider = provider
        site_settings.captcha_site_key = site_key
        site_settings.captcha_secret_key = secret_key
        site_settings.save()
        return site_settings

    return save


@pytest.fixture(params=["turnstile", "hcaptcha"])
def provider(request, choose):
    choose(request.param)
    return request.param


class Contact:
    def __init__(self, client):
        self.client = client
        self.url = ContactPageFactory().url

    def send(self, **changes):
        data = {
            "name": "Ada Rossi",
            "email": VISITOR,
            "message": "Can I join you?",
            "form_ts": str(int(time.time()) - 60),
        } | changes
        return self.client.post(self.url, data)

    def done(self):
        return ContactMessage.objects.filter(email=VISITOR).exists()


class Subscription(Contact):
    def __init__(self, client):
        self.client = client
        self.url = newsletter_page().url + "subscribe/"

    def done(self):
        return NewsletterSubscription.objects.filter(email=VISITOR).exists()


def newsletter_page():
    # The factories have no home page, the only parent of this type.
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="captcha-home"))
    Site.objects.filter(is_default_site=True).update(root_page=home)
    Site.clear_site_root_paths_cache()
    return home.add_child(instance=NewsletterPage(title="Newsletter", slug="newsletter"))


@pytest.fixture(params=[Contact, Subscription], ids=["contact", "newsletter"])
def form(request, client):
    return request.param(client)


def html_of(response):
    return response.content.decode()


def external_scripts(html):
    hosts = re.findall(r'<script[^>]+src="https://([^/"]+)', html)
    return [host for host in hosts if host in HOST.values()]


# ---------------------------------------------------------------------------
# The option is off
# ---------------------------------------------------------------------------


def test_without_the_option_no_external_service_is_used(form, choose, service):
    choose("honeypot")

    html = html_of(form.client.get(form.url))
    form.send()

    assert external_scripts(html) == []
    assert SITE_KEY not in html
    assert service.requests == []
    assert form.done()


@pytest.mark.parametrize("missing", ["site_key", "secret_key"])
def test_without_both_keys_the_other_protections_stay(form, choose, service, caplog, missing):
    choose("turnstile", **{missing: ""})

    html = html_of(form.client.get(form.url))

    assert external_scripts(html) == []
    assert "key" in "".join(r.getMessage() for r in caplog.records if r.levelname == "ERROR")
    form.send(form_ts=str(int(time.time())))
    assert not form.done()
    form.send()
    assert form.done()
    assert service.requests == []


# ---------------------------------------------------------------------------
# The option is on
# ---------------------------------------------------------------------------


def test_the_form_shows_the_check(form, provider):
    html = html_of(form.client.get(form.url))

    assert external_scripts(html) == [HOST[provider]]
    widget = html[html.index("<form", html.index("csrfmiddlewaretoken") - 600) :]
    widget = widget[: widget.index("</form>")]
    assert f'data-sitekey="{SITE_KEY}"' in widget
    assert "<noscript>" in widget
    assert SECRET not in html


def test_who_passes_the_check_goes_on(form, provider, service):
    form.send(**{FIELD[provider]: "good-token"})

    assert form.done()
    [(url, data)] = service.requests
    assert url.startswith("https://") and url.endswith("/siteverify")
    assert data["secret"] == SECRET
    assert data["response"] == "good-token"
    # Our request does not tell who the visitor is.
    assert VISITOR not in str(data) and "remoteip" not in data


@pytest.mark.parametrize(
    "answer, status",
    [
        (failed("invalid-input-response"), 200),
        (failed("timeout-or-duplicate"), 200),
        (failed("expired-input-response"), 200),
        (failed("sitekey-secret-mismatch"), 200),
        (failed("bad-request"), 400),
        (failed(), 200),
        ("<html>Forbidden</html>", 403),
    ],
)
def test_who_does_not_pass_is_told_and_can_try_again(form, provider, service, answer, status):
    service.answer(answer, status)

    response = form.send(**{FIELD[provider]: "bad-token"})

    assert not form.done()
    assert response.status_code == 200
    html = html_of(response)
    assert REFUSED in html
    assert VISITOR in html  # what the visitor wrote is still there
    assert external_scripts(html) == [HOST[provider]]


def test_the_check_cannot_be_skipped(form, provider, service):
    """Without an answer of the visitor the service says so, if it works."""
    service.answer(failed("missing-input-response"))

    response = form.send()

    assert not form.done()
    assert REFUSED in html_of(response)


def test_an_answer_that_is_too_long_is_not_forwarded(form, provider, service):
    form.send(**{FIELD[provider]: "x" * (captcha.MAX_TOKEN_LENGTH + 1)})

    assert not form.done()
    assert service.requests == []


# ---------------------------------------------------------------------------
# The service gives no verdict: the other protections decide
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer, status",
    [
        (httpx.ConnectError("no route"), 0),
        (httpx.ReadTimeout("slow"), 0),
        ("<html>Bad gateway</html>", 502),
        ("", 200),
        ([], 200),
        (failed("internal-error"), 200),
        (failed("invalid-input-secret"), 400),
    ],
    ids=["no-server", "slow", "502", "empty", "list", "internal", "wrong-secret"],
)
def test_without_a_verdict_the_visitor_goes_on(form, provider, service, caplog, answer, status):
    service.answer(answer, status)

    form.send()

    assert form.done()
    [record] = [r for r in caplog.records if r.name == captcha.__name__]
    assert record.levelname == "ERROR"
    assert record.exc_info is None
    assert VISITOR not in caplog.text and SECRET not in caplog.text


TOO_FAST = object()


@pytest.mark.parametrize(
    "changes",
    [{"website": "https://spam.example"}, {"form_ts": TOO_FAST}, {"email": "x"}],
    ids=["bot", "too-fast", "mistake"],
)
def test_the_other_protections_come_first(form, provider, service, changes):
    """The answer of a visitor is valid only once: a mistake must not use it up."""
    service.answer(httpx.ConnectError("no route"))
    if changes.get("form_ts") is TOO_FAST:
        # Read the clock here: the parameters are built when the run starts.
        changes = {"form_ts": str(int(time.time()))}

    form.send(**changes)

    assert not form.done()
    assert service.requests == []


def test_the_limit_of_messages_stays(client, provider, service):
    form = Contact(client)

    for _attempt in range(7):
        form.send(**{FIELD[provider]: "good-token"})

    assert ContactMessage.objects.count() == 5


# ---------------------------------------------------------------------------
# Pages without such a form
# ---------------------------------------------------------------------------


def test_the_script_is_only_where_the_form_is(client, provider):
    contact = ContactPageFactory()
    thanks = html_of(client.get(f"{contact.url}?sent=1"))
    SiteSettings.objects.update(email="")
    closed = html_of(client.get(contact.url))
    page = newsletter_page()

    assert external_scripts(thanks) == external_scripts(closed) == []
    for route in ("", "unsubscribe/"):
        assert external_scripts(html_of(client.get(page.url + route))) == []


def test_unsubscribing_needs_no_check(client, provider, service, run_jobs, mailoutbox):
    NewsletterSubscriptionFactory(email=VISITOR)

    client.post(
        newsletter_page().url + "unsubscribe/",
        {"email": VISITOR, "form_ts": str(int(time.time()) - 60)},
    )
    run_jobs()

    assert [message.to for message in mailoutbox] == [[VISITOR]]
    assert service.requests == []


def test_the_sign_up_box_leads_to_the_form(client, provider, service):
    """The box is on pages like the home, which must not load the external script."""
    form = Subscription(client)
    box = NewsletterSignupBlock()
    html = box.render(box.to_python({"heading": "News"}))
    assert external_scripts(html) == []
    assert f'action="{form.url}"' in html

    response = client.post(form.url, {"email": VISITOR})

    html = html_of(response)
    assert not form.done()
    assert "One more step" in html
    assert "correct the errors" not in html
    assert f'value="{VISITOR}"' in html
    [form_ts] = re.findall(r'name="form_ts" value="(\d+)"', html)
    assert service.requests == []

    form.send(form_ts=str(int(form_ts) - 60), **{FIELD[provider]: "good-token"})
    assert form.done()


# ---------------------------------------------------------------------------
# Site Settings
# ---------------------------------------------------------------------------


def errors_of(site_settings):
    with pytest.raises(ValidationError) as caught:
        site_settings.full_clean()
    return caught.value.message_dict


def test_the_settings_ask_for_both_keys(choose, provider, service):
    site_settings = choose(provider, site_key="", secret_key="")

    assert set(errors_of(site_settings)) == {"captcha_site_key", "captcha_secret_key"}
    assert service.requests == []


def test_the_settings_refuse_a_secret_that_the_service_does_not_know(choose, provider, service):
    site_settings = choose(provider)
    service.answer(failed("invalid-input-secret"), 400)

    assert set(errors_of(site_settings)) == {"captcha_secret_key"}


@pytest.mark.parametrize("answer", [failed("invalid-input-response"), httpx.ConnectError("x")])
def test_the_settings_can_be_saved(choose, provider, service, answer):
    service.answer(answer)

    choose(provider).full_clean()


def test_the_settings_without_an_external_service_ask_nothing(choose, service):
    choose("honeypot", site_key="", secret_key="").full_clean()

    assert service.requests == []


def test_the_settings_say_who_receives_the_address(choose):
    help_text = str(SiteSettings._meta.get_field("captcha_provider").help_text)

    assert "external services" in help_text and "IP address" in help_text


# ---------------------------------------------------------------------------
# A slow service, or a visitor who tries again and again
# ---------------------------------------------------------------------------


def test_a_service_that_never_ends_its_answer_does_not_hold_the_site(
    form, provider, monkeypatch, caplog
):
    """httpx counts the time of each step, and a slow answer can have many steps."""
    released = threading.Event()
    monkeypatch.setattr(captcha, "TOTAL_SECONDS", 0.2)
    monkeypatch.setattr(captcha.httpx, "post", lambda *args, **kwargs: released.wait(10))
    before = time.monotonic()

    form.send(**{FIELD[provider]: "good-token"})

    assert time.monotonic() - before < 5
    released.set()
    assert form.done()
    assert "gave no answer" in caplog.text


def test_too_many_attempts_do_not_reach_the_service(form, provider, service, monkeypatch):
    monkeypatch.setattr(captcha, "RATE_LIMITS", {"captcha": "2/h/ip"})
    service.answer(failed("invalid-input-response"))

    for _attempt in range(4):
        response = form.send(**{FIELD[provider]: "bad-token"})

    assert len(service.requests) == 2
    assert "Too many attempts." in html_of(response)
    # Also with a good answer: the limit is not a way around the check.
    service.answer(PASSED)
    form.send(**{FIELD[provider]: "good-token"})
    assert not form.done()
