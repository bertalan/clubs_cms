"""
A translation must not stay public when its original page is restricted.

Wagtail stores the privacy of a page on that page only, so a restriction added
after the translation left the same text public in the other languages.
"""

from io import StringIO

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import AnonymousUser, Group
from django.core.management import call_command
from django.test import RequestFactory
from django.utils import timezone
from wagtail.models import Locale, Page, PageViewRestriction, Site
from wagtail_localize.models import Translation, TranslationSource

from apps.core.models import SearchPage
from apps.factories import ClubUserFactory
from apps.website.models import AboutPage, HomePage, NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db

LOGIN = PageViewRestriction.LOGIN
GROUPS = PageViewRestriction.GROUPS
PASSWORD = PageViewRestriction.PASSWORD


@pytest.fixture
def tree(db):
    """EN home > section > child, translated into IT; the IT section has a page of its own."""
    en = Locale.objects.get_or_create(language_code="en")[0]
    root = Page.get_first_root_node()
    home = root.add_child(instance=HomePage(title="Home", slug="tp-home", locale=en))
    Site.objects.all().delete()
    Site.objects.create(hostname="localhost", root_page=home, is_default_site=True)
    pages = {"home": home}
    pages["section"] = home.add_child(instance=AboutPage(title="Verbali", slug="tp-section"))
    pages["child"] = pages["section"].add_child(
        instance=AboutPage(title="Verbali child", slug="tp-child")
    )
    for name in ("home", "section", "child"):
        pages[f"{name}_it"] = translate(pages[name], "it")
    pages["only_it"] = pages["section_it"].add_child(
        instance=AboutPage(title="Verbali only", slug="tp-only", locale=pages["home_it"].locale)
    )
    return pages


def translate(page, language):
    """Translate as the admin does: wagtail-localize records where a page comes from."""
    locale = Locale.objects.get_or_create(language_code=language)[0]
    source, _created = TranslationSource.get_or_create_from_instance(page)
    Translation.objects.create(source=source, target_locale=locale)
    copy = page.copy_for_translation(locale)
    copy.save_revision().publish()
    return Page.objects.get(pk=copy.pk).specific


def restrict(page, kind=LOGIN, *groups, password=""):
    restriction = PageViewRestriction.objects.create(
        page=page, restriction_type=kind, password=password
    )
    restriction.groups.set(groups)
    return restriction


def rules(page):
    """The restrictions that a visitor of *page* must pass."""
    return sorted(
        (r.restriction_type, r.password, tuple(sorted(g.name for g in r.groups.all())))
        for r in page.get_view_restrictions()
    )


ONLY_LOGIN = [(LOGIN, "", ())]


@pytest.fixture
def board(db):
    return Group.objects.create(name="Board")


# ---------------------------------------------------------------------------
# What a visitor sees
# ---------------------------------------------------------------------------


def test_translation_of_a_restricted_page_asks_for_the_login(tree, client):
    restrict(tree["section"])
    for name in ("section_it", "child_it", "only_it"):
        response = client.get(tree[name].url, HTTP_HOST="localhost")
        assert response.status_code == 302 and "login" in response.url, name
    client.force_login(ClubUserFactory())
    assert client.get(tree["child_it"].url, HTTP_HOST="localhost").status_code == 200
    assert not rules(tree["home_it"])


def test_translation_of_a_restricted_page_is_in_no_public_list(tree, client):
    news = tree["home"].add_child(instance=NewsIndexPage(title="News", slug="tp-news"))
    article = news.add_child(instance=NewsPage(
        title="Verbale segreto", slug="tp-article", display_date=timezone.localdate()))
    news_it, article_it = translate(news, "it"), translate(article, "it")
    restrict(tree["section"])
    restrict(article)

    request = RequestFactory().get("/")
    request.user, request.session = AnonymousUser(), {}
    assert SearchPage._search_pages("Verbal", "all", request) == ([], [])
    sitemap = client.get("/sitemap.xml", HTTP_HOST="localhost").content.decode()
    assert tree["home_it"].url in sitemap
    for page in (tree["section_it"], tree["child_it"], tree["only_it"], article_it):
        assert page.url not in sitemap
    for url in (news_it.url, "/it/feed/rss/"):
        response = client.get(url, HTTP_HOST="localhost")
        assert response.status_code == 200
        assert "Verbale segreto" not in response.content.decode()


