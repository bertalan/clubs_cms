"""Every language writes a date in its own order, on the pages and in the emails."""

import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from pathlib import Path
from xml.etree import ElementTree

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import translation
from django.utils.dates import MONTHS, WEEKDAYS
from django.utils.formats import date_format
from django.utils.timezone import localtime
from wagtail.models import Page

from apps.core.models import ContributionPage, ContributionsPage, SearchPage
from apps.events.signals import send_guest_email
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ExternalEventFactory,
    NewsletterFactory,
    translate,
)
from apps.federation.models import ExternalEventComment, FederationInfoPage
from apps.website.models import (
    EventDetailPage,
    EventsPage,
    HomePage,
    NewsIndexPage,
    NewsletterPage,
    NewsPage,
    PartnerIndexPage,
    PartnerPage,
    PressPage,
    PressRelease,
    PrivacyPage,
)

BASE_DIR = Path(__file__).resolve().parents[3]

# A Wednesday. In Rome it is 16:30.
MOMENT = datetime(2099, 12, 9, 15, 30, tzinfo=UTC)
DAY = date(2099, 12, 9)
HOUR = timedelta(hours=1)

WRITTEN = {
    "en": {
        "DATE_FORMAT": "Dec. 9, 2099",
        "WEEKDAY_DATE_FORMAT": "Wednesday, Dec. 9, 2099",
        "DATETIME_FORMAT": "Dec. 9, 2099, 4:30 p.m.",
        "YEAR_MONTH_FORMAT": "December 2099",
        "TIME_FORMAT": "4:30 p.m.",
    },
    "it": {
        "DATE_FORMAT": "9 dicembre 2099",
        "WEEKDAY_DATE_FORMAT": "mercoledì 9 dicembre 2099",
        "DATETIME_FORMAT": "mercoledì 9 dicembre 2099 16:30",
        "YEAR_MONTH_FORMAT": "dicembre 2099",
        "TIME_FORMAT": "16:30",
    },
    "de": {
        "DATE_FORMAT": "9. Dezember 2099",
        "WEEKDAY_DATE_FORMAT": "Mittwoch, 9. Dezember 2099",
        "DATETIME_FORMAT": "9. Dezember 2099 16:30",
        "YEAR_MONTH_FORMAT": "Dezember 2099",
        "TIME_FORMAT": "16:30",
    },
    "fr": {
        "DATE_FORMAT": "9 décembre 2099",
        "WEEKDAY_DATE_FORMAT": "mercredi 9 décembre 2099",
        "DATETIME_FORMAT": "9 décembre 2099 16:30",
        "YEAR_MONTH_FORMAT": "décembre 2099",
        "TIME_FORMAT": "16:30",
    },
    "es": {
        "DATE_FORMAT": "9 de diciembre de 2099",
        "WEEKDAY_DATE_FORMAT": "miércoles, 9 de diciembre de 2099",
        "DATETIME_FORMAT": "9 de diciembre de 2099 a las 16:30",
        "YEAR_MONTH_FORMAT": "diciembre de 2099",
        "TIME_FORMAT": "16:30",
    },
}

# For machines, or the same in every language. The last one is a time with its zone.
FIXED = {"c", "Y-m-d", "Y", "H:i T"}
# The names of Django, and ours in clubcms/formats.
NAMED = re.compile(r"(SHORT_)?(DATE|DATETIME)_FORMAT|(YEAR_MONTH|TIME|WEEKDAY_DATE)_FORMAT")


def test_every_language_of_the_site_is_covered():
    assert set(WRITTEN) == set(dict(settings.LANGUAGES))


@pytest.mark.parametrize("language", WRITTEN)
def test_formats(language):
    with translation.override(language):
        written = {name: date_format(localtime(MOMENT), name) for name in WRITTEN[language]}
    assert written == WRITTEN[language]


def test_italian_days_and_months_are_lowercase():
    with translation.override("it"):
        names = [str(name) for name in (*MONTHS.values(), *WEEKDAYS.values())]
    assert names == [
        "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre",
        "lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica",
    ]  # fmt: skip


