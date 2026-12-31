"""Loading the demo writes to nobody, keeps the superusers and survives a lost photo."""

import io
import re
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django_q.models import OrmQ
from django_q.tasks import async_task
from PIL import Image as PILImage
from wagtail.images.models import Image

from apps.core.demo import data_en, data_it, loader
from apps.core.demo.loader import DemoLoader
from apps.core.secret_field import MARK
from apps.factories import (
    ClubUserFactory,
    ImageFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.federation.models import FederatedClub
from apps.members.models import ClubUser
from apps.mutual_aid.areas import public_areas
from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification
from apps.notifications.tasks import process_notification_queue, send_daily_digest
from apps.website.models import Footer, HomePage, NewsPage, SiteSettings
from apps.website.models.newsletter import SentNewsletter
from apps.website.services_newsletter import send_newsletter, send_scheduled_newsletters

pytestmark = pytest.mark.django_db


def photo():
    content = io.BytesIO()
    PILImage.new("RGB", (40, 30), "red").save(content, "JPEG")
    return content.getvalue()


@pytest.fixture()
def answers(monkeypatch):
    """What loremflickr.com answers, by a word of the address. Default: a photo."""
    special = {}

    def get(url, **kwargs):
        content = next((special[word] for word in special if word in url), photo())
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(content=content, raise_for_status=lambda: None)

    monkeypatch.setattr(loader.http_requests, "get", get)
    return special


@pytest.fixture()
def load_demo(answers):
    call_command("build_demo_db", verbosity=0)

    def load():
        call_command("load_demo", "--lang=en", "--primary", "--flush", "--apply")
        call_command("load_demo", "--lang=it", "--apply")

    return load


def run_the_worker():
    """Everything that sends, also the jobs in the queue."""
    for job in OrmQ.objects.all():
        assert job.task["func"] == "apps.website.services_newsletter.send_newsletter"
        send_newsletter(*job.task["args"], **job.task["kwargs"])
    process_notification_queue()
    send_daily_digest()
    send_scheduled_newsletters()


@pytest.mark.parametrize("data", [data_en.DATA, data_it.DATA], ids=["en", "it"])
def test_the_addresses_of_the_demo_belong_to_nobody(data):
    """A visitor can write to them, and the contact form does it for the visitor."""
    domains = set(re.findall(r"[\w.+-]+@([\w.-]+\w)", repr(data)))

    assert domains == {"example.com"}


def test_the_contact_form_of_the_demo_writes_to_nobody(load_demo):
    load_demo()

    recipients = {*SiteSettings.objects.values_list("email", flat=True)}
    recipients |= {*Footer.objects.values_list("email", flat=True)}
    assert recipients == {"info@example.com"}


def test_the_demo_shows_roadside_help_here_and_at_the_partners(load_demo):
    load_demo()

    areas = [row for club in FederatedClub.objects.all() for row in club.aid_areas]
    assert {row["members"] for row in areas} == {None, 3, 4}
    assert {"area": "Bergamo", "members": 4} in public_areas()


def test_nobody_hears_about_the_demo(load_demo):
    ClubUserFactory(email="member@example.com", news_updates=True)
    ClubUserFactory(email="digest@example.com", news_updates=True, digest_frequency="daily")
    NewsletterSubscriptionFactory(email="subscriber@example.com")

    load_demo()
    assert not OrmQ.objects.exists()
    run_the_worker()

    assert mail.outbox == []
    assert NewsPage.objects.exists()


def test_demo_news_saved_again_are_not_announced(load_demo):
    NewsletterSubscriptionFactory()
    load_demo()

    page = NewsPage.objects.filter(locale__language_code="en").first()
    page.save_revision().publish()
    run_the_worker()

    assert mail.outbox == []


def test_the_newsletters_of_the_club_stay_in_the_queue(load_demo):
    newsletter = NewsletterFactory()
    subscriber = NewsletterSubscriptionFactory()
    async_task("apps.website.services_newsletter.send_newsletter", newsletter.pk)

    load_demo()

    assert [job.task["args"] for job in OrmQ.objects.all()] == [(newsletter.pk,)]
    assert SentNewsletter.objects.get(pk=newsletter.pk).status == "draft"
    run_the_worker()
    assert [email.to for email in mail.outbox] == [[subscriber.email]]


def test_notifications_work_again_after_the_load(load_demo):
    load_demo()
    NotificationQueue.objects.all().delete()

    create_notification("news_published", "Ride", "Body", recipients=[ClubUserFactory()])

    assert NotificationQueue.objects.exists()


def test_a_superuser_with_a_demo_name_stays(load_demo):
    admin = ClubUserFactory(username="demo_admin", is_superuser=True, is_staff=True)
    ClubUserFactory(username="demo_somebody")

    load_demo()

    assert ClubUser.objects.filter(pk=admin.pk, is_superuser=True).exists()
    assert not ClubUser.objects.filter(username="demo_somebody").exists()


def test_the_demo_writes_no_key_in_clear(load_demo):
    call_command("load_demo", "--lang=en", "--primary", "--flush", "--apply")
    SiteSettings.objects.update(captcha_secret_key="the-key-of-the-captcha")

    call_command("load_demo", "--lang=it", "--apply")  # it saves the settings again

    with connection.cursor() as cursor:
        cursor.execute("SELECT inbound_secret FROM federation_federatedclub")
        secrets = [secret for (secret,) in cursor.fetchall()]
        cursor.execute("SELECT captcha_secret_key FROM website_sitesettings")
        secrets += [secret for (secret,) in cursor.fetchall()]
    assert len(secrets) > 1
    assert all(secret.startswith(MARK) for secret in secrets)
    assert SiteSettings.objects.get().captcha_secret_key == "the-key-of-the-captcha"


def test_only_the_photos_that_are_not_there_are_downloaded(answers):
    call_command("build_demo_db", lang="en", verbosity=0)
    ImageFactory(title="Demo: event_garda")
    answers["motorcycle,racetrack"] = ConnectionError("401: bot check")

    photos = DemoLoader(
        settings.BASE_DIR / "fixtures/demo/demo_en.sqlite3", io.StringIO(), None
    ).fetch_photos(seconds=60)

    assert "event_garda" not in photos
    assert photos["event_franciacorta"] is None
    assert photos["event_pisa"] == photo()


@pytest.mark.parametrize(
    "answer",
    [ConnectionError("no network"), b"<html>Too many requests</html>"],
    ids=["no answer", "not an image"],
)
def test_a_lost_photo_does_not_stop_the_load(load_demo, answers, answer):
    answers["motorcycle,racetrack"] = answer

    load_demo()

    titles = set(Image.objects.values_list("title", flat=True))
    assert "Demo: event_franciacorta" not in titles
    assert "Demo: event_garda" in titles
    assert HomePage.objects.count() == 2