# ---------------------------------------------------------------------------
# The translations follow the original
# ---------------------------------------------------------------------------


def test_translations_follow_a_change_and_a_removal(tree, board):
    restriction = restrict(tree["section"])
    assert rules(tree["child_it"]) == ONLY_LOGIN

    restriction.restriction_type = GROUPS
    restriction.save()
    restriction.groups.set([board])
    assert rules(tree["child_it"]) == [(GROUPS, "", ("Board",))]

    restriction.restriction_type, restriction.password = PASSWORD, "secret"
    restriction.save()
    restriction.groups.clear()
    assert rules(tree["child_it"]) == [(PASSWORD, "secret", ())]

    restriction.delete()
    assert rules(tree["child_it"]) == []


def test_privacy_dialog_of_the_admin_reaches_the_translations(tree, board, client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    url = f"/admin/pages/{tree['section'].pk}/privacy/"
    client.post(url, {"restriction_type": GROUPS, "groups": [board.pk], "password": ""})
    assert rules(tree["section_it"]) == [(GROUPS, "", ("Board",))]
    client.post(url, {"restriction_type": "none"})
    assert rules(tree["section_it"]) == []


@pytest.mark.parametrize("staff_first", [True, False])
def test_privacy_dialog_with_two_restrictions_shows_the_one_of_staff(
    tree, board, client, staff_first
):
    """Wagtail takes one of the two by chance and says that the page inherits from itself."""
    if staff_first:
        restrict(tree["section_it"], PASSWORD, password="ciao")
        restrict(tree["section"], GROUPS, board)
    else:
        restrict(tree["section"], GROUPS, board)
        restrict(tree["section_it"], PASSWORD, password="ciao")
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    url = f"/admin/pages/{tree['section_it'].pk}/privacy/"

    html = client.get(url).json()["html"]

    [chosen] = BeautifulSoup(html, "html.parser").select("input[type=radio][checked]")
    assert chosen["value"] == PASSWORD
    assert f"/admin/pages/{tree['section'].pk}/edit/" in html
    assert f"/admin/pages/{tree['section_it'].pk}/edit/" not in html

    client.post(url, {"restriction_type": "none"})
    assert rules(tree["section_it"]) == [(GROUPS, "", ("Board",))]


def test_a_new_translation_follows_the_original(tree):
    restriction = restrict(tree["section"])
    section_de = translate(tree["home"], "de") and translate(tree["section"], "de")
    assert rules(section_de) == ONLY_LOGIN
    restriction.delete()
    assert rules(section_de) == []


def test_new_translation_below_a_less_restricted_section(tree, board):
    """Wagtail copies no restriction when the parent of the copy already has one."""
    restrict(tree["section"])
    page = tree["section"].add_child(instance=AboutPage(title="Board", slug="tp-board"))
    restrict(page, GROUPS, board)
    assert (GROUPS, "", ("Board",)) in rules(translate(page, "it"))


def test_a_translation_moved_out_of_its_section_stays_restricted(tree):
    restrict(tree["section"])
    child, home = (Page.objects.get(pk=tree[name].pk) for name in ("child_it", "home_it"))
    child.move(home, pos="last-child")
    assert rules(Page.objects.get(pk=child.pk)) == ONLY_LOGIN


def test_a_page_moved_into_a_restricted_section(tree):
    page = tree["home"].add_child(instance=AboutPage(title="Loose", slug="tp-loose"))
    page_it = translate(page, "it")
    restrict(tree["section"])
    page.move(tree["section"], pos="last-child")
    assert rules(page_it) == ONLY_LOGIN


# ---------------------------------------------------------------------------
# Never more public than staff decided
# ---------------------------------------------------------------------------


def test_the_translation_keeps_its_own_restriction_too(tree, board):
    own = restrict(tree["section_it"], PASSWORD, password="ciao")
    restriction = restrict(tree["section"], GROUPS, board)
    assert rules(tree["child_it"]) == [(GROUPS, "", ("Board",)), (PASSWORD, "ciao", ())]
    restriction.delete()
    assert rules(tree["child_it"]) == [(PASSWORD, "ciao", ())]
    own.delete()
    assert rules(tree["child_it"]) == []


def test_a_stricter_translation_is_left_alone(tree, board):
    restrict(tree["section_it"], GROUPS, board)
    restriction = restrict(tree["section"])
    assert rules(tree["section_it"]) == [(GROUPS, "", ("Board",))]
    restriction.delete()
    assert rules(tree["section_it"]) == [(GROUPS, "", ("Board",))]


def test_removing_one_restriction_does_not_uncover_another(tree):
    section = restrict(tree["section"])
    restrict(tree["child"])
    section.delete()
    assert rules(tree["child_it"]) == ONLY_LOGIN
    assert rules(tree["section_it"]) == []


def test_deleting_the_original_page_does_not_open_the_translation(tree):
    restrict(tree["section"])
    tree["section"].delete()
    assert rules(tree["section_it"]) == ONLY_LOGIN


def test_staff_can_decide_for_one_translation(tree, board):
    restriction = restrict(tree["section"])
    copy = tree["section_it"].view_restrictions.get()
    copy.restriction_type = GROUPS
    copy.save()
    copy.groups.set([board])
    restriction.delete()  # the original no longer decides for this page
    assert rules(tree["section_it"]) == [(GROUPS, "", ("Board",))]


def test_restricting_a_translation_leaves_the_original_alone(tree):
    restrict(tree["home_it"])
    assert rules(tree["home"]) == []


def test_the_original_can_be_in_any_language(tree):
    page_en = translate(tree["only_it"], "en")
    restrict(tree["only_it"])
    assert rules(page_en) == ONLY_LOGIN


def test_copies_made_by_code_follow_the_default_language(tree):
    """load_demo makes translations without wagtail-localize."""
    page = tree["home"].add_child(instance=AboutPage(title="Coded", slug="tp-coded"))
    page_it = page.copy_for_translation(Locale.objects.get(language_code="it"))
    restrict(page_it)
    assert rules(page) == []
    PageViewRestriction.objects.all().delete()
    restrict(page)
    assert rules(page_it) == ONLY_LOGIN


# ---------------------------------------------------------------------------
# Command for the pages that are public today
# ---------------------------------------------------------------------------


def run(*args):
    out = StringIO()
    call_command("restrict_translations", *args, stdout=out)
    return out.getvalue()


def test_command_lists_then_fixes_and_runs_twice(tree, board):
    # bulk_create sends no signal: like the restrictions saved by older versions.
    PageViewRestriction.objects.bulk_create(
        [PageViewRestriction(page=tree["section"], restriction_type=LOGIN)]
    )
    assert rules(tree["section_it"]) == []

    listed = run()
    assert tree["section_it"].url in listed
    assert tree["child_it"].url not in listed  # covered by its section
    assert rules(tree["section_it"]) == []

    run("--apply")
    assert rules(tree["child_it"]) == ONLY_LOGIN
    assert tree["section_it"].url not in run("--apply")
    assert rules(tree["child_it"]) == ONLY_LOGIN

    PageViewRestriction.objects.get(page=tree["section"]).delete()
    assert rules(tree["section_it"]) == []


def test_command_reports_an_original_more_public_than_its_translation(tree):
    restrict(tree["section_it"])
    output = run("--apply")
    assert f"original more public, not changed: {tree['section'].url}" in output
    assert tree["child"].url not in output  # below its section
    assert "Pages to check by hand: 1" in output
    assert rules(tree["section"]) == []


@pytest.mark.parametrize("restricted", ["page", "section"])
def test_command_reports_a_copy_without_a_record_of_its_original(tree, restricted):
    """Nobody can tell which one was translated: maybe the restricted one was."""
    page = tree["home"].add_child(instance=AboutPage(title="Coded", slug="tp-coded"))
    page_it = page.copy_for_translation(Locale.objects.get(language_code="it"))
    page_it, section_it = Page.objects.filter(
        pk__in=(page_it.pk, tree["section_it"].pk)
    ).order_by("-pk")
    page_it.move(section_it, pos="last-child")
    page_it = Page.objects.get(pk=page_it.pk)
    restrict(page_it if restricted == "page" else tree["section_it"])

    for output in (run(), run("--apply")):
        assert f"to check by hand, original not known: {page.url}" in output
    assert rules(page) == []


def test_command_says_nothing_about_pages_equally_restricted(tree):
    restrict(tree["section_it"])
    restrict(tree["section"])
    assert "by hand" not in run()
