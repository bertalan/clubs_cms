"""Devices with push notifications: the ones that no longer count are deleted."""

import json
import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.models import Page, Site

from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory
from apps.members.models import ClubUser, MembersAreaPage
from apps.notifications.models import NotificationQueue, PushSubscription
from apps.notifications.services import send_push_notification
from apps.website.models import HomePage

pytestmark = pytest.mark.django_db

ENDPOINT = "https://push.example.com/1"


@pytest.fixture
def member():
    return ClubUserFactory()


def device(member, registered, used=None, endpoint=ENDPOINT, **fields):
    """A device registered, and used for the last time, some days ago."""
    now = timezone.now()
    row = PushSubscription.objects.create(
        user=member,
        endpoint=endpoint,
        last_used=None if used is None else now - timedelta(days=used),
        **fields,
    )
    PushSubscription.objects.update(created_at=now - timedelta(days=registered))
    return row


def clean_up():
    import_string(JOBS["cleanup-push-devices"].func)()


def last_visit(member, days):
    seen = None if days is None else timezone.now() - timedelta(days=days)
    ClubUser.objects.filter(pk=member.pk).update(last_login=seen)


@pytest.mark.parametrize(
    "registered, used, seen, is_active, stays",
    [
        (200, 200, 89, True, True),
        (200, None, 89, True, True),
        (200, 1, 91, True, False),
        (200, 1, None, True, False),
        (89, None, 91, True, True),
        (1, 1, 1, False, False),
    ],
    ids=["quiet-club", "no-notice-yet", "gone", "never-seen", "new", "no-longer-valid"],
)
def test_the_daily_job_deletes_idle_and_invalid_devices(
    member, registered, used, seen, is_active, stays
):
    """The days count from the last visit of the member, not from the last notice."""
    device(member, registered, used, is_active=is_active)
    last_visit(member, seen)

    clean_up()

    assert PushSubscription.objects.exists() is stays


def test_a_device_registered_again_is_not_idle(client, member):
    """The browser keeps its address, so the row is the old one."""
    device(member, registered=200, used=100, is_active=False)
    client.force_login(member)

    client.post(
        reverse("notifications:push_subscribe"),
        json.dumps({"endpoint": ENDPOINT, "keys": {"p256dh": "k", "auth": "a"}}),
        content_type="application/json",
    )
    last_visit(member, 100)  # a session can be older than the choice of the device
    clean_up()

    assert PushSubscription.objects.get().is_active


@pytest.fixture
def preferences():
    """The address of the page with the preferences."""
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="push-home"))
    Site.objects.filter(is_default_site=True).update(root_page=home)
    Site.clear_site_root_paths_cache()
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    return area.url + "notifications/preferences/"


def test_the_settings_page_knows_which_devices_the_site_still_has(client, member, preferences):
    """The browser does not know that its device was deleted: it would show it as on."""
    device(member, registered=1)
    device(member, registered=1, endpoint="https://push.example.com/2", is_active=False)
    device(ClubUserFactory(), registered=1, endpoint="https://push.example.com/3")
    client.force_login(member)

    html = client.get(preferences).content.decode()

    [known] = re.findall(r'<script id="push-devices"[^>]*>(.*?)</script>', html)
    assert json.loads(known) == [ENDPOINT]


def test_the_settings_page_takes_the_token_from_its_form(client, member, preferences):
    """In production no script can read the cookie: CSRF_COOKIE_HTTPONLY."""
    client.force_login(member)

    html = client.get(preferences).content.decode()

    assert '<input type="hidden" name="csrfmiddlewaretoken"' in html
    assert html.count("'X-CSRFToken': csrfToken") == 2
    assert "querySelector('[name=csrfmiddlewaretoken]')" in html
    assert "getCookie(" not in html


@pytest.fixture
def staff(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return client


def test_staff_see_a_device_without_its_address_and_its_keys(staff, member):
    """With them anybody could send notices to the device."""
    row = device(member, registered=1, p256dh_key="the-first-key", auth_key="the-second-key")

    for page in ("", f"inspect/{row.pk}/"):
        html = staff.get(f"/admin/pushsubscription/{page}").content.decode()
        assert str(member) in html or member.username in html
        for secret in (ENDPOINT, "the-first-key", "the-second-key"):
            assert secret not in html


def test_staff_can_only_look_at_a_device_and_delete_it(staff, member):
    row = device(member, registered=1)

    for page in ("new/", f"edit/{row.pk}/"):
        assert staff.get(f"/admin/pushsubscription/{page}").status_code == 302
    assert staff.post(f"/admin/pushsubscription/delete/{row.pk}/").status_code == 302
    assert not PushSubscription.objects.exists()


@pytest.mark.parametrize("name", ["push_subscribe", "push_unsubscribe"])
@pytest.mark.parametrize(
    "body",
    [
        {"data": {"endpoint": ENDPOINT}},  # a form, not JSON
        {"data": "[1]", "content_type": "application/json"},
        {"data": "{", "content_type": "application/json"},
    ],
)
def test_what_is_not_a_json_object_is_refused(member, name, body):
    client = Client(enforce_csrf_checks=True)
    client.force_login(member)
    client.cookies["csrftoken"] = token = "a" * 32

    answer = client.post(
        reverse(f"notifications:{name}"), headers={"x-csrftoken": token}, **body
    )

    assert answer.status_code == 400


@pytest.mark.parametrize("name", ["enable", "disable"])
def test_a_push_button_waits_in_a_hidden_box(client, member, preferences, name):
    """The class of the button gives it a display, which beats its own hidden."""
    client.force_login(member)
    page = BeautifulSoup(client.get(preferences).content, "html.parser")

    box = page.select_one(f"#push-{name}-btn").parent
    assert box["id"] == f"push-{name}"
    assert box.has_attr("hidden")
    assert not box.has_attr("class")


# ── A demo site: nothing leaves it ─────────────────────────────────────────


@pytest.fixture
def keys(settings):
    settings.WEBPUSH_SETTINGS = {
        "VAPID_PUBLIC_KEY": "public", "VAPID_PRIVATE_KEY": "x", "VAPID_ADMIN_EMAIL": "a@b.c"
    }


@pytest.mark.parametrize("is_demo", [True, False])
def test_a_demo_sends_no_push(settings, keys, member, is_demo):
    settings.DEMO_SITE = is_demo
    device(member, registered=1)
    entry = NotificationQueue.objects.create(
        recipient=member, notification_type="news_published", channel="push", title="New"
    )

    with patch("pywebpush.webpush") as webpush:
        send_push_notification(entry)

    assert webpush.called is not is_demo
    assert entry.status == ("skipped" if is_demo else "sent")


@pytest.mark.parametrize("is_demo", [True, False])
def test_a_demo_does_not_offer_push(settings, keys, client, member, preferences, is_demo):
    settings.DEMO_SITE = is_demo
    client.force_login(member)

    html = client.get(preferences).text
    answer = client.post(
        reverse("notifications:push_subscribe"),
        {"endpoint": ENDPOINT, "keys": {"p256dh": "k", "auth": "a"}},
        content_type="application/json",
    )

    assert ('id="push-subscription-block"' in html) is not is_demo
    assert ('name="push_notifications"' in html) is not is_demo
    assert answer.status_code == (403 if is_demo else 200)
    assert PushSubscription.objects.exists() is not is_demo


def test_the_preferences_of_a_demo_can_be_saved(settings, client, member, preferences):
    settings.DEMO_SITE = True
    client.force_login(member)

    assert client.post(preferences, {"digest_frequency": "daily"}).status_code == 302

    member.refresh_from_db()
    assert member.digest_frequency == "daily"
