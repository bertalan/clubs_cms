"""
An event is one, however many languages its page has.

Every language version is a page of its own: the registrations made from all of
them share the places, the waiting list and the rules of the original version.
"""

import re
import time
from datetime import UTC, timedelta
from functools import partial

import pytest
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.utils.translation import override
from wagtail.models import Locale, Page
from wagtail_localize.fields import copy_synchronised_fields
from wagtail_localize.models import Translation, TranslationSource
from wagtail_localize.segments.extract import extract_segments

from apps.events.models import (
    EventFavorite,
    EventRegistration,
    EventRegistrationQuerySet,
    PricingTier,
)
from apps.events.tests.test_seats import register, status_of
from apps.events.transfers import cancel_overdue_registration
from apps.events.utils import (
    calculate_price,
    events_area_url,
    generate_ics,
    promote_from_waitlist,
)
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    accepted_conditions,
    translate,
)
from apps.notifications.models import NotificationQueue
from apps.website.models import EventDetailPage

pytestmark = pytest.mark.django_db


def in_languages(*languages, **fields):
    """An event in English, the original, and its page in each of *languages*."""
    event = EventPageFactory(**fields)
    return [event, *[translate(event, language) for language in languages]]


def fresh(page):
    """The page as a new request reads it."""
    return EventDetailPage.objects.get(pk=page.pk)


def text_of(response):
    return " ".join(response.text.split())


@pytest.fixture()
def member(client):
    member = ClubUserFactory()
    client.force_login(member)
    return member


# ---------------------------------------------------------------------------
# Places
# ---------------------------------------------------------------------------


def test_the_people_of_every_language_take_the_same_places(client):
    pages = in_languages("it", "de", max_attendees=10)
    for page, guests in zip(pages, (0, 1, 2)):
        EventRegistrationFactory(event=page, guests=guests)
    EventRegistrationFactory(event=EventPageFactory(), guests=5)

    for page in map(fresh, pages):
        assert page.confirmed_count == 6
        assert page.spots_remaining == 4
    assert "6 attendees / 10" in text_of(client.get(pages[0].url))
    assert "Places left: 4" in client.get(pages[0].url + "register/").text


def test_an_event_full_in_one_language_is_full_in_all(client):
    english, italian = in_languages("it", max_attendees=2)
    EventRegistrationFactory(event=italian, guests=1)

    refused = register(client, english)

    assert "This event is full." in refused.text
    assert not english.registrations.exists()
    assert not fresh(english).is_registration_open


def test_a_group_waits_for_the_places_taken_in_another_language(client):
    english, italian = in_languages("it", max_attendees=4)
    EventRegistrationFactory(event=italian, guests=2)

    register(client, english, guests=1)

    assert english.registrations.get().status == "waitlist"


def test_two_languages_at_the_same_time_stay_in_the_limit(in_threads, monkeypatch):
    def slow_seats(queryset, seats=EventRegistrationQuerySet.seats):
        taken = seats(queryset)
        time.sleep(0.2)
        return taken

    def clean_up():
        for page in [*pages, home]:
            Page.objects.get(pk=page.pk).specific.delete()
        Locale.objects.exclude(pk__in=languages).delete()
        Session.objects.all().delete()

    languages = list(Locale.objects.values_list("pk", flat=True))
    [pages] = in_threads(partial(in_languages, "it", max_attendees=3))
    home = pages[1].get_parent()  # the translation needed one too
    try:
        monkeypatch.setattr(EventRegistrationQuerySet, "seats", slow_seats)
        in_threads(
            *[
                partial(register, Client(), page, guests=1, email=f"{n}@example.org")
                for n, page in enumerate(pages * 2)
            ]
        )
        statuses = sorted(
            EventRegistration.objects.filter(event__in=pages).values_list("status", flat=True)
        )
    finally:
        in_threads(clean_up)

    assert statuses == ["registered", "waitlist", "waitlist", "waitlist"]


# ---------------------------------------------------------------------------
# One registration for each person
# ---------------------------------------------------------------------------


def test_a_person_registers_once_for_all_languages(client, member):
    english, italian = in_languages("it")
    EventRegistrationFactory(event=italian, user=member)

    response = register(client, english)

    assert "You are already registered for this event." in response.text
    assert member.event_registrations.count() == 1


def test_every_language_shows_that_the_person_is_registered(client, member):
    english, italian = in_languages("it")
    EventRegistrationFactory(event=italian, user=member)

    assert "You are registered" in client.get(english.url).text


def test_old_registrations_of_one_person_in_two_languages(client, member, events_area_page):
    english, italian = in_languages("it", max_attendees=2)
    first = EventRegistrationFactory(event=italian, user=member)
    second = EventRegistrationFactory(event=english, user=member, status="waitlist")

    # Both stay, and the one with a place counts more than the one that waits.
    assert "You are registered" in client.get(english.url).text
    assert fresh(english).confirmed_count == 1
    mine = client.get(events_area_url("my_registrations"))
    assert {r.pk for r in mine.context["registrations"]} == {first.pk, second.pk}

    client.post(events_area_url("cancel", args=[first.pk]))

    assert status_of(first) == "cancelled"
    assert status_of(second) == "registered"


