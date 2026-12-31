"""The keys of outside services in the admin: what the page shows, keeps and removes."""

import json
import re

import httpx
import pytest
from django.test import Client
from django.urls import reverse
from wagtail.models import ModelLogEntry, Site

from apps.core.tests.browser_page import BrowserPage
from apps.factories import ClubUserFactory
from apps.website import captcha
from apps.website.models import PaymentSettings, SiteSettings

pytestmark = pytest.mark.django_db

KEY = "sk_live_51HfT-example-wxyz"
NEW_KEY = "sk_live_a-new-key-that-is-long"
STRIPE = "stripe_live_secret_key"
CAPTCHA = "captcha_secret_key"

UNREADABLE = "The site can no longer read the saved key"
NOT_SAVED = "The key you typed was not saved"


@pytest.fixture
def site():
    return Site.objects.get(is_default_site=True)


@pytest.fixture
def admin():
    client = Client()
    client.force_login(ClubUserFactory(is_superuser=True))
    return client


class Page:
    """The page of one of the two settings, used as a browser does."""

    def __init__(self, client, model, site):
        self.client = client
        self.address = reverse(
            "wagtailsettings:edit", args=["website", model._meta.model_name, site.pk]
        )

    def open(self):
        response = self.client.get(self.address)
        assert response.status_code == 200
        return response

    def send(self, tick=(), **typed):
        """Send the page as it is, with what the person typed and ticked."""
        response = self.open()
        form = response.context["form"]
        data = {
            name: value
            for name in form.fields
            if (value := form[name].value()) not in (None, False)
        }
        if "bank_transfer_instructions" in data:
            data["bank_transfer_instructions"] = "null"  # an empty text of the editor
        # For the keys, only what the page itself holds: the test must not help.
        for control in BrowserPage(response.text).controls:
            if control["type"] == "password":
                data[control["name"]] = control.get("value") or ""
        data |= {f"{name}-remove": "on" for name in tick}
        return self.client.post(self.address, data | typed)


@pytest.fixture
def payments(site):
    return PaymentSettings.objects.create(site=site, **{STRIPE: KEY})


@pytest.fixture
def page(admin, site, payments):
    return Page(admin, PaymentSettings, site)


def saved(name=STRIPE, model=PaymentSettings):
    return getattr(model.objects.get(), name)


def control(html, name):
    [found] = [c for c in BrowserPage(html).controls if c.get("name") == name]
    return found


def note(html, name):
    """The text under one field. Wagtail also puts a model of it in a script."""
    _, start = html.split(f'id="id_{name}-note"')
    return start.split("<label")[0]


# ---------------------------------------------------------------------------
# What the page shows
# ---------------------------------------------------------------------------


def test_the_page_says_that_a_key_is_there_and_does_not_send_it(page):
    html = page.open().text

    assert KEY not in html
    assert KEY[:-4] not in html
    assert "A key is saved and ends with wxyz." in html
    assert html.count("A key is saved") == 1  # the other five are empty
    assert control(html, STRIPE)["type"] == "password"
    assert not control(html, STRIPE).get("value")


def test_a_short_key_shows_nothing_of_itself(page):
    PaymentSettings.objects.update(**{STRIPE: "short-key"})

    html = page.open().text

    assert "A key is saved. Leave the field empty to keep it." in html
    assert "-key." not in html


def test_the_browser_does_not_fill_in_the_password_of_the_person(page):
    assert control(page.open().text, STRIPE)["autocomplete"] == "new-password"


def test_the_note_and_the_box_belong_to_the_field(page):
    html = page.open().text

    field = control(html, STRIPE)
    for described_by in field["aria-describedby"].split():
        assert html.count(f'id="{described_by}"') == 1
    assert f'for="{field["id"]}"' in html
    box = re.search(r'<label class="secret-input__remove">.*?</label>', html, re.S).group()
    assert f'name="{STRIPE}-remove"' in box
    assert "Stripe secret key (live)" in box  # the other boxes have the same visible text
    assert html.count("secret-input__remove") == 1  # nothing to remove from an empty field


# ---------------------------------------------------------------------------
# What a save does
# ---------------------------------------------------------------------------


def test_an_empty_field_keeps_the_key(page):
    response = page.send(bank_name="A bank")

    assert response.status_code == 302
    assert saved("bank_name") == "A bank"
    assert saved() == KEY


def test_spaces_are_an_empty_field(page):
    page.send(**{STRIPE: "   "})

    assert saved() == KEY


def test_a_new_key_replaces_the_earlier_one(page):
    page.send(**{STRIPE: f" {NEW_KEY} "})

    assert saved() == NEW_KEY


def test_the_box_removes_the_key(page):
    page.send(tick=[STRIPE])

    assert saved() == ""
    assert "A key is saved" not in page.open().text


def test_a_key_typed_with_the_box_ticked_wins(page):
    page.send(tick=[STRIPE], **{STRIPE: NEW_KEY})

    assert saved() == NEW_KEY


