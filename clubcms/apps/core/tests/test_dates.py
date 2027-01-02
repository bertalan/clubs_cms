"""Every language writes a date in its own order, on the pages and in the emails."""

import ast
import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from pathlib import Path
from xml.etree import ElementTree

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.messages import get_messages
from django.db.models import DateField
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.dates import MONTHS, WEEKDAYS
from django.utils.formats import date_format
from django.utils.timezone import localtime
from wagtail.models import Page
from wagtail.users.models import UserProfile

from apps.core.models import ContributionPage, ContributionsPage, SearchPage
from apps.events.signals import send_registration_email
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ExternalEventFactory,
    NewsletterFactory,
    SaleConditionsPageFactory,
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
    VerificationLog,
)

BASE_DIR = Path(__file__).resolve().parents[3]

# A Wednesday. In Rome it is 16:30.
MOMENT = datetime(2099, 12, 9, 15, 30, tzinfo=UTC)
DAY = date(2099, 12, 9)
HOUR = timedelta(hours=1)

WRITTEN = {
    "en": {
        "DATE_FORMAT": "9 Dec 2099",
        "WEEKDAY_DATE_FORMAT": "Wednesday, 9 Dec 2099",
        "DATETIME_FORMAT": "9 Dec 2099, 16:30",
        "SHORT_DATE_FORMAT": "9 Dec 2099",
        "SHORT_DATETIME_FORMAT": "9 Dec 2099, 16:30",
        "YEAR_MONTH_FORMAT": "Dec 2099",
        "TIME_FORMAT": "16:30",
    },
    "it": {
        "DATE_FORMAT": "9 dicembre 2099",
        "WEEKDAY_DATE_FORMAT": "mercoledì 9 dicembre 2099",
        "DATETIME_FORMAT": "mercoledì 9 dicembre 2099 16:30",
        "SHORT_DATE_FORMAT": "9 dic 2099",
        "SHORT_DATETIME_FORMAT": "9 dic 2099, 16:30",
        "YEAR_MONTH_FORMAT": "dicembre 2099",
        "TIME_FORMAT": "16:30",
    },
    "de": {
        "DATE_FORMAT": "9. Dezember 2099",
        "WEEKDAY_DATE_FORMAT": "Mittwoch, 9. Dezember 2099",
        "DATETIME_FORMAT": "9. Dezember 2099 16:30",
        "SHORT_DATE_FORMAT": "9. Dez. 2099",
        "SHORT_DATETIME_FORMAT": "9. Dez. 2099, 16:30",
        "YEAR_MONTH_FORMAT": "Dezember 2099",
        "TIME_FORMAT": "16:30",
    },
    "fr": {
        "DATE_FORMAT": "9 décembre 2099",
        "WEEKDAY_DATE_FORMAT": "mercredi 9 décembre 2099",
        "DATETIME_FORMAT": "9 décembre 2099 16:30",
        "SHORT_DATE_FORMAT": "9 déc. 2099",
        "SHORT_DATETIME_FORMAT": "9 déc. 2099, 16:30",
        "YEAR_MONTH_FORMAT": "décembre 2099",
        "TIME_FORMAT": "16:30",
    },
    "es": {
        "DATE_FORMAT": "9 de diciembre de 2099",
        "WEEKDAY_DATE_FORMAT": "miércoles, 9 de diciembre de 2099",
        "DATETIME_FORMAT": "9 de diciembre de 2099 a las 16:30",
        "SHORT_DATE_FORMAT": "9 dic 2099",
        "SHORT_DATETIME_FORMAT": "9 dic 2099, 16:30",
        "YEAR_MONTH_FORMAT": "diciembre de 2099",
        "TIME_FORMAT": "16:30",
    },
}

