"""The links of the notifications and of the emails open a page, also the ones written by hand."""

import ast
import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.utils import timezone
from django.utils.translation import override
from wagtail.models import Locale, Page
from wagtail.users.models import UserProfile

from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage
from apps.notifications.models import NotificationQueue, NotificationsPage
from apps.notifications.services import build_digest_html, create_notification
from apps.notifications.tasks import check_expiring_memberships

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Every address written by hand
# ---------------------------------------------------------------------------


def names_this_site(node):
    """``base_url`` or ``settings.WAGTAILADMIN_BASE_URL``, not ``club.base_url`` of a partner."""
    return any(
        (isinstance(part, ast.Name) and part.id == "base_url")
        or (isinstance(part, ast.Attribute) and part.attr == "WAGTAILADMIN_BASE_URL")
        for part in ast.walk(node)
    )


def in_python(source):
    """``url="/events/"``, ``base_url + "/events/"`` and ``f"{base_url}/events/"``."""
    for node in ast.walk(ast.parse(source)):
        parts = []
        if isinstance(node, ast.keyword) and node.arg == "url":
            parts = [node.value]
        elif isinstance(node, ast.BinOp) and names_this_site(node.left):
            parts = [node.right]
        elif isinstance(node, ast.JoinedStr):
            pairs = zip(node.values, node.values[1:], strict=False)
            parts = [after for before, after in pairs if names_this_site(before)]
        for part in parts:
            if isinstance(part, ast.Constant) and re.match(r"/[a-z]", str(part.value)):
                yield part.value.split("?")[0]


def in_a_template(source):
    """``{{ base_url }}/events/``."""
    return re.findall(r"\}\}(/[a-z][\w/-]*/)", source)


def test_the_search_knows_the_ways_to_write_an_address():
    source = (
        'tell(url="/a/")\nlink = base_url + "/b/"\nlink = f"{base_url}/c/?day={day}"\n'
        'link = settings.WAGTAILADMIN_BASE_URL.rstrip("/") + "/d/"\n'
        'tell(url=page.url)\nlink = f"{club.base_url}/api/"\n'
    )

    assert sorted(in_python(source)) == ["/a/", "/b/", "/c/", "/d/"]
    assert in_a_template("{{ base_url }}/a/ {{ link }}") == ["/a/"]


def test_every_address_written_by_hand_opens_something(client, active_member, all_functions_on):
    base = Path(settings.BASE_DIR)
    code = [
        path
        for path in base.glob("apps/**/*.py")
        if not {"tests", "migrations", "demo"} & set(path.relative_to(base).parts)
    ]
    emails = [path for path in base.glob("templates/**/*") if path.parent.name == "emails"]
    assert code and emails
    client.force_login(active_member)

    nowhere = {
        (str(path.relative_to(base)), address)
        for paths, search in ((code, in_python), (emails, in_a_template))
        for path in paths
        for address in search(path.read_text(encoding="utf-8"))
        if client.get(address, follow=True).status_code == 404
    }

    assert nowhere == set()


# ---------------------------------------------------------------------------
# The reminder before the expiry
# ---------------------------------------------------------------------------


@pytest.fixture
def home():
    return Page.objects.get(depth=2)


def in_italian(page):
    italian = Locale.objects.get_or_create(language_code="it")[0]
    parent = page.get_parent()
    there = parent.get_translation_or_none(italian) or parent.copy_for_translation(italian)
    there.save_revision().publish()
    there.refresh_from_db()
    return there.add_child(
        instance=type(page)(
            title="Soci", slug="soci", locale=italian, translation_key=page.translation_key
        )
    )


def reminded(language):
    member = ClubUserFactory(membership_expiry=timezone.localdate() + timedelta(days=30))
    UserProfile.objects.create(user=member, preferred_language=language)
    check_expiring_memberships()
    return member, NotificationQueue.objects.get(recipient=member, channel="email").url


@pytest.mark.parametrize("language", ["en", "it"])
def test_the_reminder_opens_the_card_in_the_language_of_the_person(client, home, language):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    page = {"en": area, "it": in_italian(area)}[language]

    member, url = reminded(language)

    assert url == f"{page.full_url}card/"
    client.force_login(member)
    answer = client.get(url)
    assert answer.status_code == 200
    assert answer.context["user"] == member


def test_without_a_members_area_the_reminder_has_no_link():
    assert reminded("en")[1] == ""


# ---------------------------------------------------------------------------
# The digest
# ---------------------------------------------------------------------------


def digest_for(member, language):
    notices = create_notification("news_published", "Ride", "Body", "", [member], ["email"])
    with override(language):
        return build_digest_html(member, notices)


@pytest.mark.parametrize("language", ["en", "it"])
def test_the_digest_opens_the_list_of_the_notifications(client, home, language):
    history = home.add_child(instance=NotificationsPage(title="Notices", slug="notices"))
    page = {"en": history, "it": in_italian(history)}[language]
    member = ClubUserFactory()

    html = digest_for(member, language)

    assert f'href="{settings.WAGTAILADMIN_BASE_URL}{page.url}"' in html
    client.force_login(member)
    assert client.get(page.url).status_code == 200


def test_without_that_page_the_digest_has_no_button():
    html = digest_for(ClubUserFactory(), "en")

    assert "Ride" in html
    assert "View all notifications" not in html
