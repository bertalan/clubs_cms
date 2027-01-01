"""The conditions of sale: who has to accept them, which text, and what stays in the registration."""

import re
import time
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone
from wagtail.models import PageViewRestriction

from apps.core.tests.css_page import Page as StyledPage
from apps.core.tests.test_theme_contrast import every_theme
from apps.events.models import AcceptedConditions, EventRegistration
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    PrivacyPageFactory,
    SaleConditionsPageFactory,
    translate,
)

pytestmark = pytest.mark.django_db

TO_PAY = "Register with obligation to pay"


@pytest.fixture(params=["member", "guest"])
def reader(request, client):
    if request.param == "member":
        client.force_login(ClubUserFactory())
    return client


@pytest.fixture()
def event():
    return EventPageFactory(base_fee=50)


def form_of(response):
    return BeautifulSoup(response.content, "html.parser").select_one("form.register-form")


def open_form(client, event):
    return form_of(client.get(event.url + "register/"))


def send(client, event, form, **data):
    """Fill the form as it was opened. ``accept_terms=None`` leaves the box empty."""
    shown = form.find("input", attrs={"name": "conditions_shown"})
    values = {
        "first_name": "Wilhelmina",
        "last_name": "Guestson",
        "email": "w.guestson@example.org",
        "guests": 0,
        "website": "",
        "form_ts": int(time.time()) - 10,
        "accept_terms": "on",
        **({"conditions_shown": shown["value"]} if shown else {}),
        **data,
    }
    return client.post(
        event.url + "register/", {name: value for name, value in values.items() if value is not None}
    )


def edit(page, **fields):
    for name, value in fields.items():
        setattr(page, name, value)
    page.save_revision().publish()


# ---------------------------------------------------------------------------
# The box and its link
# ---------------------------------------------------------------------------


def test_the_link_opens_the_conditions_in_the_language_of_the_event(reader, event):
    page = SaleConditionsPageFactory()

    for shown, conditions in [(event, page), (translate(event, "it"), translate(page, "it"))]:
        address = shown.url + "register/"
        # Also when the form comes back with an error
        for response in (reader.get(address), reader.post(address, {})):
            label = form_of(response).find("label", attrs={"for": "id_accept_terms"})
            assert [link["href"] for link in label.select("a")] == [conditions.url]
        assert "gets the money back" in reader.get(conditions.url).text


@every_theme
def test_the_link_does_not_look_like_the_text(slug, client, event):
    SaleConditionsPageFactory()
    styled = StyledPage(slug, "light", client.get(event.url + "register/").text)

    link = styled.soup.select_one('label[for="id_accept_terms"] a')

    assert "underline" in (styled.property(link, "text-decoration") or "")


@pytest.mark.parametrize("state", ["no page", "draft", "closed"])
def test_without_a_page_to_open_there_is_nothing_to_accept(reader, event, state):
    if state != "no page":
        page = SaleConditionsPageFactory(live=state == "closed")
    if state == "closed":
        PageViewRestriction.objects.create(
            page=page, restriction_type=PageViewRestriction.PASSWORD, password="ride"
        )

    form = open_form(reader, event)
    assert not form.find(id="id_accept_terms")
    assert "Conditions of sale" not in form.text
    assert not form.select('a[href=""]')

    assert send(reader, event, form, accept_terms=None).status_code == 302
    registration = EventRegistration.objects.get()
    assert registration.conditions is None
    assert registration.conditions_accepted_at is None


def test_a_free_event_has_nothing_to_accept(reader):
    SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=0)

    form = open_form(reader, event)
    assert not form.find(id="id_accept_terms")
    assert form.find("button", type="submit").get_text(strip=True) == "Register"

    send(reader, event, form, accept_terms=None)
    assert EventRegistration.objects.get().conditions is None


def test_only_the_passenger_pays(reader):
    SaleConditionsPageFactory()

    form = open_form(reader, EventPageFactory(base_fee=0, passenger_fee=20))

    assert form.find(id="id_accept_terms")
    assert form.find(id="submit-to-pay").get_text() == TO_PAY


def test_the_privacy_notice_is_apart(reader, event):
    privacy = PrivacyPageFactory()
    SaleConditionsPageFactory()

    form = open_form(reader, event)

    link = form.find("a", href=privacy.url)
    assert link.find_parent("fieldset") is None
    assert not link.find_parent("label")


def test_no_privacy_page_no_link(reader, event):
    form = open_form(reader, event)
    assert "How we handle your data" not in form.text


def test_the_button_names_the_payment(reader, event):
    button = open_form(reader, event).find("button", type="submit")
    visible = [span.get_text() for span in button.select("span") if not span.has_attr("hidden")]
    assert visible == [TO_PAY]


# ---------------------------------------------------------------------------
# What the registration keeps
# ---------------------------------------------------------------------------


