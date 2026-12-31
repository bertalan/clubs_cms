"""The box "Subscribe to newsletter" of the account does what it says."""

import re

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.core.mail import EmailMessage
from django.urls import reverse
from wagtail.models import Page

from apps.factories import ClubUserFactory, NewsletterSubscriptionFactory
from apps.members.models import MembersAreaPage
from apps.website.models.newsletter import NewsletterCategory, NewsletterSubscription

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

ADDRESS = "ada@example.org"
PASSWORD = "a-long-Password-81"
SIGN_UP = {
    "username": "grace",
    "email": ADDRESS,
    "password1": PASSWORD,
    "password2": PASSWORD,
    "first_name": "Grace",
    "last_name": "Bianchi",
    "is_adult": "on",
}


@pytest.fixture
def url():
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )
    return area.url + "privacy/"


@pytest.fixture
def member(client):
    """Signed in, with an address that is not verified."""
    member = ClubUserFactory(email=ADDRESS)
    client.force_login(member)
    return member


@pytest.fixture
def verified(member):
    EmailAddress.objects.create(user=member, email=ADDRESS, verified=True, primary=True)
    return member


@pytest.fixture
def save(client, url):
    """What the browser sends after it has shown the box in the state ``shown``."""

    def save(ticked, shown=None, **others):
        shown = is_ticked(client, url) if shown is None else shown
        data = {"initial-newsletter": str(shown)} | ({"newsletter": "on"} if ticked else {})
        return client.post(url, data | others, follow=True)

    return save


def is_ticked(client, url):
    [box] = re.findall(r'<input[^>]*name="newsletter"[^>]*>', client.get(url).text)
    return "checked" in box


def receives(address=ADDRESS):
    return NewsletterSubscription.objects.receiving().filter(email__iexact=address).exists()


# ---------------------------------------------------------------------------
# A verified address
# ---------------------------------------------------------------------------


def test_a_verified_address_is_subscribed_at_once(client, url, verified, save):
    topic = NewsletterCategory.objects.create(name="News", slug="news", is_default=True)
    NewsletterCategory.objects.create(name="Races", slug="races")
    assert not is_ticked(client, url)

    save(ticked=True)

    assert receives()
    assert list(NewsletterSubscription.objects.get().categories.all()) == [topic]
    assert not mail.outbox
    assert is_ticked(client, url)


def test_the_box_also_unsubscribes(client, url, verified, save):
    NewsletterSubscriptionFactory(email=ADDRESS.upper())
    other = NewsletterSubscriptionFactory()
    assert is_ticked(client, url)

    save(ticked=False)

    assert not receives()
    assert NewsletterSubscription.objects.get(email=ADDRESS.upper()).unsubscribed_at
    assert receives(other.email)
    assert not is_ticked(client, url)


def test_a_request_that_waits_for_the_link_is_not_a_subscription(client, url, verified, save):
    NewsletterSubscriptionFactory(email=ADDRESS, is_active=False, confirmed_at=None)
    assert not is_ticked(client, url)

    save(ticked=True)

    assert receives()
    assert NewsletterSubscription.objects.count() == 1


def test_the_other_choices_do_not_touch_the_newsletter(verified, save):
    save(ticked=False, public_profile="on")
    assert not NewsletterSubscription.objects.exists()

    NewsletterSubscriptionFactory(email=ADDRESS)
    save(ticked=True)

    assert receives()
    verified.refresh_from_db()
    assert not verified.public_profile


def test_a_page_left_open_does_not_subscribe_again(verified, save):
    """The person left with the link of an email after opening the page."""
    NewsletterSubscriptionFactory(email=ADDRESS)
    NewsletterSubscription.unsubscribe(email=ADDRESS)

    save(ticked=True, shown=True)

    assert not receives()


def test_the_page_sends_back_what_it_showed(client, url, verified):
    NewsletterSubscriptionFactory(email=ADDRESS)

    [shown] = re.findall(r'<input[^>]*name="initial-newsletter"[^>]*>', client.get(url).text)

    assert 'type="hidden"' in shown and 'value="True"' in shown


# ---------------------------------------------------------------------------
# An address that is not verified: it can belong to somebody else
# ---------------------------------------------------------------------------


def test_without_a_verified_address_the_usual_link_arrives(client, url, member, save):
    page = save(ticked=True)

    assert not receives()
    [message] = mail.outbox
    assert message.to == [ADDRESS]
    assert "Almost done: open the email that we send you" in page.text
    link = re.search(r"https?://\S*newsletter\S*", message.body)[0]
    client.post("/" + link.split("/", 3)[3])
    assert receives()


def test_the_box_does_not_tell_who_is_subscribed(client, url, member, save):
    before = client.get(url)
    NewsletterSubscriptionFactory(email=ADDRESS)
    after = client.get(url)

    assert not is_ticked(client, url)
    assert "cannot show whether it is subscribed" in after.text
    fields = [page.context["form"]["newsletter"].as_widget() for page in (before, after)]
    assert fields[0] == fields[1]


def test_the_box_does_not_unsubscribe_somebody_else(member, save):
    NewsletterSubscriptionFactory(email=ADDRESS)

    save(ticked=False, shown=True)

    assert receives()


def test_another_verified_address_does_not_count(member, save):
    EmailAddress.objects.create(user=member, email="old@example.org", verified=True)
    EmailAddress.objects.create(user=member, email=ADDRESS, verified=False)

    save(ticked=True)

    assert not receives()


@pytest.fixture
def owner():
    """Another account with the same address, the only one that verified it."""
    owner = ClubUserFactory(email=ADDRESS.upper())
    EmailAddress.objects.create(user=owner, email=ADDRESS, verified=True, primary=True)
    return owner


def test_an_address_that_another_account_verified_does_not_subscribe(member, owner, save):
    save(ticked=True)

    assert not receives()
    [message] = mail.outbox
    assert message.to == [ADDRESS]


def test_the_box_says_and_does_nothing_about_the_owner(client, url, member, owner, save):
    NewsletterSubscriptionFactory(email=ADDRESS)

    assert not is_ticked(client, url)
    save(ticked=False, shown=True)

    assert receives()


def test_the_page_says_when_the_email_did_not_leave(member, save, monkeypatch):
    def fail(self, *args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(EmailMessage, "send", fail)

    page = save(ticked=True)

    assert "The email to confirm was not sent" in page.text
    assert "Almost done" not in page.text


def test_an_account_without_an_address_has_no_box(client, url):
    client.force_login(ClubUserFactory(email=""))

    assert 'name="newsletter"' not in client.get(url).text


# ---------------------------------------------------------------------------
# The sign-up
# ---------------------------------------------------------------------------


def about_the_newsletter():
    return [message for message in mail.outbox if "newsletter" in message.subject]


def test_the_sign_up_sends_the_link(client):
    client.post(reverse("account_signup"), SIGN_UP | {"newsletter": "on"})

    assert [message.to for message in about_the_newsletter()] == [[ADDRESS]]
    assert NewsletterSubscription.objects.get().confirm_by
    assert not receives()


def test_the_sign_up_without_the_box_asks_nothing(client):
    client.post(reverse("account_signup"), SIGN_UP)

    assert not about_the_newsletter()
    assert not NewsletterSubscription.objects.exists()


def test_the_sign_up_ignores_the_box_while_the_newsletter_is_off(client, switch):
    switch(newsletter_enabled=False)

    client.post(reverse("account_signup"), SIGN_UP | {"newsletter": "on"})

    assert not NewsletterSubscription.objects.exists()
