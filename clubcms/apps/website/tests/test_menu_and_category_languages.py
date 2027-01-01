"""The menu, the footer and the categories in the language of the page."""

from datetime import timedelta
from importlib import import_module

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override
from wagtail.models import Locale, Page, ReferenceIndex, Site
from wagtail_localize.models import Translation
from wagtail_localize.segments.extract import extract_segments

from apps.core.demo import photos
from apps.core.forms import EventSubmissionForm, NewsSubmissionForm
from apps.factories import (
    ClubUserFactory,
    FooterFactory,
    FooterMenuItemFactory,
    FooterSocialLinkFactory,
    NavbarFactory,
    NavbarItemFactory,
    translate,
)
from apps.website.models import (
    EventCategory,
    EventDetailPage,
    EventsPage,
    Footer,
    HomePage,
    Navbar,
    NavbarItem,
    NewsCategory,
    NewsIndexPage,
    NewsPage,
    PartnerCategory,
    PartnerIndexPage,
    PartnerPage,
    Product,
    SiteSettings,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def italian():
    return Locale.objects.get_or_create(language_code="it")[0]


@pytest.fixture
def home(italian):
    """The home page in English, with its Italian version."""
    page = Page.objects.get(depth=1).add_child(instance=HomePage(title="Home", slug="tongues"))
    Site.objects.filter(is_default_site=True).update(root_page=page)
    translate(page, "it")
    return page


@pytest.fixture
def menu(home):
    """The menu and the footer of the site, in English only."""
    about = home.add_child(instance=NewsIndexPage(title="About us", slug="about"))
    navbar = NavbarFactory(name="Main")
    NavbarItemFactory(navbar=navbar, label="Never seen", link_page=about, link_url="")
    services = NavbarItemFactory(navbar=navbar, label="Our workshop", link_url="")
    NavbarItemFactory(navbar=navbar, parent=services, label="Tyres", link_url="/tyres/")
    NavbarItemFactory(navbar=navbar, label="Shop", link_url="https://shop.example/")
    footer = FooterFactory(description="<p>Since 1987</p>", copyright_text="All ours", phone="035")
    FooterMenuItemFactory(footer=footer, label="Rules", link_url="/rules/")
    FooterSocialLinkFactory(footer=footer)
    settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    settings.navbar, settings.footer = navbar, footer
    settings.save()
    return navbar, footer


@pytest.fixture
def admin(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return client


@pytest.fixture
def translate_in_panel(admin, italian):
    """A function that does what staff do: "Translate", the words, "Save"."""

    def run(instance, words):
        options = instance._meta
        response = admin.post(
            reverse(
                "wagtail_localize:submit_snippet_translation",
                args=[options.app_label, options.model_name, instance.pk],
            ),
            {"locales": [italian.pk]},
        )
        assert response.status_code == 302
        translation = Translation.objects.get(
            source__object_id=instance.translation_key, target_locale=italian
        )
        copy = instance.get_translation(italian)
        edit = reverse(options.model.snippet_viewset.get_url_name("edit"), args=[copy.pk])
        assert admin.get(edit).status_code == 200
        segments = translation.source.stringsegment_set.select_related("string")
        asked = {segment.string.data: segment for segment in segments}
        for text, translated in words.items():
            response = admin.put(
                reverse(
                    "wagtail_localize:edit_string_translation",
                    args=[translation.pk, asked[text].pk],
                ),
                f"value={translated}",
                content_type="application/x-www-form-urlencoded",
            )
            assert response.status_code in (200, 201), response.content
        assert admin.post(edit, {"action": "publish"}).status_code == 302
        copy.refresh_from_db()
        return copy, set(asked)

    return run


def read(client, address):
    response = client.get(address, HTTP_HOST="localhost")
    assert response.status_code == 200
    soup = BeautifulSoup(response.content, "html.parser")
    for form in soup.select("#nav-search, .site-footer__bottom form"):
        form.decompose()
    return soup


def queries(client, address):
    read(client, address)  # the first time fills the caches
    with CaptureQueriesContext(connection) as captured:
        read(client, address)
    return len(captured)


def links_of_the_menu(soup):
    """The dropdowns with what is in them, and the links."""
    found = []
    for item in soup.select("#nav-links > a, #nav-links > .site-nav__dropdown"):
        button = item.select_one("button")
        name = button.find(string=True, recursive=False).strip() if button else item.get_text(strip=True)
        found.append((name, [link.get_text(strip=True) for link in item.select("ul a")]))
    return found


# ---------------------------------------------------------------------------
# Menu and footer
# ---------------------------------------------------------------------------


def test_without_a_translation_every_language_has_the_same_menu(client, menu):
    english, other = read(client, "/en/"), read(client, "/it/")

    expected = [("About us", []), ("Our workshop", ["Tyres"]), ("Shop", [])]
    assert links_of_the_menu(english) == links_of_the_menu(other) == expected
    assert "Since 1987" in other.footer.get_text() and "Rules" in other.footer.get_text()


def test_staff_translate_the_menu_in_the_panel(client, menu, translate_in_panel, italian):
    navbar, _footer = menu

    copy, asked = translate_in_panel(navbar, {"Our workshop": "Officina", "Tyres": "Gomme"})

    # The name is for the staff, and an item with a page shows the title of the page.
    assert asked == {"Our workshop", "Tyres", "Shop"}
    assert copy.name == "Main"
    # What nobody has translated keeps its first words.
    assert links_of_the_menu(read(client, "/it/")) == [
        ("About us", []),
        ("Officina", ["Gomme"]),
        ("Shop", []),
    ]
    assert links_of_the_menu(read(client, "/en/")) == [
        ("About us", []),
        ("Our workshop", ["Tyres"]),
        ("Shop", []),
    ]
    # Each item is below the parent of its own menu.
    for item in NavbarItem.objects.exclude(parent=None):
        assert item.parent.navbar == item.navbar
    assert {item.locale for item in copy.items.all()} == {italian}


def test_a_change_to_the_menu_reaches_its_translation(admin, menu, translate_in_panel, italian):
    navbar, _footer = menu
    translate_in_panel(navbar, {"Our workshop": "Officina", "Tyres": "Gomme"})
    services = navbar.items.get(label="Our workshop")
    NavbarItemFactory(navbar=navbar, parent=services, label="Oil", link_url="/oil/")
    navbar.items.get(label="Shop").delete()

    source = Translation.objects.get(target_locale=italian).source
    response = admin.post(
        reverse("wagtail_localize:update_translations", args=[source.pk]),
        {"publish_translations": "on"},
    )

    assert response.status_code == 302
    assert links_of_the_menu(read(admin, "/it/")) == [
        ("About us", []),
        ("Officina", ["Gomme", "Oil"]),
    ]
    assert NavbarItem.objects.filter(navbar__locale=italian).count() == 4


def test_an_item_goes_below_the_parent_of_its_own_menu(client, menu, italian):
    """The panel offers as parents the items of all the languages, often with the same label."""
    navbar, _footer = menu
    copy = navbar.copy_for_translation(italian)
    copy.save()
    NavbarItemFactory(
        navbar=navbar, parent=copy.items.get(label="Our workshop"), label="Oil", link_url="/oil/"
    )

    navbar.save()

    assert ("Our workshop", ["Tyres", "Oil"]) in links_of_the_menu(read(client, "/en/"))
    assert ("Our workshop", ["Tyres"]) in links_of_the_menu(read(client, "/it/"))


def test_staff_translate_the_footer_in_the_panel(client, menu, translate_in_panel):
    _navbar, footer = menu

    copy, asked = translate_in_panel(
        footer, {"Since 1987": "Dal 1987", "All ours": "Tutto nostro", "Rules": "Regole"}
    )

    assert asked == {"Since 1987", "All ours", "Rules"}
    assert copy.social_links.count() == 1
    italian, english = read(client, "/it/").footer, read(client, "/en/").footer
    for text in ("Dal 1987", "Tutto nostro", "Regole", "035"):
        assert text in italian.get_text()
    for text in ("Since 1987", "All ours", "Rules"):
        assert text in english.get_text() and text not in italian.get_text()
    assert italian.select('.site-footer__social a[href="https://facebook.com/example"]')


def test_a_translated_menu_adds_no_query_for_each_item(client, menu, italian):
    navbar, footer = menu
    before = queries(client, "/it/")
    for original in (navbar, footer):
        original.copy_for_translation(italian).save()
    assert queries(client, "/it/") <= before

    def cost_of_five_items(address, owner):
        first = queries(client, address)
        for number in range(5):
            NavbarItemFactory(navbar=owner, label=f"More {number}", link_url="https://x.example/")
        return queries(client, address) - first

    original = cost_of_five_items("/en/", navbar)
    assert cost_of_five_items("/it/", navbar.get_translation(italian)) == original


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def soon():
    return timezone.now() + timedelta(days=3)


LISTS = {
    "news": (NewsIndexPage, NewsPage, NewsCategory),
    "events": (EventsPage, EventDetailPage, EventCategory),
    "partners": (PartnerIndexPage, PartnerPage, PartnerCategory),
}


@pytest.fixture(params=LISTS)
def rides(request, home, italian):
    """A list in two languages, with a page in the category "Rides" and one in "Meetings"."""
    list_model, page_model, category_model = LISTS[request.param]
    fields = {"start_date": soon()} if page_model is EventDetailPage else {}
    index = home.add_child(instance=list_model(title="List", slug="list"))
    translate(index, "it")
    category = category_model.objects.create(name="Rides", slug="rides")
    meetings = category_model.objects.create(name="Meetings", slug="meetings")
    for title, group in (("To the lake", category), ("In the bar", meetings)):
        page = index.add_child(instance=page_model(title=title, category=group, **fields))
        translate(page, "it")
    return index, category


def translated(category, locale, name):
    copy = category.copy_for_translation(locale)
    copy.name = name
    copy.save()
    return copy


def filters(soup):
    """The names of the filters by category, without the other ones."""
    links = soup.select('main nav a[href*="category="], main [role="navigation"] a[href*="category="]')
    return [link.get_text(strip=True) for link in links]


def cards(soup):
    return {title for title in ("To the lake", "In the bar") if title in soup.main.get_text()}


def test_a_category_without_translation_stays_in_every_list(client, rides):
    index, _category = rides

    for page in index.get_translations(inclusive=True):
        soup = read(client, page.url)
        assert filters(soup) == ["Meetings", "Rides"]
        assert cards(read(client, f"{page.url}?category=rides")) == {"To the lake"}


def test_a_translated_category_is_one_category(client, rides, italian):
    index, category = rides
    translated(category, italian, "Giri")
    other = index.get_translation(italian)

    english, soup = read(client, index.url), read(client, other.url)

    assert filters(english) == ["Meetings", "Rides"]
    assert filters(soup) == ["Giri", "Meetings"]
    # The card too, although its page points to the category in English.
    assert "Giri" in soup.main.get_text() and "Rides" not in soup.main.get_text()
    assert "Giri" not in english.main.get_text()
    for address in (index.url, other.url):
        assert cards(read(client, f"{address}?category=rides")) == {"To the lake"}


def test_a_page_can_point_to_any_language_of_its_category(client, rides, italian):
    index, category = rides
    copy = translated(category, italian, "Giri")
    page = index.get_children().get(title="To the lake").specific
    page.category = copy
    page.save()

    assert cards(read(client, f"{index.url}?category=rides")) == {"To the lake"}
    shown = read(client, page.url).main.get_text()
    assert "Rides" in shown and "Giri" not in shown


@pytest.mark.parametrize(
    "model, form", [(NewsCategory, NewsSubmissionForm), (EventCategory, EventSubmissionForm)]
)
def test_members_choose_from_the_categories_in_their_language(italian, model, form):
    translated(model.objects.create(name="Rides", slug="rides"), italian, "Giri")
    model.objects.create(name="Meetings", slug="meetings")

    with override("it"):
        names = [str(found) for found in form().fields["category"].queryset]

    assert names == ["Giri", "Meetings"]


def test_staff_translate_a_category_in_the_panel(client, rides, translate_in_panel, italian):
    index, category = rides

    copy, asked = translate_in_panel(category, {"Rides": "Giri"})

    # Not the slug: the address of a filter is the same in every language.
    assert asked == {"Rides"}
    assert (copy.name, copy.slug, copy.locale) == ("Giri", "rides", italian)
    assert "Giri" in filters(read(client, index.get_translation(italian).url))


def test_a_translated_category_adds_no_query_for_each_card(client, rides, italian):
    index, category = rides
    translated(category, italian, "Giri")
    page_model = index.get_children().first().specific_class
    fields = {"start_date": soon()} if page_model is EventDetailPage else {}

    def cost_of_four_cards(place):
        first = queries(client, place.url)
        for number in range(4):
            place.add_child(
                instance=page_model(
                    title=f"More {number}", category=category, locale=place.locale, **fields
                )
            )
        return queries(client, place.url) - first

    original = cost_of_four_cards(index)
    assert cost_of_four_cards(index.get_translation(italian)) == original


def test_the_translation_of_an_article_keeps_its_category(home):
    """It does not ask for the one of the category, which would be a copy without its words."""
    category = NewsCategory.objects.create(name="Rides", slug="rides")
    index = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    article = index.add_child(instance=NewsPage(title="Lake", slug="lake", category=category))

    [segment] = [found for found in extract_segments(article) if found.path == "category"]

    assert type(segment).__name__ == "OverridableSegmentValue"


@pytest.mark.parametrize("model", [NewsCategory, EventCategory, PartnerCategory])
def test_the_panel_refuses_the_slug_of_another_category(admin, model, italian):
    """In any language: the address of a filter names one category."""
    category = model.objects.create(name="Rides", slug="rides")
    address = reverse(model.snippet_viewset.get_url_name("add"))
    data = {"name": "Others", "slug": "rides", "color": "#000000", "order": "0", "description": ""}

    for language in ("", "?locale=en", "?locale=it"):
        response = admin.post(f"{address}{language}", data)
        assert response.status_code == 200
        assert "slug" in response.context["form"].errors

    assert model.objects.get() == category
    translated(category, italian, "Giri").full_clean()


@pytest.mark.parametrize(
    "model", [Navbar, Footer, NewsCategory, EventCategory, PartnerCategory, Product]
)
def test_what_staff_add_is_in_the_language_of_the_home_page(admin, home, italian, model):
    """From the list, and from the chooser that has nothing to choose, as in the site settings."""
    Site.objects.filter(is_default_site=True).update(root_page=home.get_translation(italian))
    viewset = model.snippet_viewset
    add = reverse(viewset.get_url_name("add"))
    chooser = reverse(viewset.chooser_viewset.get_url_name("choose_results"))

    for address in (reverse(viewset.get_url_name("list")), chooser):
        soup = BeautifulSoup(admin.get(address).content, "html.parser")
        [link, *_others] = soup.select(f'a[href^="{add}"]')
        assert admin.get(link["href"]).context["locale"] == italian

    # The staff can still choose another one.
    assert admin.get(f"{add}?locale=en").context["locale"].language_code == "en"


def test_a_copy_made_in_the_panel_is_another_category_in_the_same_language(admin, italian):
    """The home page is in English here, the category is not."""
    category = NewsCategory.objects.create(name="Giri", slug="giri", locale=italian)
    copy = reverse(NewsCategory.snippet_viewset.get_url_name("copy"), args=[category.pk])
    soup = BeautifulSoup(admin.get(copy).content, "html.parser")
    add = reverse(NewsCategory.snippet_viewset.get_url_name("add"))
    [form] = soup.select(f'form[action^="{add}"]')
    data = {"name": "Raduni", "slug": "raduni", "color": "#000000", "description": ""}

    assert admin.post(form["action"], data).status_code == 302

    other = NewsCategory.objects.exclude(pk=category.pk).get()
    assert (other.name, other.locale) == ("Raduni", italian)
    assert other.translation_key != category.translation_key


def test_the_feed_has_the_category_in_the_language_of_the_article(client, home, italian):
    category = NewsCategory.objects.create(name="Rides", slug="rides")
    translated(category, italian, "Giri")
    index = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    article = index.add_child(
        instance=NewsPage(title="Lake", slug="lake", category=category)
    )
    translate(article, "it")

    feed = client.get(reverse("feed-news-rss")).content.decode()

    assert feed.count("<category>Rides</category>") == 1
    assert feed.count("<category>Giri</category>") == 1


@pytest.mark.parametrize("kind, feed", [("news", "feed-news-rss"), ("events", "feed-events-rss")])
def test_a_feed_reads_the_names_of_the_categories_once(client, home, italian, kind, feed):
    list_model, page_model, category_model = LISTS[kind]
    index = home.add_child(instance=list_model(title="List", slug="list"))
    copy = translated(category_model.objects.create(name="Rides", slug="rides"), italian, "Giri")

    def names_and_queries(*titles):
        fields = {"start_date": soon()} if kind == "events" else {}
        for title in titles:
            index.add_child(instance=page_model(title=title, category=copy, **fields))
        with CaptureQueriesContext(connection) as captured:
            text = client.get(reverse(feed)).content.decode()
        table = category_model._meta.db_table
        return (
            text.count("<category>Rides</category>"),
            sum(table in query["sql"] for query in captured),
        )

    _one, queries_for_one = names_and_queries("Lake")
    assert names_and_queries("Hill", "Sea", "Bar") == (4, queries_for_one)


def found(page, words):
    return set(type(page).objects.search(words))


def test_the_search_finds_a_page_by_the_category_that_it_shows(rides, italian):
    index, category = rides
    page = index.get_children().get(title="To the lake").specific
    other = page.get_translation(italian)

    copy = translated(category, italian, "Giri")

    assert found(page, "Giri") == {other}
    assert found(page, "Rides") == {page, other}
    page.category = copy
    page.save()
    assert found(page, "Giri") == {other}
    assert found(page, "Rides") == {page, other}


def test_the_search_knows_the_new_name_of_a_category(rides, italian):
    index, category = rides
    page = index.get_children().get(title="To the lake").specific
    other = page.get_translation(italian)
    copy = translated(category, italian, "Giri")

    copy.name = "Gite"
    copy.save()
    assert found(page, "Gite") == {other} and not found(page, "Giri")

    copy.delete()
    assert not found(page, "Gite") and found(page, "Rides") == {page, other}


def test_on_a_demo_the_categories_keep_the_names_of_the_data(client, rides, settings):
    index, category = rides
    settings.DEMO_SITE = True
    names = {
        versions["en"]: versions["it"]
        for versions in photos._versions(photos._category_names).values()
        if versions["en"] != versions["it"]
    }
    english, other = sorted(names.items())[0]
    type(category).objects.filter(pk=category.pk).update(name=english)

    soup = read(client, index.get_translations().get().url)

    assert other in soup.main.get_text() and english not in soup.main.get_text()


# ---------------------------------------------------------------------------
# Deleting one version
# ---------------------------------------------------------------------------

TAKES_ITS_PLACE = "its version in another language takes its place"
NO_MENU = "The site uses it now"


def confirm_and_delete(admin, *rows):
    """What staff do: one row from its own page, more from the list. Returns what they read."""
    options = rows[0]._meta
    if len(rows) == 1:
        address = reverse(rows[0].snippet_viewset.get_url_name("delete"), args=[rows[0].pk])
    else:
        address = reverse(
            "wagtail_bulk_action", args=[options.app_label, options.model_name, "delete"]
        ) + "?" + "&".join(f"id={row.pk}" for row in rows)
    page = admin.get(address)
    assert page.status_code == 200
    assert admin.post(address).status_code == 302
    return page.content.decode()


@pytest.fixture
def used(rides, italian):
    """A category in three languages, with a page for the first one and one for the second."""
    index, category = rides
    copy = translated(category, italian, "Giri")
    german = translated(category, Locale.objects.get_or_create(language_code="de")[0], "Touren")
    first = index.get_children().get(title="To the lake").specific
    second = first.get_translation(italian)
    second.category = copy
    second.save_revision().publish()
    return (category, copy, german), (first, second)


def of(page):
    """The category of the page for the visitors, and the one that the panel opens."""
    page.refresh_from_db()
    return page.category, page.get_latest_revision_as_object().category


@pytest.mark.parametrize("deleted, stays", [([0], 1), ([1], 0), ([0, 1], 2), ([1, 2], 0)])
def test_the_pages_of_a_deleted_category_take_another_version(admin, used, deleted, stays):
    versions, pages = used

    text = confirm_and_delete(admin, *(versions[number] for number in deleted))

    assert TAKES_ITS_PLACE in text
    for number, page in enumerate(pages):
        expected = versions[stays] if number in deleted else versions[number]
        assert of(page) == (expected, expected)
        found = ReferenceIndex.get_references_to(expected).filter(object_id=str(page.pk))
        assert found.exists()


def test_with_all_its_versions_a_category_goes_away(admin, used):
    versions, pages = used

    text = confirm_and_delete(admin, *versions)

    assert TAKES_ITS_PLACE not in text
    assert [of(page) for page in pages] == [(None, None), (None, None)]


@pytest.mark.parametrize("number, field", [(0, "navbar"), (1, "footer")])
def test_the_site_takes_another_version_of_a_deleted_menu(admin, menu, italian, number, field):
    original = menu[number]
    copy = original.copy_for_translation(italian)
    copy.save()

    assert TAKES_ITS_PLACE in confirm_and_delete(admin, original)
    assert getattr(SiteSettings.objects.get(), field) == copy

    assert NO_MENU in confirm_and_delete(admin, copy)
    assert getattr(SiteSettings.objects.get(), field) is None


def test_a_menu_that_no_site_uses_goes_away_without_a_word(admin, menu, italian):
    spare = NavbarFactory()
    spare.copy_for_translation(italian).save()

    text = confirm_and_delete(admin, spare)

    assert TAKES_ITS_PLACE not in text and NO_MENU not in text


# ---------------------------------------------------------------------------
# The migration
# ---------------------------------------------------------------------------

MIGRATION = "apps.website.migrations.0075_menu_and_categories_in_every_language"


class Editor:
    connection = connection


def test_backwards_the_pages_keep_their_category(rides, italian):
    index, category = rides
    copy = translated(category, italian, "Giri")
    page = index.get_translation(italian).get_children().get(title="To the lake").specific
    type(page).objects.filter(pk=page.pk).update(category=copy)

    import_module(MIGRATION).keep_the_originals(apps, Editor)

    page.refresh_from_db()
    assert page.category == category
    slugs = list(type(category).objects.values_list("slug", flat=True))
    assert sorted(slugs) == ["meetings", "rides"]


def test_backwards_two_categories_with_one_slug_get_two(rides, italian):
    """The panel refuses them, but code can make them, and a slug is then unique again."""
    index, category = rides
    model = type(category)
    other = model.objects.create(name="Altro", slug="rides", locale=italian)
    model.objects.create(name="Taken", slug="rides-2")
    page = index.get_translation(italian).get_children().get(title="To the lake").specific
    type(page).objects.filter(pk=page.pk).update(category=other)

    import_module(MIGRATION).keep_the_originals(apps, Editor)

    page.refresh_from_db()
    assert page.category == other
    slugs = dict(model.objects.values_list("name", "slug"))
    assert slugs == {
        "Rides": "rides", "Meetings": "meetings", "Taken": "rides-2", "Altro": "rides-3",
    }  # fmt: skip


def test_backwards_a_draft_keeps_its_category(rides, italian):
    """The panel opens the last revision of a page, not its row."""
    index, category = rides
    copy = translated(category, italian, "Giri")
    page = index.get_translation(italian).get_children().get(title="To the lake").specific
    page.category = copy
    page.save_revision()

    import_module(MIGRATION).keep_the_originals(apps, Editor)

    page.refresh_from_db()
    assert page.get_latest_revision_as_object().category == category


def test_what_a_site_has_is_in_the_language_of_its_home_page(home, italian):
    """A club that has written its menu in Italian finds it among the Italian ones."""
    navbar = NavbarFactory()
    item = NavbarItemFactory(navbar=navbar)
    category = NewsCategory.objects.create(name="Giri", slug="giri")
    Site.objects.filter(is_default_site=True).update(root_page=home.get_translation(italian))

    import_module(MIGRATION).name_the_language(apps, Editor)

    for row in (navbar, item, category):
        key = row.translation_key
        row.refresh_from_db()
        assert row.locale == italian and row.translation_key != key
    assert Navbar.objects.count() == 1 and Footer.objects.count() == 0
