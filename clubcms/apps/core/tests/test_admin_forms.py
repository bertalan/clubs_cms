"""
The buttons that the project adds to the edit pages of the admin.

HTML allows no form inside another form. A browser drops the inner one, and its
end tag closes the form of the page: the buttons then send the wrong form, or
nothing at all.
"""

from datetime import date, timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.test import RequestFactory
from django.urls import reverse
from wagtail.admin.viewsets import viewsets
from wagtail.contrib.settings.registry import registry
from wagtail.contrib.settings.views import get_setting_edit_handler
from wagtail.models import Page, get_page_models

from apps.core.tests.browser_page import BrowserPage
from apps.factories import (
    ClubUserFactory,
    EventRegistrationFactory,
    ExternalEventFactory,
    FederatedClubFactory,
    ProductFactory,
)
from apps.federation.models import ExternalEvent
from apps.members.models import MembershipRequest

pytestmark = pytest.mark.django_db

CARD = {"card_number": "C-1", "membership_expiry": date.today() + timedelta(days=99)}


@pytest.fixture()
def admin(client):
    user = ClubUserFactory(is_staff=True, is_superuser=True)
    client.force_login(user)
    return user


def user_page(**fields):
    return reverse("clubusers:edit", args=[ClubUserFactory(**fields).pk])


def request_page(**fields):
    request = MembershipRequest.objects.create(
        user=ClubUserFactory(), product=ProductFactory(), **fields
    )
    return reverse("membership_requests:edit", args=[request.pk])


def club_page():
    club = FederatedClubFactory()
    return reverse(club.snippet_viewset.get_url_name("edit"), args=[club.pk])


def transfer_page():
    registration = EventRegistrationFactory(
        payment_provider="bank_transfer", payment_status="expired"
    )
    return reverse("events_transfer_decision", args=[registration.pk])


@pytest.mark.parametrize(
    "address",
    [
        lambda: request_page(),
        lambda: request_page(status="approved"),
        lambda: user_page(),
        lambda: user_page(**CARD),
        lambda: user_page(**CARD, card_status="suspended"),
        lambda: user_page(**CARD, card_status="terminated"),
        club_page,
        transfer_page,
        lambda: reverse("maintenance_admin"),
    ],
    ids=[
        "request", "answered request", "no card", "active card", "suspended card",
        "terminated card", "partner club", "bank transfer", "maintenance",
    ],
)
def test_every_button_of_the_page_has_its_form(client, admin, address):
    response = client.get(address())
    assert response.status_code == 200
    page = BrowserPage(response.text)

    assert page.nested == []
    assert [button["text"] for button in page.submits() if not button["owner"]] == []
    lost = [c.get("name") for c in page.controls if "form" in c and not c["owner"]]
    assert lost == []

    for form in page.forms:
        if "data-edit-form" in form:
            # Enter in a text field presses the first button: it must save the page.
            first = page.submits(form)[0]
            assert first["text"].startswith("Save") and "formaction" not in first


def panels_of_the_project():
    """The panels of every page, snippet, model and setting edited in the admin."""
    for model in get_page_models():
        yield model, model.get_edit_handler()
    for viewset in viewsets.viewsets:
        handler = getattr(viewset, "_edit_handler", None)
        if handler:
            yield viewset.model, handler
    for model in registry:
        yield model, get_setting_edit_handler(model)


def test_no_panel_has_a_form(admin):
    request = RequestFactory().get("/")
    request.user = admin
    found, seen = [], set()
    for model, handler in panels_of_the_project():
        if not model.__module__.startswith("apps."):
            continue
        seen.add(model.__name__)
        instance = ExternalEventFactory() if model is ExternalEvent else model()
        extra = {"parent_page": Page.objects.get(depth=1)} if issubclass(model, Page) else {}
        form = handler.get_form_class()(instance=instance, for_user=admin, **extra)
        panel = handler.get_bound_panel(instance=instance, request=request, form=form)
        if BrowserPage(panel.render_form_content()).forms:
            found.append(model.__name__)

    assert {"EventDetailPage", "ClubUser", "MembershipRequest", "FederatedClub"} <= seen
    assert {"ColorScheme", "PaymentSettings", "EventRegistration"} <= seen
    assert found == []


def test_no_fragment_of_the_admin_has_a_form():
    """In all their states: a fragment goes inside the form of the page."""
    folder = Path(settings.BASE_DIR) / "templates" / "admin"
    fragments = {
        path.relative_to(folder).as_posix(): path.read_text()
        for path in folder.rglob("*.html")
        if "{% extends" not in path.read_text()
    }

    assert "members/panels/request_actions.html" in fragments
    # A whole form of its own: the multiple upload shows it in the list of the files,
    # which is outside the form of the page.
    del fragments["core/held_image_form.html"]
    assert [name for name, html in fragments.items() if "<form" in html] == []
    # Two columns on a phone cut the second one.
    assert [name for name, html in fragments.items() if "columns: 1fr 1fr" in html] == []
    # A panel does not know the request: the tag prints nothing there.
    assert [name for name, html in fragments.items() if "csrf_token" in html] == []
