"""
Shared fixtures for the payment tests (views and Stripe SDK).
"""

import json
from base64 import b64decode
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.module_loading import import_string
from django_q.models import OrmQ

from apps.events import ledger
from apps.events.models import EventRegistration, LatePayment, MoneyMovement
from apps.events.tasks import expire_pending_bank_transfers

User = get_user_model()


@pytest.fixture(autouse=True)
def the_book_is_right(request):
    """
    After each test the money that the providers reported is in the book, and only once.

    A test that puts a payment in the database by hand says so with the mark "by_hand".
    """
    node = request.node
    if not node.get_closest_marker("django_db") or node.get_closest_marker("by_hand"):
        yield
        return
    request.getfixturevalue("db")
    yield
    reported = {}
    for late in LatePayment.objects.exclude(reason="unverified").exclude(amount=None):
        registration = late.registration
        if late.decision == "kept" and registration and registration.payment_status == "refunded":
            continue  # Before that the club kept it, or after: only the test knows.
        left = 0 if late.decision == "refunded" else late.amount
        reported[late.provider, late.session_id] = left
    for paid in EventRegistration.objects.filter(payment_status="paid", paid_amount__gt=0):
        reported[paid.payment_provider, paid.payment_session_id] = paid.paid_amount
    for (provider, session_id), left in reported.items():
        if provider in ledger.ONLINE and session_id:
            rows = MoneyMovement.objects.filter(provider=provider, session_id=session_id)
            assert (rows.filter(kind="received").count(), ledger.held(rows)) == (1, left)


@pytest.fixture
def events_area_page(db):
    """Create an EventsAreaPage under the default site root for URL resolution."""
    from wagtail.models import Page, Site

    from apps.website.models.pages import EventsAreaPage

    # Clear Wagtail's Site root paths cache to avoid stale entries from other test classes
    Site.clear_site_root_paths_cache()

    site = Site.objects.filter(is_default_site=True).first()
    parent = site.root_page if site else Page.objects.first()
    page = EventsAreaPage(title="Events Area", slug="events-area")
    parent.add_child(instance=page)
    return page


def _create_event_page(**kwargs):
    """Create a minimal EventDetailPage for testing."""
    from wagtail.models import Page

    from apps.website.models.pages import EventDetailPage

    defaults = {
        "title": "Paid Event",
        "start_date": timezone.now() + timedelta(days=30),
        "base_fee": Decimal("50.00"),
        "registration_open": True,
        "max_attendees": 100,
    }
    defaults.update(kwargs)

    # Ensure unique slug
    if "slug" not in defaults:
        import uuid

        defaults["slug"] = f"paid-event-{uuid.uuid4().hex[:8]}"

    root = Page.objects.first()
    event = EventDetailPage(**defaults)
    root.add_child(instance=event)
    return event


@pytest.fixture
def user(db):
    return User.objects.create_user(
        username="paytest", password="testpass123456", email="pay@test.com"
    )


@pytest.fixture
def event_page(db):
    return _create_event_page()


@pytest.fixture
def registration(db, user, event_page):
    with patch("apps.notifications.services.create_notification"):
        return EventRegistration.objects.create(
            event=event_page,
            user=user,
            payment_amount=Decimal("50.00"),
            payment_status="pending",
        )


@pytest.fixture
def payment_settings(db):
    from wagtail.models import Site

    from apps.website.models.settings import PaymentSettings

    site = Site.objects.get(is_default_site=True)
    ps, _ = PaymentSettings.objects.get_or_create(site=site)
    ps.payment_mode = "test"
    ps.stripe_test_enabled = True
    ps.stripe_test_public_key = "pk_test_xxx"
    ps.stripe_test_secret_key = "sk_test_xxx"
    ps.stripe_test_webhook_secret = "whsec_test_xxx"
    ps.paypal_test_enabled = True
    ps.paypal_test_client_id = "paypal_test_id"
    ps.paypal_test_secret = "paypal_test_secret"
    ps.bank_transfer_enabled = True
    ps.bank_iban = "IT60X0542811101000000123456"
    ps.bank_transfer_expiry_days = 5
    ps.save()
    return ps


class PayPal:
    """
    Answers like PayPal, and remembers what the site asked.

    ``capture`` and ``order`` say what PayPal answers to who takes the money and to who
    looks at the order: the status of the capture, the status of an order without one, the
    number of an HTTP error, or None for no answer at all.
    """

    ORDERS = ("CREATED", "APPROVED", "PAYER_ACTION_REQUIRED")

    def __init__(self):
        self.accounts = []  # the client ID of each access
        self.asked = []
        self.orders = []
        self.request_ids = set()
        self.capture = self.order = None
        self.issue = "INSTRUMENT_DECLINED"
        self.amount = "50.00"
        self.meanwhile = None  # called once, while the site waits for the answer

    def __call__(self, request):
        if request.url.path == "/v1/oauth2/token":
            credentials = b64decode(request.headers["Authorization"].split()[1]).decode()
            self.accounts.append(credentials.split(":")[0])
            return httpx.Response(200, json={"access_token": "TOKEN"})
        if request.url.path == "/v2/checkout/orders":
            self.orders.append(json.loads(request.content))
            link = {"rel": "payer-action", "href": "https://paypal.test/approve"}
            return httpx.Response(200, json={"id": "ORDER-1", "links": [link]})
        self.asked.append("capture" if request.method == "POST" else "order")
        if self.meanwhile:
            meanwhile, self.meanwhile = self.meanwhile, None
            meanwhile()
        status = self.order
        if request.method == "POST":
            self.request_ids.add(request.headers.get("PayPal-Request-Id"))
            status = self.capture
        if status is None:
            raise httpx.ReadTimeout("slow")
        if isinstance(status, int):
            return httpx.Response(status, json={"details": [{"issue": self.issue}]})
        capture = {
            "id": "CAP-1",
            "status": status,
            "amount": {"currency_code": "EUR", "value": self.amount},
        }
        return httpx.Response(
            200,
            json={
                "status": status if status in self.ORDERS else "COMPLETED",
                "payer": {"email_address": "payer@example.org"},
                "purchase_units": [
                    {"payments": {"captures": [] if status in self.ORDERS else [capture]}}
                ],
            },
        )


@pytest.fixture()
def paypal(monkeypatch):
    paypal = PayPal()
    client_class = httpx.Client
    monkeypatch.setattr(
        "apps.events.payment.httpx.Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(paypal)),
    )
    return paypal


def _work(module):
    for queued in OrmQ.objects.order_by("pk"):
        task = queued.task
        if task["func"].startswith(module):
            queued.delete()
            import_string(task["func"])(*task["args"], **task["kwargs"])


@pytest.fixture()
def hourly_job(db):
    """Runs the job and then, like the worker, the questions it left in the queue."""

    def run():
        count = expire_pending_bank_transfers()
        _work("apps.events.tasks.")
        return count

    return run


@pytest.fixture()
def worker(db):
    """Does what the payments left in the queue: the pages of Stripe to close."""
    return lambda: _work("apps.events.payment.")


@pytest.fixture()
def stripe_session():
    """What Stripe says about the session, and the last request to open one."""
    session = SimpleNamespace(
        id="cs_1",
        url="https://stripe.test/pay",
        status="open",
        payment_status="unpaid",
        payment_intent="pi_1",
        amount_total=5000,
        metadata=None,
    )
    with (
        patch("stripe.checkout.Session.create", return_value=session) as create,
        patch("stripe.checkout.Session.retrieve", return_value=session) as retrieve,
    ):
        session.create, session.retrieve = create, retrieve
        yield session
