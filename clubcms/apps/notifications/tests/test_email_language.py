"""The emails of the notifications are written in the language of the reader."""

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from bs4 import BeautifulSoup
from django.utils import translation
from wagtail.models import Page
from wagtail.users.models import UserProfile

from apps.factories import ClubUserFactory
from apps.members.models import ClubUser, MembersAreaPage
from apps.notifications.models import NotificationQueue
from apps.notifications.services import get_email_language, send_email_notification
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
    subject = italian_text.format(date="29 dicembre 2026")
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
    assert email.subject == f"[Club CMS] {source.format(date='29 Dec 2026')}"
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


@pytest.mark.parametrize("panel", ["", "it"])
def test_the_choice_of_the_person_comes_first(panel, mailoutbox):
    """Who works in the admin in one language can read the emails in another."""
    notice = _queue(panel, "daily")
    ClubUser.objects.filter(pk=notice.recipient_id).update(email_language="de")

    send_daily_digest()

    assert '<html lang="de">' in _html(mailoutbox[0])


def test_a_language_that_the_site_no_longer_has_does_not_count(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "fr"
    user = ClubUserFactory(email_language="pt")

    assert get_email_language(user) == "fr"
    UserProfile.objects.create(user=user, preferred_language="it")
    assert get_email_language(ClubUser.objects.get()) == "it"


@pytest.fixture
def profile(client):
    member = ClubUserFactory()
    client.force_login(member)
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members-language")
    )
    return member, f"{area.url}profile/"


def test_a_member_chooses_the_language_in_the_profile(client, profile, settings):
    settings.MEMBER_EMAIL_LANGUAGE = "fr"
    member, url = profile

    field = BeautifulSoup(client.get(url).content, "html.parser").find(id="id_email_language")
    options = {option["value"]: option.get_text() for option in field("option")}
    assert options == {"": "Automatic: Français"} | dict(settings.LANGUAGES)

    data = {"first_name": "Ada", "last_name": "Rossi", "country": "IT"}
    assert client.post(url, data | {"email_language": "de"}).status_code == 302
    member = ClubUser.objects.get(pk=member.pk)
    assert get_email_language(member) == "de"
    # What the empty choice would do, and not what is chosen now.
    assert "Automatic: Français" in client.get(url).content.decode()

    assert client.post(url, data | {"email_language": "xx"}).status_code == 200
    assert client.post(url, data | {"email_language": ""}).status_code == 302
    assert get_email_language(ClubUser.objects.get(pk=member.pk)) == "fr"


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
