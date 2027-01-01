"""A club adds the sections of its site from the panel, once in each language."""

import pytest
from django.urls import reverse
from wagtail.models import Page, Site
from wagtail.test.utils.form_data import nested_form_data, rich_text

from apps.core.models import ContributionsPage, SearchPage
from apps.factories import EventsAreaPageFactory, translate
from apps.federation.models import FederationInfoPage
from apps.members.models import MembersAreaPage
from apps.mutual_aid.models import MutualAidPage
from apps.notifications.models import NotificationsPage
from apps.places.models import PlaceIndexPage
from apps.website.models import (
    AboutPage,
    ContactPage,
    EventsPage,
    GalleryPage,
    HomePage,
    MembershipPlansPage,
    NewsIndexPage,
    NewsletterPage,
    PartnerIndexPage,
    PressPage,
    PrivacyPage,
    SaleConditionsPage,
    TransparencyPage,
)
from apps.website.models.pages import EventsAreaPage

pytestmark = pytest.mark.django_db

ONE_PER_LANGUAGE = {
    AboutPage, ContactPage, ContributionsPage, EventsAreaPage, EventsPage,
    FederationInfoPage, GalleryPage, MembersAreaPage, MembershipPlansPage, MutualAidPage,
    NewsIndexPage, NewsletterPage, NotificationsPage, PartnerIndexPage, PlaceIndexPage,
    PressPage, PrivacyPage, SaleConditionsPage, SearchPage,
}  # fmt: skip


@pytest.fixture
def home():
    root = Page.get_first_root_node()
    home = root.add_child(instance=HomePage(title="Home", slug="club"))
    Site.objects.update(root_page=home)
    Site.clear_site_root_paths_cache()
    return home


def offered_below(parent):
    """The types in "Add child page"."""
    return {model for model in type(parent).allowed_subpage_models() if model.can_create_at(parent)}


def test_the_home_page_offers_the_missing_sections(home):
    assert offered_below(home) == ONE_PER_LANGUAGE | {TransparencyPage}


@pytest.mark.parametrize("model", ONE_PER_LANGUAGE, ids=lambda model: model.__name__)
def test_a_section_is_there_once_in_each_language(home, model):
    italian_home = translate(home, "it")
    required = {"body": "<p>Text</p>"} if model is SaleConditionsPage else {}

    section = home.add_child(instance=model(title="Section", slug="section", **required))
    assert not model.can_create_at(home)
    assert model.can_create_at(italian_home)

    translate(section, "it")
    assert not model.can_create_at(italian_home)

    section.delete()
    assert model.can_create_at(home)


def test_a_club_can_have_more_pages_of_documents(home):
    home.add_child(instance=TransparencyPage(title="Documents", slug="documents"))

    assert TransparencyPage.can_create_at(home)


@pytest.mark.parametrize("model", [SearchPage, NotificationsPage])
def test_the_sections_without_pages_offer_nothing(home, model):
    section = home.add_child(instance=model(title="Section", slug="section"))

    assert offered_below(section) == set()


def add_from_the_panel(client, parent, title):
    url = reverse("wagtailadmin_pages:add", args=["website", "eventsareapage", parent.pk])
    data = {"title": title, "slug": "registrations", "intro": rich_text("")}
    form = nested_form_data(data | {"action-publish": "1"})
    form |= {
        "comments-TOTAL_FORMS": "0",
        "comments-INITIAL_FORMS": "0",
        "comments-MIN_NUM_FORMS": "0",
        "comments-MAX_NUM_FORMS": "",
    }
    return client.post(url, form)


def test_the_panel_adds_the_registrations_of_the_members(home, admin_client):
    choice = admin_client.get(reverse("wagtailadmin_pages:add_subpage", args=[home.pk]))
    assert reverse(
        "wagtailadmin_pages:add", args=["website", "eventsareapage", home.pk]
    ) in choice.text

    add_from_the_panel(admin_client, home, "My registrations")

    page = EventsAreaPage.objects.get()
    assert page.live
    assert page.get_parent().pk == home.pk


def test_a_section_added_in_two_languages_is_the_same_section(home, admin_client):
    """The switch of the language and the links between the pages follow the translations."""
    english = EventsAreaPageFactory(parent=home)
    italian_home = translate(home, "it")

    add_from_the_panel(admin_client, italian_home, "Le mie iscrizioni")

    italian = EventsAreaPage.objects.get(locale=italian_home.locale)
    assert italian.translation_key == english.translation_key
    # Also after another version is published from the panel.
    italian.save_revision().publish()
    italian.refresh_from_db()
    assert english.get_translation(italian_home.locale).pk == italian.pk
