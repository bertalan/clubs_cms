"""A membership request comes from the member. Staff decide about it, and do not write one."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembershipRequest

pytestmark = pytest.mark.django_db

LIST = "membership_requests:index"


@pytest.fixture
def asked(db):
    return MembershipRequest.objects.create(user=ClubUserFactory(), product=ProductFactory())


def links(answer):
    page = BeautifulSoup(answer.content, "html.parser")
    return {each.get("href") or each.get("action") for each in page.select("a[href], form")}


def leads_to_a_new_one(answer):
    there = [link for link in links(answer) if link and "membership_requests/" in link]
    return [link for link in there if "/new/" in link or "/copy/" in link]


@pytest.mark.parametrize("page", ["new", "copy"])
def test_there_is_no_page_to_write_a_request(admin_client, asked, page):
    address = reverse(LIST) + {"new": "new/", "copy": f"copy/{asked.pk}/"}[page]

    # The address falls to the pages of the site, in the language of the visitor.
    assert admin_client.get(address, follow=True).status_code == 404
    assert admin_client.post(address, {"admin_notes": "Hello"}, follow=True).status_code == 404
    assert MembershipRequest.objects.count() == 1


def test_no_link_leads_there(admin_client, asked):
    addresses = [
        reverse("wagtailadmin_home"),
        reverse(LIST),
        reverse("membership_requests:edit", args=[asked.pk]),
        reverse("membership_requests:inspect", args=[asked.pk]),
        reverse("clubusers:edit", args=[asked.user.pk]),
    ]
    for address in addresses:
        answer = admin_client.get(address)

        assert answer.status_code == 200
        assert leads_to_a_new_one(answer) == []


def test_the_empty_list_does_not_invite_to_add_one(admin_client, db):
    answer = admin_client.get(reverse(LIST))

    assert answer.status_code == 200
    assert leads_to_a_new_one(answer) == []
    assert "add one" not in answer.text


def test_staff_still_read_and_answer_a_request(admin_client, asked):
    for name in ("edit", "inspect", "history", "usage", "delete"):
        address = reverse(f"membership_requests:{name}", args=[asked.pk])
        assert admin_client.get(address).status_code == 200
