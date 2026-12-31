"""A demo site sends no emails, and its pages do not promise one."""

import smtplib

import pytest
from django.core.mail import EmailMessage, get_connection, send_mail
from django.urls import reverse
from wagtail.models import Page, Site

from apps.core.administrators import email_administrators
from apps.events.forms import GuestRegistrationForm
from apps.factories import ClubUserFactory, ProductFactory
from apps.members.forms import NotificationPreferencesForm, PrivacySettingsForm
from apps.members.models import MembersAreaPage
from apps.website.models import ContactPage, NewsletterPage, SiteSettings

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

NOTE = "(This is a demo: it sends no emails.)"


@pytest.fixture()
def demo(settings):
    settings.DEMO_SITE = True
    settings.EMAIL_BACKEND = "apps.core.mail.DemoSiteBackend"


@pytest.fixture()
def server(monkeypatch):
    """The addresses that a mail server receives."""
    addresses = []

    class Server:
        def __init__(self, *args, **kwargs):
            pass

        def sendmail(self, sender, recipients, message):
            addresses.extend(recipients)

        def quit(self):
            pass

    monkeypatch.setattr(smtplib, "SMTP", Server)
    return addresses


def test_no_email_leaves(demo, monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", None)  # not even a call to the server

    assert send_mail("Hello", "Text", None, ["someone@example.com"]) == 1
    with get_connection() as connection:
        assert connection.send_messages([EmailMessage(to=["someone@example.com"])]) == 1


def test_the_warnings_to_the_superusers_leave(demo, server):
    ClubUserFactory(is_superuser=True, email="owner@example.com")
    ClubUserFactory(is_superuser=True, email="")
    ClubUserFactory(is_superuser=False, email="member@example.com")

    assert email_administrators("the test", lambda: ("Problem", "Text"))

    assert server == ["owner@example.com"]


def test_a_visitor_cannot_use_the_password_reset_of_the_admin(demo, settings, client):
    settings.WAGTAIL_PASSWORD_RESET_ENABLED = False

    url = reverse("wagtailadmin_password_reset")

    assert client.get(url, follow=True).status_code == 404


def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def contact():
    site = Site.objects.get(is_default_site=True)
    SiteSettings.objects.update_or_create(site=site, defaults={"email": "club@example.com"})
    return home().add_child(instance=ContactPage(title="Contact", slug="contact"))


@pytest.fixture()
def newsletter():
    return home().add_child(instance=NewsletterPage(title="Newsletter", slug="newsletter"))


@pytest.mark.parametrize("is_demo", [True, False])
def test_the_newsletter_page_says_it(settings, newsletter, client, is_demo):
    settings.DEMO_SITE = is_demo
    url = newsletter.url + newsletter.reverse_subpage("subscribe")

    assert (NOTE in client.get(url).text) == is_demo


@pytest.mark.parametrize("is_demo", [True, False])
@pytest.mark.parametrize(
    "form_class, field",
    [
        (GuestRegistrationForm, "email"),
        (NotificationPreferencesForm, "email_notifications"),
        (NotificationPreferencesForm, "digest_frequency"),
        (PrivacySettingsForm, "newsletter"),
    ],
)
def test_the_fields_say_it(settings, form_class, field, is_demo):
    settings.DEMO_SITE = is_demo

    assert (NOTE in str(form_class.base_fields[field].help_text)) == is_demo


@pytest.mark.parametrize("is_demo", [True, False])
def test_a_membership_request_says_it(settings, client, active_member, is_demo):
    settings.DEMO_SITE = is_demo
    area = home().add_child(instance=MembersAreaPage(title="Members", slug="members"))
    client.force_login(active_member)
    asked = area.reverse_subpage(
        "membership_request", kwargs={"product_id": ProductFactory().pk}
    )

    page = client.post(area.url + asked, follow=True)

    assert "The club will contact you shortly." in page.text
    assert (NOTE in page.text) == is_demo


@pytest.mark.parametrize("is_demo", [True, False])
def test_the_contact_page_promises_no_term(settings, contact, client, is_demo):
    """On a demo site the messages go with the next reload, not after 90 days."""
    settings.DEMO_SITE, settings.DEMO_RESET_MINUTES = is_demo, 30

    assert ("We keep a copy of your message" in client.get(contact.url).text) != is_demo