def test_no_template_writes_its_own_order():
    folders = [BASE_DIR / "templates", BASE_DIR / "themes", BASE_DIR / "apps"]
    found = [
        f"{path.relative_to(BASE_DIR)}: {used}"
        for folder in folders
        for path in folder.rglob("*")
        if path.suffix in {".html", ".txt", ".xml"}
        for used in re.findall(
            r"""(?:\|(?:date|time):|{%-?\s*now\s+)["']([^"']+)["']""", path.read_text()
        )
        if used not in FIXED and not NAMED.fullmatch(used)
    ]
    assert found == []


# ---------------------------------------------------------------------------
# The pages. English and the two languages with an order of their own.
# ---------------------------------------------------------------------------


@pytest.fixture(params=["en", "it", "de"])
def language(request):
    return request.param


@pytest.fixture
def add(language):
    """A function that publishes a page in the language, below the home page."""

    def publish(model, parent=None, **fields):
        fields = {"title": model.__name__, "slug": f"d-{model.__name__.lower()}"} | fields
        parent = parent or Page.objects.get(depth=2, locale__language_code="en")
        page = parent.add_child(instance=model(**fields))
        return page if language == "en" else translate(page, language)

    return publish


@pytest.fixture
def read(client):
    """A function that opens an address and returns the text a visitor reads."""

    def text_of(url, **params):
        response = client.get(url, params, HTTP_HOST="localhost")
        assert response.status_code == 200
        return visible_text(response.content.decode())

    return text_of


def visible_text(html):
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


@pytest.mark.django_db
def test_news(add, read, language):
    index = add(NewsIndexPage)
    # Below the index in English: the translation finds its own parent.
    parent = NewsIndexPage.objects.get(locale__language_code="en")
    post = add(NewsPage, parent=parent, display_date=DAY)

    assert WRITTEN[language]["DATE_FORMAT"] in read(post.url)
    assert WRITTEN[language]["DATE_FORMAT"] in read(index.url)


@pytest.mark.django_db
def test_events(add, read, language):
    index = add(EventsPage)
    parent = EventsPage.objects.get(locale__language_code="en")
    short = add(
        EventDetailPage, parent=parent, title="Day out", slug="d-short",
        start_date=MOMENT, end_date=MOMENT + 2 * HOUR,
        early_bird_deadline=MOMENT - HOUR, early_bird_discount=10, base_fee=50,
        registration_open=True, registration_deadline=MOMENT - HOUR,
    )  # fmt: skip
    add(
        EventDetailPage, parent=parent, title="Tour", slug="d-long",
        start_date=MOMENT, end_date=MOMENT + timedelta(days=2),
    )  # fmt: skip
    written = WRITTEN[language]

    listing = read(index.url)
    last_day = written["DATE_FORMAT"].replace("9", "11", 1)
    # One day is not a period, whatever the hours are.
    assert listing.count(f"{written['DATE_FORMAT']} –") == 1
    assert f"{written['DATE_FORMAT']} – {last_day}" in listing

    page = read(short.url)
    assert f"{written['WEEKDAY_DATE_FORMAT']} {written['TIME_FORMAT']}" in page
    deadline = written["DATETIME_FORMAT"].replace("16:30", "15:30").replace("4:30", "3:30")
    assert page.count(deadline) == 2


@pytest.mark.django_db
def test_home_and_search(add, read, language):
    home = add(HomePage)
    add(EventDetailPage, title="Winter ride", start_date=MOMENT)
    search = add(SearchPage)

    assert WRITTEN[language]["DATE_FORMAT"] in read(home.url)
    assert WRITTEN[language]["DATE_FORMAT"] in read(search.url, q="Winter")


@pytest.mark.django_db
def test_press_and_privacy(add, read, language):
    PressRelease.objects.create(title="Release", date=DAY, body="<p>Text</p>")
    press = add(PressPage)
    privacy = add(PrivacyPage, last_updated=DAY)

    assert WRITTEN[language]["DATE_FORMAT"] in read(press.url)
    assert WRITTEN[language]["DATE_FORMAT"] in read(privacy.url)