def test_a_key_that_is_too_long_is_refused(page):
    response = page.send(**{STRIPE: "k" * 256})

    assert list(response.context["form"].errors) == [STRIPE]
    assert "k" * 256 not in response.text
    assert saved() == KEY


def test_an_error_elsewhere_does_not_send_back_what_was_typed(page):
    response = page.send(tick=["paypal_live_secret"], bank_iban="x" * 40, **{STRIPE: NEW_KEY})

    assert list(response.context["form"].errors) == ["bank_iban"]
    assert NEW_KEY not in response.text
    assert NOT_SAVED in note(response.text, STRIPE)
    assert "ends with wxyz" in note(response.text, STRIPE)
    assert 'id="id_paypal_live_secret-note"' not in response.text
    assert saved() == KEY


def test_an_error_elsewhere_leaves_the_box_ticked(page):
    response = page.send(tick=[STRIPE], bank_iban="x" * 40)

    assert "checked" in control(response.text, f"{STRIPE}-remove")
    assert saved() == KEY


def test_the_history_of_the_site_holds_no_key(page):
    page.send(**{STRIPE: NEW_KEY})

    entries = ModelLogEntry.objects.all()
    assert entries
    text = json.dumps([[entry.label, entry.data] for entry in entries])
    assert NEW_KEY not in text and KEY not in text


# ---------------------------------------------------------------------------
# The check of the CAPTCHA
# ---------------------------------------------------------------------------


@pytest.fixture
def asked(monkeypatch):
    """The secret keys that the site sends to the service. It accepts every one."""
    keys = []

    def post(url, *, data, timeout):
        keys.append(data["secret"])
        return httpx.Response(200, json={"success": False, "error-codes": []})

    monkeypatch.setattr(captcha.httpx, "post", post)
    return keys


@pytest.fixture
def captcha_page(admin, site, asked):
    site_settings = SiteSettings.for_site(site)
    site_settings.captcha_provider = "turnstile"
    site_settings.captcha_site_key = "site-key"
    site_settings.captcha_secret_key = KEY
    site_settings.save()
    return Page(admin, SiteSettings, site)


def test_an_empty_field_lets_the_service_check_the_saved_key(captcha_page, asked):
    response = captcha_page.send(phone="123")

    assert response.status_code == 302
    assert asked == [KEY]
    assert saved(CAPTCHA, SiteSettings) == KEY


def test_the_captcha_cannot_stay_on_without_its_key(captcha_page, asked):
    response = captcha_page.send(tick=[CAPTCHA])

    assert response.context["form"].errors == {
        CAPTCHA: ["Turnstile and hCaptcha need this key."]
    }
    field = control(response.text, CAPTCHA)
    assert field["aria-invalid"] == "true"
    [errors] = [name for name in field["aria-describedby"].split() if "errors" in name]
    assert f'id="{errors}"' in response.text
    assert asked == []
    assert saved(CAPTCHA, SiteSettings) == KEY


# ---------------------------------------------------------------------------
# A new SECRET_KEY on the server
# ---------------------------------------------------------------------------


@pytest.fixture
def new_server_key(settings):
    """After it the session is not valid any more, as on a real site: log in again."""

    def change():
        earlier, settings.SECRET_KEY = settings.SECRET_KEY, "a-new-secret-key"
        client = Client()
        client.force_login(ClubUserFactory(is_superuser=True))
        return client, earlier

    return change


def test_the_page_asks_for_a_key_that_cannot_be_read(payments, site, new_server_key):
    client, _ = new_server_key()
    page = Page(client, PaymentSettings, site)

    html = page.open().text
    assert UNREADABLE in html
    assert "A key is saved" not in html

    page.send(**{STRIPE: NEW_KEY})
    assert saved() == NEW_KEY
    assert UNREADABLE not in page.open().text


def test_a_save_does_not_lose_a_key_that_cannot_be_read(
    payments, site, settings, new_server_key
):
    client, earlier = new_server_key()

    Page(client, PaymentSettings, site).send(bank_name="A bank")

    assert saved() == ""
    settings.SECRET_KEY_FALLBACKS = [earlier]
    assert saved() == KEY


def test_a_key_that_cannot_be_read_can_be_removed(payments, site, settings, new_server_key):
    client, earlier = new_server_key()

    Page(client, PaymentSettings, site).send(tick=[STRIPE])

    settings.SECRET_KEY_FALLBACKS = [earlier]
    assert saved() == ""


def test_the_captcha_is_off_until_its_key_is_typed_again(
    captcha_page, asked, site, rf, new_server_key
):
    client, _ = new_server_key()
    request = rf.get("/", headers={"host": site.hostname})
    assert captcha.for_request(request) is None

    page = Page(client, SiteSettings, site)
    assert UNREADABLE in page.open().text
    assert list(page.send(phone="123").context["form"].errors) == [CAPTCHA]

    assert page.send(**{CAPTCHA: NEW_KEY}).status_code == 302
    assert asked == [NEW_KEY]
