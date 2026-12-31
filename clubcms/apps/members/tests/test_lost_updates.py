"""Who saves a page does not undo what somebody else changed in the meantime."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import ClubUser, MembersAreaPage, MembershipRequest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

# What the member sends from each page, and what must be saved.
PAGES = {
    "profile/": (
        {"first_name": "Ada", "last_name": "Rossi", "city": "Lecco", "country": "IT"},
        {"first_name": "Ada", "city": "Lecco"},
    ),
    "privacy/": ({"public_profile": "on"}, {"public_profile": True, "show_in_directory": False}),
    "aid/": (
        {"aid_available": "on", "aid_radius_km": 40, "aid_from_everybody": "on"},
        {"aid_available": True, "aid_radius_km": 40, "aid_open_since": timezone.localdate()},
    ),
}


@pytest.fixture
def meanwhile():
    """Do something after a page has read a row and before it writes it."""
    handlers = []

    def connect(model, change):
        def handler(**kwargs):
            pre_save.disconnect(handler, sender=model)
            change()

        pre_save.connect(handler, sender=model, weak=False)
        handlers.append((handler, model))

    yield connect
    for handler, model in handlers:
        pre_save.disconnect(handler, sender=model)


@pytest.fixture
def asked():
    member = ClubUserFactory(
        card_number="C-1",
        membership_expiry=timezone.localdate() + timedelta(days=10),
        show_in_directory=True,
        aid_question_due=True,
    )
    return MembershipRequest.objects.create(user=member, product=ProductFactory())


@pytest.mark.parametrize("address", PAGES)
def test_a_renewal_stays_when_the_member_saves_a_page(client, meanwhile, asked, address):
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members-x")
    )
    data, saved = PAGES[address]
    client.force_login(asked.user)
    meanwhile(ClubUser, asked.approve)

    answer = client.post(area.url + address, data)

    assert answer.status_code == 302
    member = ClubUser.objects.get(pk=asked.user_id)
    assert member.membership_expiry > timezone.localdate() + timedelta(days=300)
    assert {name: getattr(member, name) for name in saved} == saved


def test_the_answer_of_the_member_about_the_open_form_is_saved_too(client, meanwhile, asked):
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members-x")
    )
    client.force_login(asked.user)

    client.post(f"{area.url}aid/", PAGES["aid/"][0])

    assert not ClubUser.objects.get(pk=asked.user_id).aid_question_due


def test_an_approval_stays_when_staff_write_to_the_member(admin_client, meanwhile, asked):
    meanwhile(MembershipRequest, MembershipRequest.objects.get(pk=asked.pk).approve)

    answer = admin_client.post(
        reverse("membership_requests:edit", args=[asked.pk]), {"admin_notes": "Welcome back"}
    )

    assert answer.status_code == 302
    before = asked.updated_at
    asked.refresh_from_db()
    assert (asked.status, asked.admin_notes) == ("approved", "Welcome back")
    assert asked.processed_at
    assert asked.updated_at > before


@pytest.fixture
def open_the_request(admin_client, asked):
    """Open its page. What comes back saves that page later, as a browser does."""

    def open_page():
        address = reverse("membership_requests:edit", args=[asked.pk])
        page = BeautifulSoup(admin_client.get(address).content, "html.parser")
        response = page.select_one("textarea[name=admin_notes]")
        inputs = response.find_parent("form").select("input[name]")
        shown = {field["name"]: field.get("value", "") for field in inputs}
        shown["admin_notes"] = response.text.strip()

        def save(**written):
            answer = admin_client.post(address, shown | written)
            assert answer.status_code == 302
            asked.refresh_from_db()
            return asked.status, asked.admin_notes

        return save

    return open_page


def test_the_reason_of_a_refusal_stays_when_a_colleague_saves_an_older_page(
    open_the_request, asked
):
    save = open_the_request()
    MembershipRequest.objects.get(pk=asked.pk).reject(reason="Payment missing")

    assert save() == ("rejected", "Payment missing")


def test_the_reason_of_a_refusal_stays_when_it_comes_during_the_save(
    open_the_request, meanwhile, asked
):
    save = open_the_request()
    other = MembershipRequest.objects.get(pk=asked.pk)
    meanwhile(MembershipRequest, lambda: other.reject(reason="Payment missing"))

    assert save() == ("rejected", "Payment missing")


def test_a_response_written_on_purpose_replaces_the_reason(open_the_request, asked):
    save = open_the_request()
    MembershipRequest.objects.get(pk=asked.pk).reject(reason="Payment missing")

    assert save(admin_notes="Call us") == ("rejected", "Call us")


def test_a_response_can_be_emptied(open_the_request, asked):
    MembershipRequest.objects.filter(pk=asked.pk).update(admin_notes="Two\nlines")
    save = open_the_request()

    assert save(admin_notes="") == ("pending", "")