@pytest.mark.django_db
def test_contribution(add, read, language):
    add(ContributionsPage)
    story = add(
        ContributionPage,
        parent=ContributionsPage.objects.get(locale__language_code="en"),
        contribution_type="story",
        moderation_status="approved",
        body=[("rich_text", "<p>Text</p>")],
    )
    ContributionPage.objects.update(first_published_at=MOMENT)

    assert WRITTEN[language]["DATE_FORMAT"] in read(story.url)


@pytest.mark.django_db
def test_partner(add, read, language):
    partner = add(PartnerPage, partnership_start=DAY, partnership_end=DAY)

    assert read(partner.url).count(WRITTEN[language]["YEAR_MONTH_FORMAT"]) == 2


@pytest.mark.django_db
def test_partner_event(add, read, language, client, active_member, all_functions_on):
    client.force_login(active_member)
    page = add(FederationInfoPage)
    event = ExternalEventFactory(start_date=MOMENT, end_date=MOMENT)
    ExternalEventComment.objects.create(
        user=active_member, external_event=event, content="Coming"
    )
    ExternalEventComment.objects.update(created_at=MOMENT)
    route = page.reverse_subpage("event_detail", args=[event.source_club.short_code, event.pk])
    written = WRITTEN[language]
    moment = f"{written['WEEKDAY_DATE_FORMAT']}, {written['TIME_FORMAT']}"

    assert moment in read(page.url + page.reverse_subpage("events_list"))
    detail = read(page.url + route)
    assert f"{moment} – {moment}" in detail
    assert written["DATETIME_FORMAT"] in detail


@pytest.mark.django_db
def test_newsletter(add, read, language, all_functions_on):
    page = add(NewsletterPage)
    letter = NewsletterFactory(status="sent", sent_at=MOMENT, is_public=True)

    assert WRITTEN[language]["DATE_FORMAT"] in read(page.url)
    assert WRITTEN[language]["DATETIME_FORMAT"] in read(f"{page.url}{letter.pk}/")


@pytest.mark.django_db
def test_card_check(read, language, client, all_functions_on):
    owner = ClubUserFactory()
    Page.objects.get(depth=2).add_child(
        instance=PartnerPage(title="Garage", slug="garage", partner_owner=owner)
    )
    ClubUserFactory(card_number="CARD-777", city="Alessandria", membership_expiry=DAY)
    client.force_login(owner)
    with translation.override(language):
        url = reverse("website:verify_member")

    response = client.post(url, {
        "card_number": "CARD-777",
        "verification_type": "city",
        "verification_value": "Alessandria",
    })  # fmt: skip

    assert WRITTEN[language]["DATE_FORMAT"] in visible_text(response.content.decode())


@pytest.mark.django_db
def test_email_to_a_guest(language, mailoutbox):
    registration = EventRegistrationFactory(
        user=None, email="guest@example.com",
        event=EventPageFactory(start_date=MOMENT, end_date=MOMENT),
        payment_provider="bank_transfer", payment_status="pending",
        payment_amount=10, payment_expires_at=MOMENT,
    )  # fmt: skip
    registration.refresh_from_db()

    with translation.override(language):
        send_guest_email(registration)

    text = visible_text(mailoutbox[-1].alternatives[0][0])
    assert text.count(WRITTEN[language]["DATETIME_FORMAT"]) == 2
    without_moments = text.replace(WRITTEN[language]["DATETIME_FORMAT"], "")
    assert WRITTEN[language]["DATE_FORMAT"] in without_moments  # pay before


@pytest.mark.django_db
def test_feed_of_the_events(add, client, language):
    add(EventDetailPage, title="Winter ride", start_date=MOMENT, location_name="Alba")
    with translation.override(language):
        url = reverse("feed-events-rss")
        place = translation.gettext("Location:")

    item = ElementTree.fromstring(client.get(url, HTTP_HOST="localhost").content).find(
        "channel/item"
    )

    description = item.findtext("description")
    assert WRITTEN[language]["DATETIME_FORMAT"] in description
    assert f"{place} Alba" in description
