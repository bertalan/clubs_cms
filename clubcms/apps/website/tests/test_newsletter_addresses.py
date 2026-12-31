"""One email address is one subscription, however it is written."""

import time
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone
from wagtail.models import Page, Site

from apps.factories import (
    ClubUserFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.website.models import (
    HomePage,
    NewsletterCategory,
    NewsletterDelivery,
    NewsletterPage,
    NewsletterSubscription,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

BEFORE = "0040_news_box_and_contact_messages"
NAME = "0041_newsletter_address_without_case"


@pytest.fixture
def page():
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="address-home"))
    Site.objects.filter(is_default_site=True).update(root_page=home)
    Site.clear_site_root_paths_cache()
    return home.add_child(instance=NewsletterPage(title="Newsletter", slug="newsletter"))


def subscribe(client, page, email):
    data = {"email": email, "form_ts": str(int(time.time()) - 60)}
    return client.post(page.url + "subscribe/", data)


def test_another_spelling_is_the_same_subscription(client, page):
    first = subscribe(client, page, "Ada.Rossi@example.org")
    second = subscribe(client, page, "ada.rossi@example.org")

    assert first.status_code == second.status_code == 302
    assert NewsletterSubscription.objects.get().email == "Ada.Rossi@example.org"


def test_who_left_can_come_back_with_another_spelling(client, page):
    NewsletterSubscriptionFactory(
        email="Ada@example.org", is_active=False, unsubscribed_at=timezone.now()
    )

    subscribe(client, page, "ada@example.org")

    subscription = NewsletterSubscription.objects.get()
    subscription.confirm([])
    assert subscription.receives and subscription.unsubscribed_at is None


def test_the_database_refuses_a_second_spelling():
    """Also from the admin, an import or two requests at the same time."""
    NewsletterSubscriptionFactory(email="Ada@example.org")

    with pytest.raises(IntegrityError), transaction.atomic():
        NewsletterSubscriptionFactory(email="ada@example.org")
    with pytest.raises(ValidationError, match="This address is already subscribed."):
        NewsletterSubscription(email="ADA@example.org").full_clean()


def test_the_archive_recognises_a_subscriber(client, page):
    NewsletterSubscriptionFactory(email="Ada@example.org")
    newsletter = NewsletterFactory(status="sent", sent_at=timezone.now(), is_public=False)
    client.force_login(ClubUserFactory(email="ada@example.org"))

    assert newsletter.subject in client.get(page.url).content.decode()
    assert client.get(f"{page.url}{newsletter.pk}/").status_code == 200


# ---------------------------------------------------------------------------
# The duplicates of the earlier versions
# ---------------------------------------------------------------------------


@pytest.fixture
def migrate():
    """Go back to the version before, call a function there, and come forward again."""

    def run(prepare):
        loader = MigrationLoader(connection)
        migration = loader.get_migration("website", NAME)
        before = loader.project_state(("website", BEFORE))
        # The new rows of the test still have foreign keys to check, and PostgreSQL
        # would refuse to change the table.
        connection.check_constraints()
        with connection.schema_editor() as editor:
            migration.unapply(before.clone(), editor)
        prepare()
        with connection.schema_editor() as editor:
            migration.apply(before.clone(), editor)

    return run


def _subscription(email, days, **fields):
    """A subscription made some days ago."""
    when = timezone.now() - timedelta(days=days)
    return NewsletterSubscriptionFactory(email=email, subscribed_at=when, **fields)


def test_two_spellings_become_the_oldest_subscription(migrate):
    news, events = (
        NewsletterCategory.objects.create(name=name, slug=name) for name in ("news", "events")
    )

    def prepare():
        _subscription("ada@example.org", days=5).categories.add(events)
        _subscription("Ada@example.org", days=9).categories.add(news)
        _subscription("ADA@example.org", days=1)
        _subscription("bob@example.org", days=2)

    migrate(prepare)

    ada, bob = NewsletterSubscription.objects.order_by("subscribed_at")
    assert (ada.email, bob.email) == ("Ada@example.org", "bob@example.org")
    assert ada.is_active and bob.is_active
    assert ada.unsubscribed_at is None
    assert {category.slug for category in ada.categories.all()} == {"news", "events"}
    assert not bob.categories.exists()


def _days_ago(days):
    return days and timezone.now() - timedelta(days=days)


# For each spelling: when it subscribed and when it left, in days. "?" is a row that left
# without a date, for example turned off in the admin.
@pytest.mark.parametrize(
    "rows, active",
    [
        ([(300, 200), (30, None)], True),
        ([(300, None), (250, 200)], False),
        ([(300, None), (250, 200), (30, None)], True),
        ([(300, 20), (30, None)], False),
        ([(300, "?"), (30, None)], False),
        ([(300, 200), (150, 100)], False),
    ],
    ids=["came back", "left", "came back again", "left later", "no date", "left twice"],
)
def test_the_latest_choice_counts(migrate, rows, active):
    """Without a date that tells, the address stays out."""
    spellings = ["Ada@example.org", "ada@example.org", "ADA@example.org"]

    def prepare():
        for email, (joined, left) in zip(spellings, rows):
            _subscription(
                email,
                days=joined,
                is_active=left is None,
                unsubscribed_at=None if left == "?" else _days_ago(left),
            )

    migrate(prepare)

    subscription = NewsletterSubscription.objects.get()
    assert subscription.is_active == active
    if active:
        assert subscription.unsubscribed_at is None
        # The row of the choice that counts, with its date.
        assert (timezone.now() - subscription.subscribed_at).days == 30
    else:
        dates = [left for _joined, left in rows if isinstance(left, int)]
        expected = min(dates, default=None)
        found = subscription.unsubscribed_at
        assert (found and (timezone.now() - found).days) == expected


def test_who_came_back_keeps_only_the_new_categories(migrate):
    news, events = (
        NewsletterCategory.objects.create(name=name, slug=name) for name in ("news", "events")
    )

    def prepare():
        _subscription(
            "Ada@example.org", days=300, is_active=False, unsubscribed_at=_days_ago(200)
        ).categories.add(news)
        _subscription("ada@example.org", days=30).categories.add(events)

    migrate(prepare)

    assert [c.slug for c in NewsletterSubscription.objects.get().categories.all()] == ["events"]


def test_a_newsletter_that_arrived_is_not_sent_again(migrate):
    """The kept row takes the outcome that says that the newsletter may have arrived."""
    pairs = [
        ("sent", "pending", "sent"),
        ("pending", "sent", "sent"),
        (None, "sent", "sent"),
        ("failed", "sending", "sending"),
        ("pending", "pending", "pending"),
        ("pending", None, "pending"),
    ]
    newsletters = NewsletterFactory.create_batch(len(pairs), status="sending")

    def prepare():
        kept = _subscription("Ada@example.org", days=9)
        other = _subscription("ada@example.org", days=1)
        for newsletter, statuses in zip(newsletters, pairs):
            for subscription, status in zip((kept, other), statuses):
                if status:
                    NewsletterDelivery.objects.create(
                        newsletter=newsletter, subscription=subscription, status=status
                    )

    migrate(prepare)

    subscription = NewsletterSubscription.objects.get()
    outcomes = dict(subscription.deliveries.values_list("newsletter", "status"))
    assert outcomes == {
        newsletter.pk: expected for newsletter, (*_, expected) in zip(newsletters, pairs)
    }
    assert NewsletterDelivery.objects.count() == len(pairs)