# ---------------------------------------------------------------------------
# The waiting list
# ---------------------------------------------------------------------------


def test_a_cancellation_gives_the_places_to_every_language(client, member, events_area_page):
    english, italian, german = in_languages("it", "de", max_attendees=2)
    mine = EventRegistrationFactory(event=english, user=member, guests=1)
    waiting = [
        EventRegistrationFactory(event=page, status="waitlist")
        for page in (german, italian, english)
    ]

    client.post(events_area_url("cancel", args=[mine.pk]))

    assert [status_of(r) for r in waiting] == ["registered", "registered", "waitlist"]


def test_an_overdue_registration_gives_its_places_to_another_language():
    english, italian = in_languages("it", max_attendees=1)
    overdue = EventRegistrationFactory(
        event=italian, payment_provider="bank_transfer", payment_status="expired"
    )
    waiting = EventRegistrationFactory(event=english, status="waitlist")

    assert cancel_overdue_registration(overdue.pk)

    assert status_of(waiting) == "registered"


# ---------------------------------------------------------------------------
# The rules of the original version
# ---------------------------------------------------------------------------


RULES = {
    "start_date",
    "end_date",
    "registration_open",
    "registration_deadline",
    "max_attendees",
    "base_fee",
    "early_bird_discount",
    "early_bird_deadline",
    "member_discount_percent",
    "passenger_fee",
    "passenger_member_discount_percent",
    "passenger_included",
}


def test_the_rules_are_synchronised_and_not_translated():
    """What wagtail-localize does with them, without any setting of ours."""
    event = EventPageFactory(
        max_attendees=30,
        base_fee=25,
        early_bird_discount=10,
        end_date=timezone.now() + timedelta(days=31),
    )
    PricingTier.objects.create(event_page=event, label="Soon", days_before=9, discount_percent=5)
    event = fresh(event)
    offered = {segment.path.split(".")[0] for segment in extract_segments(event)}
    copy = EventDetailPage(start_date=timezone.now())

    copy_synchronised_fields(event, copy)

    assert "title" in offered
    assert not offered & (RULES | {"pricing_tiers"})
    assert {name: getattr(copy, name) for name in RULES} == {
        name: getattr(event, name) for name in RULES
    }
    assert [tier.label for tier in copy.pricing_tiers.all()] == ["Soon"]


def test_the_original_decides_when_the_versions_differ(client):
    english, italian = in_languages("it", max_attendees=5, base_fee=40)
    PricingTier.objects.create(
        event_page=english, label="Soon", days_before=1, discount_percent=50
    )
    EventDetailPage.objects.filter(pk=italian.pk).update(max_attendees=50, base_fee=10)
    EventRegistrationFactory(event=english, guests=3)

    italian = fresh(italian)
    assert italian.spots_remaining == 1
    assert calculate_price(italian)["final_price"] == 20
    html = text_of(client.get(italian.url))
    assert "20,00" in html and "/ 5" in html and "/ 50" not in html

    register(client, italian, guests=1, **accepted_conditions())
    registration = italian.registrations.get()
    assert (registration.status, registration.payment_amount) == ("waitlist", 40)


@pytest.mark.parametrize(
    "rule",
    [
        {"registration_open": False},
        {"registration_deadline": timezone.now() - timedelta(days=1)},
        {"start_date": timezone.now() - timedelta(days=1)},
    ],
)
def test_an_event_closed_in_the_original_is_closed_in_all(client, rule):
    english, italian = in_languages("it")
    EventDetailPage.objects.filter(pk=english.pk).update(**rule)

    assert not fresh(italian).is_registration_open
    register(client, italian)
    assert not italian.registrations.exists()


def test_people_read_the_date_of_the_original(client, member):
    english, italian = in_languages("it")
    moved = timezone.now() + timedelta(days=60)
    EventDetailPage.objects.filter(pk=english.pk).update(start_date=moved)

    assert f'datetime="{localtime(moved).isoformat()[:16]}' in client.get(italian.url).text

    register(client, italian)
    notification = NotificationQueue.objects.get(recipient=member)
    with override("en"):  # the language of the member, who has not chosen another one
        assert date_format(localtime(moved), "DATETIME_FORMAT") in notification.body


def test_the_original_is_the_version_that_was_translated():
    """The default language is the original only if wagtail-localize knows nothing."""
    english, italian = in_languages("it")
    assert fresh(italian).original == fresh(english).original == english

    source, _created = TranslationSource.get_or_create_from_instance(italian)
    Translation.objects.create(source=source, target_locale=english.locale)

    assert fresh(italian).original == fresh(english).original == italian


