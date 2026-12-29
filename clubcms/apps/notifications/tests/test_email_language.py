"""The emails of the notifications are written in the language of the reader."""

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.utils import translation
from wagtail.users.models import UserProfile

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue
from apps.notifications.services import send_email_notification
from apps.notifications.tasks import send_daily_digest, send_weekly_digest

pytestmark = pytest.mark.django_db

DIGESTS = [
    ("daily", send_daily_digest, "Daily digest - {date}", "Giornaliero - {date}"),
    ("weekly", send_weekly_digest, "Weekly digest - {date}", "Settimanale - {date}"),
]
# Already 29 December in Rome, still the 28th in UTC
NOW = datetime(2026, 12, 29, 0, 30, tzinfo=ZoneInfo("Europe/Rome"))


def _queue(language="", frequency="immediate"):
    user = ClubUserFactory(digest_frequency=frequency)
    if language:
        UserProfile.objects.create(user=user, preferred_language=language)
    return NotificationQueue.objects.create(
        notification_type="news_published",
        recipient=user,
        channel="email",
        title="Winter ride",
        body="See you on Sunday.",
        url="/news/",
    )


def _html(email):
    return email.alternatives[0].content


@pytest.mark.parametrize("frequency, send, source, italian_text", DIGESTS)
def test_digest_is_in_the_language_of_the_member(
    frequency, send, source, italian_text, add_translations, mailoutbox
):
    add_translations("it", {source: italian_text})
    _queue("it", frequency)

    with patch("django.utils.timezone.now", return_value=NOW):
        send()

    (email,) = mailoutbox
    subject = italian_text.format(date="29 Dicembre 2026")
    assert email.subject == f"[Club CMS] {subject}"
    assert '<html lang="it">' in _html(email)
    assert "Riepilogo notifiche" in _html(email)
    assert "Visualizza dettagli" in _html(email)


@pytest.mark.parametrize("frequency, send, source, italian_text", DIGESTS)
def test_digest_without_a_chosen_language_uses_the_site_default(
    frequency, send, source, italian_text, mailoutbox
):
    _queue("", frequency)

    with (
        translation.override("it"),
        patch("django.utils.timezone.now", return_value=NOW),
    ):
        send()

    (email,) = mailoutbox
    assert email.subject == f"[Club CMS] {source.format(date='Dec. 29, 2026')}"
    assert '<html lang="en">' in _html(email)
    assert "Notification digest" in _html(email)


def test_the_club_chooses_the_language_of_members_without_one(settings, mailoutbox):
    settings.MEMBER_EMAIL_LANGUAGE = "fr"
    _queue("it", "daily")
    _queue("de", "daily")
    _queue("", "daily")

    send_daily_digest()

    languages = sorted(_html(email).split('lang="')[1][:2] for email in mailoutbox)
    assert languages == ["de", "fr", "it"]


def test_single_notification_is_in_the_language_of_the_member(
    add_translations, mailoutbox
):
    add_translations(
        "it", {"Unsubscribe from these notifications": "Non ricevere più notifiche"}
    )

    assert send_email_notification(_queue("it"))

    html = _html(mailoutbox[0])
    assert '<html lang="it">' in html
    assert "Visualizza dettagli" in html
    assert "Non ricevere più notifiche" in html
