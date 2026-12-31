"""Every email has the name that the club wrote in the site settings, not the one of the program."""

from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page, Site

from apps.events import payment
from apps.factories import ClubUserFactory, NewsletterFactory, NewsletterSubscriptionFactory
from apps.members import retention
from apps.mutual_aid import question
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.notifications.services import create_notification
from apps.notifications.tasks import process_notification_queue, send_daily_digest
from apps.website.models import SiteSettings
from apps.website.services_newsletter import send_newsletter
from apps.website.services_subscription import ask_to_confirm

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

CLUB = "Moto Club Aquile Rosse"


@pytest.fixture(autouse=True)
def club(all_functions_on):
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.site_name = CLUB
    site_settings.save()


def newsletter(client, rf):
    NewsletterSubscriptionFactory()
    send_newsletter(NewsletterFactory().pk)


def confirm_the_newsletter(client, rf):
    ask_to_confirm(rf.get("/"), "ada@example.org", [])


def notice(client, rf):
    reader = ClubUserFactory(digest_frequency="immediate")
    create_notification("news_published", "News", "Text", recipients=[reader])
    process_notification_queue()


def digest(client, rf):
    reader = ClubUserFactory(digest_frequency="daily")
    create_notification("news_published", "News", "Text", recipients=[reader])
    send_daily_digest()


def deletion(client, rf):
    member = ClubUserFactory(delete_on=timezone.localdate() + timedelta(days=30))
    retention._notice_for(member, "").send()


def question_to_a_helper(client, rf):
    Page.objects.get(depth=2).add_child(instance=MutualAidPage(title="Aid", slug="aid-names"))
    [helper] = add_helpers(1, aid_open_since=None, aid_question_due=True)
    EmailAddress.objects.create(user=helper, email=helper.email, verified=True, primary=True)
    question.ask_helpers()


def password_reset(client, rf):
    member = ClubUserFactory()
    client.post(reverse("account_reset_password"), {"email": member.email})


@pytest.mark.parametrize(
    "send",
    [
        newsletter,
        confirm_the_newsletter,
        notice,
        digest,
        deletion,
        question_to_a_helper,
        password_reset,
    ],
)
def test_the_email_has_the_name_of_the_club(send, client, rf, settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"

    send(client, rf)

    [message] = mail.outbox
    text = message.subject + message.body
    text += "".join(part.content for part in getattr(message, "alternatives", []))
    assert CLUB in text
    assert "Club CMS" not in text and "example.com!" not in text


def test_paypal_shows_the_name_of_the_account_of_the_club():
    """A name in the order would replace the one that the club gave to PayPal."""
    assert "brand_name" not in payment.create_paypal_order.__code__.co_consts
