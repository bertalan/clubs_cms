"""The address of who left the newsletter goes away after twelve months."""

from datetime import datetime, time, timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.models import ModelLogEntry, Site

from apps.core.retention import add_months
from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory, NewsletterSubscriptionFactory
from apps.website.models import NewsletterSubscription, SiteSettings

pytestmark = pytest.mark.django_db

MIGRATION = "0076_newsletter_day_of_leaving"


@pytest.fixture(autouse=True)
def newsletter_on():
    club = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    club.newsletter_enabled = True
    club.save()
    return club


def clean():
    """What the worker does every night."""
    return import_string(JOBS["cleanup-newsletter-addresses"].func)()


def left(email, months, days=0, **fields):
    """An address that left so many months ago, at noon, and so many days before that."""
    day = add_months(timezone.localdate(), -months) - timedelta(days=days)
    when = timezone.make_aware(datetime.combine(day, time(12)))
    return NewsletterSubscriptionFactory(
        email=email, is_active=False, unsubscribed_at=when, **fields
    )


def test_an_address_is_deleted_twelve_months_after_the_person_left(caplog):
    left("gone@example.org", months=12, days=1)
    left("never-confirmed@example.org", months=30, confirmed_at=None)
    kept = {
        left("today@example.org", months=12),
        left("recent@example.org", months=11),
        NewsletterSubscriptionFactory(subscribed_at=timezone.now() - timedelta(days=900)),
    }

    with caplog.at_level("INFO"):
        assert clean() == {"deleted": 2}

    assert set(NewsletterSubscription.objects.all()) == kept
    assert "people who left deleted: 2" in caplog.text and "@example.org" not in caplog.text
    assert clean() == {"deleted": 0}


def test_who_came_back_keeps_the_subscription():
    """The day in the row is of the last time that the person left."""
    subscription = left("back@example.org", months=20)
    subscription.confirm([])

    assert clean() == {"deleted": 0}

    NewsletterSubscription.unsubscribe(pk=subscription.pk)
    assert clean() == {"deleted": 0}


def test_the_addresses_go_also_while_the_newsletter_is_off(newsletter_on):
    newsletter_on.newsletter_enabled = False
    newsletter_on.save()
    left("gone@example.org", months=13)

    assert clean() == {"deleted": 1}


def test_the_history_of_the_admin_forgets_the_address_too():
    """Staff switched it off, and the entry has the address in its title."""
    subscription = NewsletterSubscriptionFactory(email="gone@example.org")
    browser = Client()
    browser.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    edit = reverse("newslettersubscription:edit", args=[subscription.pk])
    browser.post(edit, {})
    subscription.refresh_from_db()
    assert not subscription.is_active and subscription.unsubscribed_at
    assert ModelLogEntry.objects.filter(label__contains="gone@example.org").exists()
    subscription.unsubscribed_at -= timedelta(days=400)
    subscription.save()

    assert clean() == {"deleted": 1}

    assert not ModelLogEntry.objects.filter(label__contains="gone@example.org").exists()


def test_the_update_gives_a_day_to_who_left_without_one():
    """Nothing disappears at once: the twelve months start with the update."""
    old = NewsletterSubscriptionFactory(is_active=False, confirmed_at=None)
    confirmed = NewsletterSubscriptionFactory(is_active=False)
    known = left("known@example.org", months=5)
    untouched = [
        NewsletterSubscriptionFactory(),
        # Asked for the newsletter and has not confirmed yet: this is not leaving.
        NewsletterSubscriptionFactory(
            is_active=False, confirmed_at=None, confirm_by=timezone.now() + timedelta(days=9)
        ),
    ]
    before = known.unsubscribed_at
    migration = import_module(f"apps.website.migrations.{MIGRATION}")

    migration.write_the_day(apps, None)

    for subscription in (old, confirmed):
        subscription.refresh_from_db()
        assert abs(timezone.now() - subscription.unsubscribed_at) < timedelta(minutes=1)
    known.refresh_from_db()
    assert known.unsubscribed_at == before
    for subscription in untouched:
        subscription.refresh_from_db()
        assert subscription.unsubscribed_at is None
    assert clean() == {"deleted": 0}
