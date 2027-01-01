"""
The Wagtail features editors work with every day, through the real admin views:
preview, translations, moderation and search. They run at every Wagtail upgrade.
"""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from wagtail.fields import StreamField
from wagtail.models import (
    GroupApprovalTask,
    GroupPagePermission,
    Locale,
    Page,
    Site,
    Workflow,
    WorkflowPage,
    WorkflowState,
    WorkflowTask,
    get_page_models,
)
from wagtail.test.utils.form_data import querydict_from_html
from wagtail_localize.models import StringTranslation, Translation, TranslationSource

from apps.core.models import ContributionPage, ContributionsPage, SearchPage
from apps.factories import ClubUserFactory
from apps.places.models import PlacePage, RoutePage, RouteStop
from apps.website.models import AboutPage, HomePage, NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db

PROJECT_PAGES = [m for m in get_page_models() if m.__module__.startswith("apps.")]
# The fields these pages cannot be saved without.
REQUIRED = {
    "ContributionPage": {"contribution_type": "story"},
    "EventDetailPage": {"start_date": timezone.now()},
    "SaleConditionsPage": {"body": "<p>Who cancels in time gets the money back.</p>"},
}


@pytest.fixture
def home():
    en = Locale.objects.get_or_create(language_code="en")[0]
    root = Page.get_first_root_node()
    home = root.add_child(instance=HomePage(title="Home", slug="wf-home", locale=en))
    Site.objects.all().delete()
    Site.objects.create(hostname="localhost", root_page=home, is_default_site=True)
    return home


@pytest.fixture
def news(home):
    index = home.add_child(instance=NewsIndexPage(title="News", slug="wf-news"))
    return index.add_child(
        instance=NewsPage(title="Spring ride", slug="wf-ride", intro="Meet at the bridge")
    )


