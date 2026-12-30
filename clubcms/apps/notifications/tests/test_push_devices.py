"""Devices with push notifications: the ones that no longer count are deleted."""

import json
import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.models import Page, Site

from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage
from apps.notifications.models import PushSubscription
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


@pytest.mark.parametrize(
    "registered, used, is_active, stays",
    [
        (200, 89, True, True),
        (200, 91, True, False),
        (89, None, True, True),
        (91, None, True, False),
        (1, 1, False, False),
    ],
    ids=["used", "idle", "new", "never-used", "no-longer-valid"],
)
def test_the_daily_job_deletes_idle_and_invalid_devices(
    member, registered, used, is_active, stays
):
    device(member, registered, used, is_active=is_active)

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
    clean_up()

    assert PushSubscription.objects.get().is_active


def test_the_settings_page_knows_which_devices_the_site_still_has(client, member):
    """The browser does not know that its device was deleted: it would show it as on."""
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="push-home"))
    Site.objects.filter(is_default_site=True).update(root_page=home)
    Site.clear_site_root_paths_cache()
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    device(member, registered=1)
    device(member, registered=1, endpoint="https://push.example.com/2", is_active=False)
    device(ClubUserFactory(), registered=1, endpoint="https://push.example.com/3")
    client.force_login(member)

    html = client.get(area.url + "notifications/preferences/").content.decode()

    [known] = re.findall(r'<script id="push-devices"[^>]*>(.*?)</script>', html)
    assert json.loads(known) == [ENDPOINT]