# The months of a short date, from the CLDR (the pattern yMMMd). Never numbers: 04/03 is
# April for some readers and March for others.
SHORT_MONTHS = {
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec",
    "it": "gen feb mar apr mag giu lug ago set ott nov dic",
    "de": "Jan. Feb. März Apr. Mai Juni Juli Aug. Sept. Okt. Nov. Dez.",
    "fr": "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.",
    "es": "ene feb mar abr may jun jul ago sept oct nov dic",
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


@pytest.mark.parametrize("language", WRITTEN)
def test_the_twelve_months_of_a_short_date(language):
    point = "." if language == "de" else ""
    months = SHORT_MONTHS[language].split()
    with translation.override(language):
        written = [
            date_format(date(2026, number, 3), "SHORT_DATE_FORMAT") for number in range(1, 13)
        ]
    assert written == [f"3{point} {month} 2026" for month in months]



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


def raw_dates(code, fields):
    """
    The date fields that become a text without date_format, and so read 2099-12-09.

    It sees ``"..." % {"day": user.expiry}``, ``.format()``, ``str()`` and f-strings, and
    the order written by hand in a ``__str__``. A date kept in a variable gets past it.
    """
    for node in ast.walk(ast.parse(code)):
        values = []
        match node:
            case ast.FormattedValue(value=value, format_spec=None):
                values = [value]
            case ast.BinOp(op=ast.Mod(), right=ast.Dict(values=values)):
                pass
            case ast.BinOp(op=ast.Mod(), right=ast.Tuple(elts=values)):
                pass
            case ast.BinOp(op=ast.Mod(), right=value):
                values = [value]
            case ast.Call(func=ast.Name(id="str"), args=values):
                pass
            case ast.Call(func=ast.Attribute(attr="format"), args=args, keywords=named):
                values = [*args, *(one.value for one in named)]
            case ast.FunctionDef(name="__str__"):
                for spec in ast.walk(node):
                    if isinstance(spec, ast.FormattedValue) and spec.format_spec:
                        if "%" in ast.unparse(spec.format_spec):
                            yield ast.unparse(spec.value)
        for value in values:
            if isinstance(value, ast.Attribute) and value.attr in fields:
                yield ast.unparse(value)


@pytest.mark.parametrize(
    ("code", "found"),
    [
        ('_("Until %(day)s") % {"day": user.expiry}', ["user.expiry"]),
        ('_("Until %s") % user.expiry', ["user.expiry"]),
        ('_("%s until %s") % (user.name, user.expiry)', ["user.expiry"]),
        ('_("Until {day}").format(day=user.expiry)', ["user.expiry"]),
        ('f"Until {user.expiry}"', ["user.expiry"]),
        ('"Until " + str(user.expiry)', ["user.expiry"]),
        ('def __str__(self): return f"{self.expiry:%d/%m}"', ["self.expiry"]),
        ('_("Until %(day)s") % {"day": date_format(user.expiry)}', []),
        ('f"backup_{run.expiry:%Y%m%d}.gz"', []),
        ('logger.info("Until %s", user.expiry)', []),
        ("left = days % 7", []),
    ],
)
def test_the_search_in_the_code(code, found):
    assert list(raw_dates(code, {"expiry"})) == found


def test_no_message_writes_a_raw_date():
    fields = {
        field.name
        for model in apps.get_models()
        for field in model._meta.concrete_fields
        if isinstance(field, DateField)  # a DateTimeField too
    }
    found = [
        f"{path.relative_to(BASE_DIR)}: {date}"
        for path in (BASE_DIR / "apps").rglob("*.py")
        if not {"tests", "migrations"} & set(path.parts)
        for date in raw_dates(path.read_text(), fields)
    ]
    assert not found, "\n".join(found)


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
    SaleConditionsPageFactory()  # or nobody can register for an event with a price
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
    # A day is written once, with its hours.
    assert f"{written['WEEKDAY_DATE_FORMAT']}, {written['TIME_FORMAT']} – 18:30" in page
    deadline = written["DATETIME_FORMAT"].replace("16:30", "15:30")
    assert page.count(deadline) == 2


@pytest.mark.parametrize(
    "lasts, end",
    [
        (None, ""),
        (timedelta(0), ""),  # an end written as the start says nothing
        (2 * HOUR, " – 18:30"),
        (timedelta(days=2), " – {last}, 16:30"),
    ],
)
def test_when_an_event_is(language, lasts, end):
    """The same words on every page: ``includes/event_dates.html``."""
    last_day = localtime(MOMENT) + timedelta(days=2)
    with translation.override(language):
        html = render_to_string(
            "includes/event_dates.html",
            {"start": MOMENT, "end": lasts if lasts is None else MOMENT + lasts},
        )
        last = date_format(last_day, "WEEKDAY_DATE_FORMAT")

    day = WRITTEN[language]["WEEKDAY_DATE_FORMAT"]
    assert visible_text(html) == f"{day}, 16:30" + end.format(last=last)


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
    event = ExternalEventFactory(start_date=MOMENT, end_date=MOMENT + timedelta(days=7))
    ExternalEventComment.objects.create(
        user=active_member, external_event=event, content="Coming"
    )
    ExternalEventComment.objects.update(created_at=MOMENT)
    route = page.reverse_subpage("event_detail", args=[event.source_club.short_code, event.pk])
    written = WRITTEN[language]
    moment = f"{written['WEEKDAY_DATE_FORMAT']}, {written['TIME_FORMAT']}"

    assert moment in read(page.url + page.reverse_subpage("events_list"))
    detail = read(page.url + route)
    assert f"{moment} – {moment.replace('9', '16', 1)}" in detail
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
        send_registration_email(registration)

    text = visible_text(mailoutbox[-1].alternatives[0][0])
    assert text.count(WRITTEN[language]["DATETIME_FORMAT"]) == 2
    without_moments = text.replace(WRITTEN[language]["DATETIME_FORMAT"], "")
    assert WRITTEN[language]["DATE_FORMAT"] in without_moments  # pay before


@pytest.mark.django_db
def test_message_after_a_renewal(client, language):
    admin = ClubUserFactory(is_superuser=True)
    UserProfile.objects.create(user=admin, preferred_language=language)
    member = ClubUserFactory(
        card_number="CARD-778", membership_expiry=DAY - timedelta(days=365)
    )
    client.force_login(admin)

    response = client.post(
        reverse("members_renew_card", args=[member.pk]), {"shown": member.card_as_shown}
    )

    (message,) = get_messages(response.wsgi_request)
    assert WRITTEN[language]["DATE_FORMAT"] in str(message)


def test_names_with_a_date(language):
    release = PressRelease(title="Release", date=DAY)
    check = VerificationLog(card_number="CARD-777", result="success", created_at=MOMENT)
    with translation.override(language):
        moment = date_format(localtime(MOMENT), "SHORT_DATETIME_FORMAT")

        assert str(release) == f"Release ({WRITTEN[language]['DATE_FORMAT']})"
        assert str(check).endswith(f"({moment})")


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