@pytest.fixture
def admin(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return client


def edit_url(page):
    return reverse("wagtailadmin_pages:edit", args=[page.pk])


def edit_form(client, page):
    """What the browser sends for a page without blocks: JavaScript adds the counts."""
    response = client.get(edit_url(page))
    assert response.status_code == 200
    data = querydict_from_html(response.content.decode(), form_id="page-edit-form")
    for field in page._meta.get_fields():
        if isinstance(field, StreamField):
            data[f"{field.name}-count"] = "0"
    return data


def fresh(page):
    return Page.objects.get(pk=page.pk).specific


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", PROJECT_PAGES, ids=lambda model: model.__name__)
def test_every_page_type_can_be_edited_and_previewed(home, admin, model):
    page = model(title="Before", slug="wf-page", **REQUIRED.get(model.__name__, {}))
    home.add_child(instance=page)
    if model is RoutePage:
        for name in ("Start", "Finish"):
            place = home.add_child(instance=PlacePage(title=name, slug=f"wf-{name}".lower()))
            page.route_stops.add(RouteStop(place=place))
        page.save()
    data = edit_form(admin, page)
    data["title"] = "Only in the preview"

    preview = reverse("wagtailadmin_pages:preview_on_edit", args=[page.pk])
    answer = admin.post(preview, data).json()
    assert answer["is_valid"], answer

    for mode, _label in page.preview_modes:
        shown = admin.get(preview, {"mode": mode}, HTTP_HOST="localhost")
        if shown.status_code == 302:  # A page that only leads to the ones below it.
            assert shown.url.startswith(page.get_url())
            continue
        assert shown.status_code == 200
        assert "Only in the preview" in shown.content.decode()
    assert fresh(page).title == "Before"
    assert not page.revisions.exists()


# ---------------------------------------------------------------------------
# Translations
# ---------------------------------------------------------------------------


def test_translation_from_the_admin_and_its_update(
    news, admin, django_capture_on_commit_callbacks
):
    it = Locale.objects.get_or_create(language_code="it")[0]

    # "Translate this page", with the pages above it.
    response = admin.post(
        reverse("wagtail_localize:submit_page_translation", args=[news.pk]),
        {"locales": [it.pk]},
    )
    assert response.status_code == 302
    translated = news.get_translation(it)
    assert not translated.live
    translation = Translation.objects.get(
        source__object_id=news.translation_key, target_locale=it
    )

    # The editor of the translations opens and stores a text.
    assert admin.get(edit_url(translated)).status_code == 200
    segments = {
        s.string.data: s for s in translation.source.stringsegment_set.select_related("string")
    }
    assert {"Spring ride", "Meet at the bridge"} <= set(segments)
    for text, segment in segments.items():
        response = admin.put(
            reverse(
                "wagtail_localize:edit_string_translation", args=[translation.pk, segment.pk]
            ),
            f"value=IT {text}",
            content_type="application/x-www-form-urlencoded",
        )
        assert response.status_code in (200, 201), response.content
    assert StringTranslation.objects.filter(locale=it).count() == len(segments)

    with django_capture_on_commit_callbacks(execute=True):
        response = admin.post(edit_url(translated), {"action": "publish"})
    assert response.status_code == 302
    translated = fresh(translated)
    assert translated.live and translated.title == "IT Spring ride"
    page = admin.get(translated.get_url(), HTTP_HOST="localhost")
    assert page.status_code == 200
    assert "IT Meet at the bridge" in page.content.decode()

    # The original changes: the unchanged texts keep their translation.
    news.refresh_from_db()
    news.title = "Autumn ride"
    news.save_revision().publish()
    with django_capture_on_commit_callbacks(execute=True):
        response = admin.post(
            reverse("wagtail_localize:update_translations", args=[translation.source.pk]),
            {"publish_translations": "on"},
        )
    assert response.status_code == 302
    source = TranslationSource.objects.get(object_id=news.translation_key)
    assert source.stringsegment_set.filter(string__data="Autumn ride").exists()
    assert fresh(translated).intro == "IT Meet at the bridge"


# ---------------------------------------------------------------------------
# Moderation
# ---------------------------------------------------------------------------


@pytest.fixture
def moderation(home):
    """Editors may write below the home, moderators approve what they send."""

    def member(name, *permissions):
        group = Group.objects.create(name=f"wf-{name}")
        group.permissions.add(Permission.objects.get(codename="access_admin"))
        for codename in permissions:
            GroupPagePermission.objects.create(
                group=group, page=home, permission=Permission.objects.get(codename=codename)
            )
        user = ClubUserFactory(username=f"wf_{name}")
        user.groups.add(group)
        return user, group

    editor, _group = member("editor", "add_page", "change_page")
    moderator, moderators = member("moderator", "change_page", "publish_page")
    task = GroupApprovalTask.objects.create(name="wf-approval")
    task.groups.add(moderators)
    workflow = Workflow.objects.create(name="wf-workflow")
    WorkflowTask.objects.create(workflow=workflow, task=task, sort_order=0)
    WorkflowPage.objects.create(workflow=workflow, page=home)
    return editor, moderator


def send_to_moderation(client, editor, page, title):
    client.force_login(editor)
    data = edit_form(client, page)
    data["title"] = title
    data["action-submit"] = "1"
    assert client.post(edit_url(page), data).status_code == 302
    state = page.current_workflow_state
    assert state.status == WorkflowState.STATUS_IN_PROGRESS
    return state


@pytest.mark.parametrize(
    "action, status, title",
    [
        ("approve", WorkflowState.STATUS_APPROVED, "New title"),
        ("reject", WorkflowState.STATUS_NEEDS_CHANGES, "Old title"),
    ],
)
def test_moderation(home, moderation, client, action, status, title):
    editor, moderator = moderation
    page = home.add_child(instance=AboutPage(title="Old title", slug="wf-about", owner=editor))
    state = send_to_moderation(client, editor, page, "New title")
    act = reverse(
        "wagtailadmin_pages:workflow_action",
        args=[page.pk, action, state.current_task_state.pk],
    )

    # Sent, but still not public, and the editor cannot approve it.
    assert fresh(page).title == "Old title"
    client.post(act, {"comment": ""})
    client.post(edit_url(page), {**edit_form(client, page).dict(), "action-publish": "1"})
    assert fresh(page).title == "Old title"
    state.refresh_from_db()
    assert state.status == WorkflowState.STATUS_IN_PROGRESS

    client.force_login(moderator)
    assert client.post(act, {"comment": "Seen"}).status_code in (200, 302)
    state.refresh_from_db()
    assert state.status == status
    assert fresh(page).title == title
    assert title in client.get(page.get_url(), HTTP_HOST="localhost").content.decode()


@pytest.fixture
def story(home):
    """A draft that a member has sent from the site."""
    hub = home.add_child(instance=ContributionsPage(title="Contributions", slug="wf-hub"))
    member = ClubUserFactory()
    story = hub.add_child(
        instance=ContributionPage(
            title="My ride", slug="wf-story", contribution_type="story",
            author=member, owner=member, live=False,
        )
    )  # fmt: skip
    story.save_revision()
    return story


def save_story(admin, story, **changes):
    data = {**edit_form(admin, story).dict(), **changes}
    assert admin.post(edit_url(story), data).status_code == 302
    return fresh(story)


@pytest.mark.parametrize("before", ["pending", "rejected"])
def test_to_publish_a_contribution_approves_it(admin, story, before):
    save_story(admin, story, moderation_status=before)

    published = save_story(admin, story, **{"action-publish": "1"})

    assert published.live
    assert published.moderation_status == "approved"
    assert published.moderated_by.is_superuser
    shown = admin.get(edit_url(story)).context["form"]
    assert shown["moderation_status"].value() == "approved"
    assert shown["moderated_by"].value() == published.moderated_by_id


def test_a_contribution_with_a_date_waits_until_it_is_online(story):
    story.go_live_at = timezone.now() + timedelta(days=2)
    story.save_revision().publish()
    assert (fresh(story).live, fresh(story).moderation_status) == (False, "pending")

    story.go_live_at = timezone.now() - timedelta(minutes=1)
    story.save_revision().publish()
    assert (fresh(story).live, fresh(story).moderation_status) == (True, "approved")


def test_a_rejected_draft_and_a_page_taken_offline_keep_the_decision(admin, story):
    rejected = save_story(admin, story, moderation_status="rejected")
    assert (rejected.live, rejected.moderation_status) == (False, "rejected")

    save_story(admin, story, **{"action-publish": "1"})
    assert admin.post(
        reverse("wagtailadmin_pages:unpublish", args=[story.pk])
    ).status_code == 302  # fmt: skip

    assert (fresh(story).live, fresh(story).moderation_status) == (False, "approved")


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


@pytest.fixture
def search(home, client):
    """The titles that the search page of the site finds."""
    page = home.add_child(instance=SearchPage(title="Search", slug="wf-search"))

    def titles(query):
        response = client.get(page.get_url(), {"q": query}, HTTP_HOST="localhost")
        assert response.status_code == 200
        return {found.title for found in response.context["results"]}

    return titles


def test_site_search_follows_the_changes_of_a_page(news, search):
    assert connection.vendor == "postgresql"
    assert search("spring") == {"Spring ride"}
    assert search("bridge") == {"Spring ride"}, "the introduction is indexed too"
    assert search("autumn") == set()

    news.title = "Autumn ride"
    news.save_revision()
    assert search("autumn") == set(), "a draft is not public"
    news.get_latest_revision().publish()
    assert search("autumn") == {"Autumn ride"}
    assert search("spring") == set()

    news.unpublish()
    assert search("autumn") == set()


def test_admin_search_finds_pages_by_the_start_of_a_word(news, admin):
    found = admin.get(reverse("wagtailadmin_pages:search"), {"q": "spri"})
    assert "Spring ride" in found.content.decode()
    chooser = admin.get(reverse("wagtailadmin_choose_page_search"), {"q": "spri"})
    assert "Spring ride" in chooser.content.decode()
