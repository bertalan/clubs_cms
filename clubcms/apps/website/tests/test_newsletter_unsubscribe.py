"""Leaving the newsletter, with the link of an email or with the form of the site."""

import re
import time

import pytest
from django.contrib.messages import get_messages
from django.core.mail import EmailMessage
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ
from wagtail.models import Page
from wagtail.users.models import UserProfile

from apps.factories import (
    ClubUserFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.website.models import NewsletterPage, NewsletterSubscription
from apps.website.services_newsletter import send_newsletter
from apps.website.services_subscription import send_link_to_leave

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture
def link(settings, mailoutbox):
    """Send a newsletter and return the address in the headers of the email."""
    settings.WAGTAILADMIN_BASE_URL = ""

    def _link(subscription):
        mailoutbox.clear()
        send_newsletter(NewsletterFactory().pk)
        (email,) = [m for m in mailoutbox if m.to == [subscription.email]]
        headers = email.extra_headers
        assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
        return headers["List-Unsubscribe"].strip("<>")

    return _link


@pytest.fixture
def newsletter_page():
    home = Page.objects.get(depth=2)
    return home.add_child(instance=NewsletterPage(title="N", slug="newsletter-leave"))


def _is_active(subscription):
    subscription.refresh_from_db()
    return subscription.is_active


# ---------------------------------------------------------------------------
# Link of the emails
# ---------------------------------------------------------------------------


def test_every_link_of_the_email_is_the_same(settings, link, mailoutbox):
    settings.MEMBER_EMAIL_LANGUAGE = "de"
    subscription = NewsletterSubscriptionFactory()

    url = link(subscription)

    (email,) = mailoutbox
    assert url.startswith("/de/")
    assert subscription.email not in url
    assert url in re.findall(r'href="([^"]+)"', email.alternatives[0].content)
    assert email.body.endswith(url)


@pytest.mark.parametrize("language", ["en", "it", "de", "fr", "es"])
def test_one_click_of_a_mail_program(link, language):
    """RFC 8058: a POST without cookies and CSRF token, and no redirect."""
    member = ClubUserFactory()
    UserProfile.objects.create(user=member, preferred_language=language)
    subscription = NewsletterSubscriptionFactory(email=member.email)
    other = NewsletterSubscriptionFactory()
    url = link(subscription)
    assert url.startswith(f"/{language}/")

    response = Client(enforce_csrf_checks=True).post(
        url, {"List-Unsubscribe": "One-Click"}
    )

    assert response.status_code == 200
    assert not _is_active(subscription)
    assert subscription.unsubscribed_at
    assert _is_active(other)
    # The notifications of the account are another choice.
    member.refresh_from_db()
    assert member.email_notifications and member.news_updates


def test_a_visitor_confirms_on_the_page(client, link):
    """Mail scanners open every link, so opening it changes nothing."""
    subscription = NewsletterSubscriptionFactory(email="ada@example.com")
    url = link(subscription)

    page = client.get(url, headers={"accept-language": "it"}).content.decode()

    assert "Confirm unsubscribe" in page
    assert "a***@example.com" in page and "ada@example.com" not in page
    assert _is_active(subscription)

    done = client.post(url).content.decode()

    assert "Successfully unsubscribed" in done
    assert "Confirm unsubscribe" not in done
    assert not _is_active(subscription)


def test_the_link_can_be_used_twice(client, link):
    subscription = NewsletterSubscriptionFactory()
    url = link(subscription)
    client.post(url)
    subscription.refresh_from_db()
    first = subscription.unsubscribed_at

    assert "Successfully unsubscribed" in client.post(url).content.decode()

    subscription.refresh_from_db()
    assert subscription.unsubscribed_at == first


def test_a_wrong_link_changes_nothing_and_says_nothing(newsletter_page):
    subscription, other = NewsletterSubscriptionFactory.create_batch(2)
    client = Client(enforce_csrf_checks=True)
    token = subscription.make_unsubscribe_token()
    assert len(token) == 64
    answers = set()

    for pk, wrong in (
        (other.pk, token),
        (subscription.pk, "0" * 64),
        (subscription.pk, "\u00e8"),
        (other.pk + 1000, token),
        (10**30, token),
    ):
        url = reverse("website:newsletter_unsubscribe", args=[pk, wrong])
        for response in (client.get(url), client.post(url)):
            assert response.status_code == 200
            page = response.content.decode().split("<main", 1)[1]
            answers.add(page.split("</main>")[0])

    (answer,) = answers
    assert "Invalid link" in answer
    # The way out for a person whose link is broken
    assert newsletter_page.url + "unsubscribe/" in answer
    assert _is_active(subscription) and _is_active(other)


def test_the_token_belongs_to_the_address():
    subscription = NewsletterSubscriptionFactory()
    token = subscription.make_unsubscribe_token()

    assert NewsletterSubscription.from_unsubscribe_token(subscription.pk, token)

    subscription.email = "new@example.com"
    subscription.save()
    assert not NewsletterSubscription.from_unsubscribe_token(subscription.pk, token)


def test_the_links_already_sent_survive_a_new_key(client, link, settings):
    subscription = NewsletterSubscriptionFactory()
    links = []
    for key in ("the key of long ago", "the key of before", "the new key"):
        settings.SECRET_KEY = key
        links.append(link(subscription))
    assert len(set(links)) == 3  # new emails use only the new key

    settings.SECRET_KEY_FALLBACKS = ["the key of before", "the key of long ago"]
    for url in links:
        assert "Confirm unsubscribe" in client.get(url).content.decode()

    settings.SECRET_KEY_FALLBACKS = []
    answers = [client.get(url).content.decode() for url in links]
    assert ["Confirm unsubscribe" in answer for answer in answers] == [False, False, True]


# ---------------------------------------------------------------------------
# Form of the site
# ---------------------------------------------------------------------------


@pytest.fixture
def ask_to_leave(client, newsletter_page, settings):
    """Send the form and return the answer: status, address, messages."""
    settings.WAGTAILADMIN_BASE_URL = ""
    url = newsletter_page.url + newsletter_page.reverse_subpage("unsubscribe")

    def _ask(email, ip="203.0.113.7"):
        data = {"email": email, "form_ts": str(int(time.time()) - 60)}
        response = client.post(url, data, REMOTE_ADDR=ip)
        messages = [(m.level, str(m)) for m in get_messages(response.wsgi_request)]
        client.get(url)  # shows the message, so that the next answer has only its own
        return response.status_code, response.get("Location"), messages

    return _ask


def _link_in(email):
    return re.search(r"\S*/newsletter/unsubscribe/\S+", email.body).group()


def test_the_form_removes_nobody_without_the_link(
    client, ask_to_leave, run_jobs, mailoutbox
):
    """Anybody can write the address of somebody else."""
    subscription = NewsletterSubscriptionFactory(email="Ada@example.com")

    # Whoever writes the address in another way gets the email too.
    ask_to_leave("ada@example.com")
    run_jobs()

    (email,) = mailoutbox
    assert email.to == ["Ada@example.com"]
    url = _link_in(email)
    assert "Confirm unsubscribe" in client.get(url).content.decode()
    assert _is_active(subscription)
    client.post(url)
    assert not _is_active(subscription)


def test_the_answer_is_the_same_for_every_address(ask_to_leave, run_jobs, mailoutbox):
    NewsletterSubscriptionFactory(email="ada@example.com")
    NewsletterSubscriptionFactory(
        email="gone@example.com", is_active=False, unsubscribed_at=timezone.now()
    )
    NewsletterSubscriptionFactory(
        email="new@example.com", is_active=False, confirmed_at=None
    )
    addresses = ["ada@example.com", "gone@example.com", "new@example.com", "no@example.com"]

    answers, jobs, sent = [], [], []
    for address in addresses:
        answers.append(ask_to_leave(address))
        # The request writes to nobody: the time to send would say who is subscribed.
        sent.append(len(mailoutbox))
        jobs.append(run_jobs())

    assert answers[0][0] == 302
    assert len(answers[0][2]) == 1
    assert answers == [answers[0]] * 4
    assert sent == [0, 1, 1, 1]
    assert jobs == [1] * 4
    assert [message.to for message in mailoutbox] == [["ada@example.com"]]


def test_the_job_has_no_address_in_it(ask_to_leave):
    """The site keeps the jobs that were done."""
    NewsletterSubscriptionFactory(email="ada@example.com")
    ask_to_leave("ada@example.com")
    ask_to_leave("no@example.com")

    for job in OrmQ.objects.all():
        assert "@" not in str(job.task["args"]) + str(job.task["kwargs"])


def test_an_address_gets_a_few_links_a_day_whoever_asks(
    ask_to_leave, run_jobs, mailoutbox
):
    NewsletterSubscriptionFactory(email="ada@example.com")

    answers = [
        ask_to_leave(address, ip=f"203.0.113.{n}")
        for n, address in enumerate(["ada@example.com", "ADA@example.com"] * 3)
    ]
    run_jobs()

    assert answers == [answers[0]] * 6
    assert len(mailoutbox) == 3
    # The same sentence is true for who gets the email and for who asked too many times
    [(_level, text)] = answers[0][2]
    assert "after a few requests for the same address we send no more" in text.lower()


def test_a_visitor_can_ask_five_times_an_hour(ask_to_leave):
    answers = [ask_to_leave(f"{n}@example.com") for n in range(6)]

    assert [status for status, _, _ in answers] == [302] * 5 + [200]
    assert ask_to_leave("other@example.com", ip="203.0.113.8")[0] == 302


def test_the_email_is_in_the_language_of_the_page(ask_to_leave, mailoutbox):
    subscription = NewsletterSubscriptionFactory(email="ada@example.com")
    ask_to_leave("ada@example.com")

    (job,) = OrmQ.objects.all()
    assert job.task["args"] == (subscription.pk, "en")
    send_link_to_leave(subscription.pk, "de")
    assert "/de/" in _link_in(mailoutbox[0])


def test_a_reader_with_an_account_gets_the_link_in_the_chosen_language(mailoutbox):
    ClubUserFactory(email="Ada@example.com", email_language="fr")
    subscription = NewsletterSubscriptionFactory(email="ada@example.com")

    send_link_to_leave(subscription.pk, "de")

    assert "/fr/" in _link_in(mailoutbox[0])


def test_a_mail_server_that_refuses_leaves_no_address_in_the_log(
    ask_to_leave, run_jobs, monkeypatch, caplog
):
    NewsletterSubscriptionFactory(email="ada@example.com")
    ask_to_leave("ada@example.com")

    def refuse(self):
        raise OSError("ada@example.com refused")

    monkeypatch.setattr(EmailMessage, "send", refuse)
    run_jobs()

    assert "OSError" in caplog.text
    assert "ada@example.com" not in caplog.text


def test_a_demo_site_says_that_no_link_leaves(ask_to_leave, settings):
    settings.DEMO_SITE = True

    ((_level, text),) = ask_to_leave("ada@example.com")[2]

    assert "demo" in text
