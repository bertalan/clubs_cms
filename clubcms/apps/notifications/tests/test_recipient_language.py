"""
The text of a notification is in the language of who receives it, not of the person
or the job that causes it.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone, translation
from django.utils.formats import date_format
from wagtail.models import Page, Site
from wagtail.users.models import UserProfile

from apps.events.models import EventRegistration
from apps.events.tasks import expire_pending_bank_transfers
from apps.events.transfers import cancel_overdue_registration
from apps.events.utils import promote_from_waitlist
from apps.factories import (
    ClubUserFactory,
    ExternalEventFactory,
    FederatedClubFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.federation.models import ExternalEventComment, FederationInfoPage
from apps.mutual_aid.models import FederatedAidAccess, MutualAidPage
from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification
from apps.notifications.tasks import check_expiring_memberships
from apps.website.models import (
    EventDetailPage,
    NewsIndexPage,
    NewsPage,
)
from apps.website.models.pages import EventsAreaPage
from apps.website.models.settings import PaymentSettings
from apps.website.services_newsletter import send_newsletter

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


def reader(language, **fields):
    user = ClubUserFactory(**fields)
    UserProfile.objects.create(user=user, preferred_language=language)
    return user


def _text(user):
    notification = NotificationQueue.objects.filter(recipient=user).first()
    return notification.title, notification.body


@pytest.fixture
def home():
    return Page.objects.get(depth=2)


def test_each_recipient_gets_the_text_in_their_language(add_translations):
    add_translations("it", {"Hello": "Ciao"})
    add_translations("de", {"Hello": "Hallo"})
    users = {language: reader(language) for language in ("it", "de", "en")}
    word = "Hello"  # makemessages must not add it to the catalogs

    with translation.override("fr"):
        create_notification(
            notification_type="news_published",
            title=translation.gettext_lazy(word),
            body=lambda: translation.gettext(word) + "!",
            recipients=users.values(),
            channels=["email"],
        )
        assert translation.get_language() == "fr"

    assert {language: _text(user) for language, user in users.items()} == {
        "it": ("Ciao", "Ciao!"),
        "de": ("Hallo", "Hallo!"),
        "en": ("Hello", "Hello!"),
    }


def test_membership_reminder(add_translations):
    add_translations(
        "it",
        {
            "Your membership expires in {days} days": "La tessera scade tra {days} giorni",
            "Your membership expires on {date}. Renew it to keep your benefits.": (
                "La tessera scade il {date}. Rinnovala."
            ),
        },
    )
    expiry = timezone.localdate() + timedelta(days=30)
    member = reader("it", membership_expiry=expiry)

    check_expiring_memberships()

    with translation.override("it"):
        day = date_format(expiry)
    assert _text(member) == (
        "La tessera scade tra 30 giorni",
        f"La tessera scade il {day}. Rinnovala.",
    )


def _event(home, **fields):
    page = home.add_child(
        instance=EventDetailPage(
            title="Winter ride",
            slug="winter-ride",
            start_date=datetime(2099, 1, 15, 9, 30, tzinfo=ZoneInfo("Europe/Rome")),
            **fields,
        )
    )
    # From the database the date comes in UTC.
    return EventDetailPage.objects.get(pk=page.pk)


def test_registration_and_unpaid_transfer(home, add_translations):
    add_translations(
        "it",
        {
            "Registration confirmed: {event}": "Iscritto: {event}",
            "Payment expired: {event}": "Pagamento scaduto: {event}",
        },
    )
    add_translations(
        "de", {"Overdue bank transfer: {event}": "\u00dcberweisung fehlt: {event}"}
    )
    member = reader("it")
    treasurer = reader("de", is_superuser=True)
    registration = EventRegistration.objects.create(
        event=_event(home),
        user=member,
        payment_provider="bank_transfer",
        payment_status="pending",
        payment_expires_at=timezone.now() - timedelta(hours=1),
    )
    title, body = _text(member)
    assert title == "Iscritto: Winter ride"
    assert "15 Gennaio 2099 09:30" in body
    NotificationQueue.objects.all().delete()

    expire_pending_bank_transfers()
    assert _text(treasurer)[0] == "\u00dcberweisung fehlt: Winter ride"
    cancel_overdue_registration(registration.pk)

    assert _text(member)[0] == "Pagamento scaduto: Winter ride"


def test_payment_instructions(home, client, add_translations):
    add_translations(
        "it",
        {
            "Payment instructions: {event}": "Come pagare: {event}",
            (
                "Please complete the bank transfer of \u20ac{amount} "
                "with reference {ref} by {expires}."
            ): "Paga {amount} entro il {expires}.",
        },
    )
    PaymentSettings.objects.create(
        site=Site.objects.get(is_default_site=True),
        bank_transfer_enabled=True,
        bank_transfer_expiry_days=5,
    )
    area = home.add_child(instance=EventsAreaPage(title="Area", slug="area-language"))
    member = reader("it")
    registration = EventRegistration.objects.create(
        event=_event(home), user=member, payment_amount=50, payment_status="pending"
    )
    NotificationQueue.objects.all().delete()
    client.force_login(member)

    with translation.override("de"):
        client.post(
            area.url
            + area.reverse_subpage("payment_choice", args=[str(registration.pk)]),
            {"provider": "bank_transfer"},
        )

    title, body = _text(member)
    registration.refresh_from_db()
    with translation.override("it"):
        day = date_format(timezone.localtime(registration.payment_expires_at))
    assert title == "Come pagare: Winter ride"
    assert body.startswith("Paga 50") and body.endswith(f"entro il {day}.")


def test_promotion_from_the_waitlist(home, add_translations):
    add_translations("it", {"Spot available: {event}": "Posto libero: {event}"})
    event = _event(home, max_attendees=1)
    member = reader("it")
    EventRegistration.objects.create(event=event, user=member, status="waitlist")
    NotificationQueue.objects.all().delete()

    promote_from_waitlist(event)

    assert _text(member)[0] == "Posto libero: Winter ride"


def test_comment_on_a_partner_event(home, client, active_member, add_translations):
    add_translations("it", {"New comment on {event}": "Nuovo commento su {event}"})
    page = home.add_child(instance=FederationInfoPage(title="F", slug="federation-l"))
    event = ExternalEventFactory(event_name="Rally")
    earlier = reader("it")
    ExternalEventComment.objects.create(
        user=earlier, external_event=event, content="First"
    )
    client.force_login(active_member)

    client.post(
        page.url
        + page.reverse_subpage(
            "add_comment", args=[event.source_club.short_code, event.pk]
        ),
        {"content": "Second"},
    )

    assert _text(earlier)[0] == "Nuovo commento su Rally"


@pytest.fixture
def aid_page(home):
    return home.add_child(instance=MutualAidPage(title="Aid", slug="aid-language"))


def test_aid_request(aid_page, client, active_member, add_translations):
    add_translations(
        "it",
        {"{name} needs help: {issue}": "{name} chiede aiuto: {issue}", "Flat tire": "Foratura"},
    )
    helper = reader("it", aid_available=True)
    client.force_login(active_member)

    response = client.post(
        aid_page.url + aid_page.reverse_subpage("contact_form", kwargs={"pk": helper.pk}),
        {
            "requester_name": "Ada",
            "requester_phone": "+39 0341 000000",
            "requester_email": "ada@example.com",
            "issue_type": "flat_tire",
            "description": "Rear tire",
            "location": "Lecco",
            "urgency": "low",
        },
    )

    assert response.status_code == 302
    assert _text(helper)[1] == "Ada chiede aiuto: Foratura"


def test_access_request_of_a_partner(aid_page, client, active_member, add_translations):
    add_translations(
        "it", {"New federation access request": "Nuova richiesta di accesso"}
    )
    admin = reader("it", is_staff=True)
    access = FederatedAidAccess.objects.create(
        source_club=FederatedClubFactory(),
        external_user_id="1",
        external_display_name="Ada",
    )
    client.force_login(active_member)
    session = client.session
    session["federated_access_id"] = str(access.pk)
    session.save()

    client.post(aid_page.url + aid_page.reverse_subpage("request_access"))

    assert _text(admin)[0] == "Nuova richiesta di accesso"


def test_news_without_introduction(home, add_translations):
    source = "A new article has been published: %(title)s"
    add_translations("it", {source: "Nuovo articolo: %(title)s"})
    member = reader("it")
    index = home.add_child(instance=NewsIndexPage(title="News", slug="news-language"))
    page = index.add_child(
        instance=NewsPage(
            title="Winter ride", slug="ride", display_date=timezone.localdate()
        )
    )

    page.save_revision().publish()

    assert _text(member) == ("Winter ride", "Nuovo articolo: Winter ride")


def test_newsletter_of_a_subscriber_with_and_without_an_account(
    settings, add_translations, mailoutbox
):
    settings.MEMBER_EMAIL_LANGUAGE = "de"
    for language in ("it", "de"):
        add_translations(
            language, {"Unsubscribe from this newsletter": f"unsubscribe-{language}"}
        )
    member = reader("it")
    NewsletterSubscriptionFactory(email=member.email.upper())
    NewsletterSubscriptionFactory(email="guest@example.com")

    with translation.override("fr"):
        send_newsletter(NewsletterFactory().pk)

    found = {
        email.to[0].lower(): email.alternatives[0].content.split("unsubscribe-")[1][:2]
        for email in mailoutbox
    }
    assert found == {member.email: "it", "guest@example.com": "de"}