def test_the_preview_of_the_original_uses_what_is_being_written():
    english, _italian = in_languages("it", max_attendees=5)
    english = fresh(english)
    english.max_attendees = 9

    assert english.spots_remaining == 9


def test_staff_read_where_to_change_the_rules(client):
    english, italian = in_languages("it")
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    def note_about(page):
        html = client.get(reverse("wagtailadmin_pages:edit", args=[page.pk])).text
        return "the same in every language" in html

    assert note_about(italian)
    assert not note_about(english)
    link = reverse("wagtailadmin_pages:edit", args=[english.pk])
    html = client.get(reverse("wagtailadmin_pages:edit", args=[italian.pk])).text
    assert f'<a href="{link}">Original page: {english.title} (English)</a>' in html


# ---------------------------------------------------------------------------
# Removing a language
# ---------------------------------------------------------------------------


def test_a_removed_translation_leaves_its_registrations_to_the_event():
    english, italian, german = in_languages("it", "de", max_attendees=3)
    registrations = [
        EventRegistrationFactory(event=page) for page in (italian, german, english)
    ]

    italian.delete()
    assert [r.event_id for r in EventRegistration.objects.order_by("pk")] == [
        english.pk, german.pk, english.pk,
    ]
    assert fresh(german).confirmed_count == 3

    english.delete()
    assert {r.event_id for r in EventRegistration.objects.all()} == {german.pk}
    assert EventRegistration.objects.count() == len(registrations)

    german.delete()
    assert not EventRegistration.objects.exists()


def test_removing_every_language_together_removes_the_registrations():
    english, italian = in_languages("it")
    for page in (english, italian):
        EventRegistrationFactory(event=page)

    EventDetailPage.objects.filter(pk__in=[english.pk, italian.pk]).delete()

    assert not EventRegistration.objects.exists()


# ---------------------------------------------------------------------------
# Favourites, calendars and partners: one event, not one for each language
# ---------------------------------------------------------------------------


def titles_in(calendar):
    return re.findall(r"SUMMARY:(.*?)\r?\n", calendar)


def translated_event(**fields):
    english, italian = in_languages("it", title="Winter ride", **fields)
    italian.title = "Giro d'inverno"
    italian.save()
    return english, italian


def test_a_favourite_is_the_same_in_every_language(client, member):
    english, italian = in_languages("it")

    client.post(english.url + "toggle-favorite/")
    assert client.get(italian.url).context["is_favorited"]

    cache.clear()  # two clicks in a second are one
    client.post(italian.url + "toggle-favorite/")
    assert not member.favorite_events.exists()


@pytest.mark.parametrize("days, route", [(30, "my_events"), (-30, "my_events_archive")])
def test_the_favourites_list_each_event_once(client, member, events_area_page, days, route):
    english, italian = translated_event(start_date=timezone.now() + timedelta(days=days))
    for page in (english, italian):  # saved before the favourites were shared
        EventFavorite.objects.create(user=member, event=page)

    html = client.get(events_area_url(route)).text

    assert "Winter ride" in html
    assert "Giro d&#x27;inverno" not in html

    cache.clear()
    client.post(english.url + "toggle-favorite/")
    assert not member.favorite_events.exists()


@pytest.mark.parametrize(
    "language, title", [("en", "Winter ride"), ("it", "Giro d'inverno"), ("de", "Winter ride")]
)
def test_the_calendars_have_each_event_once(client, member, language, title):
    english, italian = translated_event()
    EventFavorite.objects.create(user=member, event=italian)

    with override(language):
        for name in ("events:all_events_ics", "events:my_events_ics"):
            assert titles_in(client.get(reverse(name)).text) == [title]


def test_a_calendar_knows_that_two_languages_are_the_same_event():
    english, italian = translated_event()
    moved = timezone.now() + timedelta(days=60)
    EventDetailPage.objects.filter(pk=english.pk).update(start_date=moved)

    calendar = generate_ics([fresh(english), fresh(italian)])

    assert set(re.findall(r"UID:(\S+)", calendar)) == {f"event-{english.pk}@clubcms"}
    assert set(re.findall(r"DTSTART:(\S+)", calendar)) == {f"{moved.astimezone(UTC):%Y%m%dT%H%M%SZ}"}


def test_the_feed_has_each_event_once(client):
    translated_event()

    feed = client.get("/feed/events/rss/", follow=True).text

    assert "Winter ride" in feed
    assert "Giro" not in feed


def test_a_hidden_original_does_not_hide_the_event(client):
    english, _italian = translated_event()
    english.unpublish()

    assert titles_in(client.get(reverse("events:all_events_ics")).text) == ["Giro d'inverno"]


def test_promotion_with_only_a_translation_left_online():
    english, italian = in_languages("it", max_attendees=1)
    waiting = EventRegistrationFactory(event=italian, status="waitlist")
    english.unpublish()

    assert promote_from_waitlist(fresh(italian)) == [waiting]
