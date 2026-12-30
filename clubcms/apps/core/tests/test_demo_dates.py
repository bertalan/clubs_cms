"""The demo looks alive on the day it is loaded, not on the day it was written."""

import json
import re
import sqlite3
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.core.demo import data_en, data_it, loader
from apps.members.models import ClubUser
from apps.website.models import EventDetailPage, EventsPage, NewsPage, PressRelease

pytestmark = pytest.mark.django_db

LANGUAGES = {"en": data_en.DATA, "it": data_it.DATA}


@pytest.fixture()
def fixtures(settings, tmp_path):
    settings.BASE_DIR = tmp_path
    call_command("build_demo_db", verbosity=0)
    return tmp_path / "fixtures" / "demo"


@pytest.fixture()
def load(fixtures):
    def run(today):
        class LoadDate(date):
            @classmethod
            def today(cls):
                return today

        with (
            patch.object(loader, "date", LoadDate),
            patch.object(loader.DemoLoader, "_download_images", lambda self: {}),
        ):
            call_command("load_demo", "--lang=en", "--primary", "--flush", "--apply")
            call_command("load_demo", "--lang=it", "--apply")

    return run


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_built_fixture_holds_days_and_not_dates(fixtures, language):
    read = sqlite3.connect(fixtures / f"demo_{language}.sqlite3").execute
    days = [value for (value,) in read("SELECT membership_expiry FROM members")]
    days += [value for (value,) in read("SELECT pub_date FROM press_releases")]
    for page_type, field in (("event", "start_date"), ("news", "display_date")):
        pages = read("SELECT fields FROM pages WHERE page_type = ?", (page_type,))
        days += [json.loads(fields)[field] for (fields,) in pages]
    assert len(days) == 5 + 2 + 8 + 6
    assert all(re.fullmatch(r"[+-]\d+", day) for day in days)


def test_a_fixture_loaded_three_months_later_is_still_fresh(load):
    today = timezone.localdate() + timedelta(days=90)
    load(today)

    members = ClubUser.objects.exclude(membership_expiry=None)
    days = sorted((member.membership_expiry - today).days for member in members)
    assert len(set(days)) == 5
    # The reminder leaves 30 and 7 days before the end: one member is there.
    assert days[0] == 30 and days[1] > 90
    marco = members.get(username="demo_marco")
    assert marco.birth_date == date(1985, 3, 15)
    assert marco.membership_date == date(2019, 1, 15)

    for article in NewsPage.objects.all():
        assert today - timedelta(days=60) <= article.display_date < today
    released = PressRelease.objects.values_list("date", flat=True)
    assert today - timedelta(days=30) <= max(released) < today
    assert min(released) > today - timedelta(days=365)

    starts = EventDetailPage.objects.values_list("start_date", flat=True)
    assert min(starts).date() < today < max(starts).date()


def test_both_lists_of_events_have_something(load, rf):
    load(timezone.localdate())

    for language in LANGUAGES:
        page = EventsPage.objects.get(locale__language_code=language)
        coming, past = (
            list(page.get_context(rf.get("/", query))["event_pages"])
            for query in ({}, {"show": "past"})
        )
        assert (len(coming), len(past)) == (6, 2)
        for event in past:
            assert event.intro and event.body and event.category
            assert not event.is_registration_open


@pytest.mark.parametrize("data", LANGUAGES.values(), ids=LANGUAGES)
def test_no_page_is_lost_because_two_share_a_slug(data):
    slugs = [page["slug"] for page in data["pages"]]
    assert len(slugs) == len(set(slugs))


@pytest.mark.parametrize("data", LANGUAGES.values(), ids=LANGUAGES)
def test_nothing_names_the_year_of_writing(data):
    text = json.dumps(data, ensure_ascii=False)
    assert re.findall(r".{30}\b20(?:2[5-9]|3\d)\b.{10}", text) == []
