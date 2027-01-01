"""What a person wrote or asked is listed once, in the language of the page."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.db.models.fields import BLANK_CHOICE_LABEL
from django.utils import timezone
from wagtail.models import Locale, Page

from apps.core.library_texts import LIBRARY_TEXTS
from apps.core.models import ContributionPage, ContributionsPage, SearchPage
from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembersAreaPage, MembershipRequest

pytestmark = pytest.mark.django_db


@pytest.fixture
def home():
    return Page.objects.get(depth=2)


@pytest.fixture
def italian():
    return Locale.objects.get_or_create(language_code="it")[0]


@pytest.fixture
def member(client):
    member = ClubUserFactory(membership_expiry=timezone.localdate() + timedelta(days=9))
    client.force_login(member)
    return member


def read(client, address):
    return BeautifulSoup(client.get(address).content, "html.parser").main


# -- The own contributions --------------------------------------------------------


@pytest.fixture
def hub(home):
    return home.add_child(instance=ContributionsPage(title="Contributions", slug="hub"))


@pytest.fixture
def story(hub, member):
    return hub.add_child(
        instance=ContributionPage(
            title="The ride",
            slug="ride",
            contribution_type="story",
            owner=member,
            author=member,
        )
    )


def translated(story, italian, **values):
    other = story.copy_for_translation(italian, copy_parents=True)
    for name, value in values.items():
        setattr(other, name, value)
    other.save()
    return other


def titles(client, address):
    return [
        (title.get_text(), title.get("lang"))
        for title in read(client, address).select(".contribution-card__title")
    ]


def test_a_story_in_two_languages_is_listed_once(client, hub, story, italian):
    translated(story, italian, title="Il giro", live=True)

    assert titles(client, hub.url) == [("The ride", None)]


def test_the_draft_of_a_translation_does_not_hide_the_published_story(
    client, hub, story, italian
):
    """In the list it would say that the story still waits."""
    other = translated(story, italian, title="Il giro", live=True)
    Page.objects.filter(pk=story.pk).update(live=False)

    assert titles(client, hub.url) == [("Il giro", "it")]
    Page.objects.filter(pk=other.pk).update(live=False)
    assert titles(client, hub.url) == [("The ride", None)]


# -- The plan of a request --------------------------------------------------------


def test_a_request_has_the_name_of_the_plan_in_the_language_of_the_page(
    client, home, member, italian
):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    english = ProductFactory(name="Standard", description="All the events")
    asked = ProductFactory(
        name="Ordinaria",
        description="Tutti gli eventi",
        locale=italian,
        translation_key=english.translation_key,
    )

    def check(path):
        part = str(read(client, area.url + path))
        assert "Standard" in part, path
        assert "Ordinaria" not in part, path
        assert "Tutti gli eventi" not in part, path

    check(f"membership-request/{asked.pk}/")
    waiting = MembershipRequest.objects.create(user=member, product=asked)
    for status in ("approved", "rejected"):
        MembershipRequest.objects.create(
            user=member, product=asked, status=status, processed_at=timezone.now()
        )

    for path in ("card/", "membership-requests/", f"request/{waiting.pk}/"):
        check(path)


# -- The search, and the texts of the libraries -----------------------------------


def test_the_results_per_page_are_named_once(client, home):
    search = home.add_child(instance=SearchPage(title="Search", slug="search"))

    form = read(client, search.url + "?q=ride").select_one(".search-results__per-page")

    assert form.get_text().lower().count("per page") == 1


def test_the_catalogs_have_the_empty_choice_of_django():
    assert str(BLANK_CHOICE_LABEL) in LIBRARY_TEXTS