def test_the_registration_keeps_the_text_and_the_moment(reader, event):
    page = SaleConditionsPageFactory()

    assert send(reader, event, open_form(reader, event)).status_code == 302

    registration = EventRegistration.objects.get()
    assert abs(registration.conditions_accepted_at - timezone.now()) < timedelta(minutes=1)
    version = registration.conditions
    assert (version.language, version.title, version.text, version.published_at) == (
        "en",
        page.title,
        page.body,
        page.last_published_at,
    )

    # The page changes and goes: what was accepted does not.
    edit(page, body="<p>Nobody gets the money back.</p>")
    page.delete()
    registration.refresh_from_db()
    assert "gets the money back" in registration.conditions.text
    assert "Nobody" not in registration.conditions.text


def test_the_same_text_is_stored_once_and_a_new_text_is_a_new_version(client, event):
    page = SaleConditionsPageFactory()
    for change in ({}, {}, {"body": "<p>Nobody gets the money back.</p>"}):
        if change:
            edit(page, **change)
        client.force_login(ClubUserFactory())
        send(client, event, open_form(client, event))

    versions = [registration.conditions_id for registration in EventRegistration.objects.order_by("pk")]
    assert versions[0] == versions[1] != versions[2]
    assert AcceptedConditions.objects.count() == 2


def test_an_accepted_text_cannot_be_deleted(reader, event):
    SaleConditionsPageFactory()
    send(reader, event, open_form(reader, event))
    with pytest.raises(ProtectedError):
        AcceptedConditions.objects.get().delete()


def test_the_box_is_required(reader, event):
    SaleConditionsPageFactory()

    form = form_of(send(reader, event, open_form(reader, event), accept_terms=None))

    assert form.find(id="id_accept_terms")["aria-invalid"] == "true"
    assert "Accept the conditions of sale to register." in form.find(id="id_accept_terms_error").text
    assert not EventRegistration.objects.exists()
    assert not AcceptedConditions.objects.exists()


@pytest.mark.parametrize("appeared", [False, True], ids=["edited", "written"])
def test_the_text_changes_while_the_form_is_open(reader, event, appeared):
    """Nobody accepts a text that was not there to read."""
    page = None if appeared else SaleConditionsPageFactory()
    opened = open_form(reader, event)
    if appeared:
        SaleConditionsPageFactory()
    else:
        edit(page, body="<p>Nobody gets the money back.</p>")

    form = form_of(send(reader, event, opened))

    assert not EventRegistration.objects.exists()
    assert "have changed since you opened this page" in form.find(id="id_accept_terms_error").text
    assert not form.find(id="id_accept_terms").has_attr("checked")

    assert send(reader, event, form).status_code == 302
    assert EventRegistration.objects.get().conditions.published_at


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------


MISSING = "The conditions of sale are missing"


@pytest.fixture()
def staff(client):
    def sign_in(*permissions, **fields):
        user = ClubUserFactory(is_staff=True, **fields)
        user.user_permissions.add(
            *Permission.objects.filter(codename__in=["access_admin", *permissions])
        )
        client.force_login(user)
        return client

    return sign_in


def home_panel(client):
    return client.get(reverse("wagtailadmin_home")).text


def test_the_panel_says_that_the_conditions_are_missing(staff, event):
    client = staff(is_superuser=True)
    html = home_panel(client)
    assert MISSING in html

    address = re.search(r'href="([^"]*/saleconditionspage/[^"]*)"', html)[1]
    assert client.get(address).status_code == 200

    # The link opens the draft when there is one
    page = SaleConditionsPageFactory(live=False)
    html = home_panel(client)
    assert MISSING in html
    assert f'href="{reverse("wagtailadmin_pages:edit", args=[page.pk])}"' in html

    edit(page)
    assert MISSING not in home_panel(client)


def test_who_manages_the_registrations_sees_it_without_the_link(staff, event):
    html = home_panel(staff("change_eventregistration"))
    assert MISSING in html
    assert "saleconditionspage" not in html


def test_who_does_something_else_does_not_see_it(staff, event):
    assert MISSING not in home_panel(staff())


@pytest.mark.parametrize(
    "fields",
    [
        {"base_fee": 0},
        {"base_fee": 50, "registration_open": False},
        {"base_fee": 50, "live": False},
        {"base_fee": 50, "start_date": timezone.now() - timedelta(days=2)},
    ],
    ids=["free", "closed", "draft", "over"],
)
def test_nothing_is_missing_without_an_event_to_pay(staff, fields):
    EventPageFactory(**fields)
    assert MISSING not in home_panel(staff(is_superuser=True))


def test_the_registration_shows_the_accepted_text_to_staff(reader, event):
    SaleConditionsPageFactory()
    send(reader, event, open_form(reader, event))
    registration = EventRegistration.objects.get()
    before = EventRegistrationFactory(event=event)

    reader.force_login(ClubUserFactory(is_superuser=True, is_staff=True))
    html = reader.get(reverse("eventregistrations:edit", args=[registration.pk])).text
    assert "Show the text that was accepted" in html
    assert "Who cancels two weeks before gets the money back." in html

    html = reader.get(reverse("eventregistrations:edit", args=[before.pk])).text
    assert "Show the text that was accepted" not in html
