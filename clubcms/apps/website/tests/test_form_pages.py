"""The upload of photos and the card check look like the other forms of the site."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.website.models import GalleryPage, PartnerPage

pytestmark = pytest.mark.django_db


def add(page):
    return Page.objects.filter(depth=2).first().add_child(instance=page)


def read(client, address):
    response = client.get(address)
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser").main


def test_the_upload_has_a_margin_and_our_fields(client, active_member):
    gallery = add(GalleryPage(title="Gallery", slug="gallery"))
    client.force_login(active_member)
    page = read(client, gallery.url + gallery.reverse_subpage("upload_photo"))

    assert page.select_one(".container form")
    assert page.select_one("form [type=submit]")["class"] == ["btn", "btn--primary"]
    assert page.select_one("[name=title_prefix]")["class"] == ["form-input"]
    assert page.select_one("[name=event]")["class"] == ["form-select"]


def test_the_button_of_the_card_check_is_one_of_ours(client):
    """In three themes its own colour is the one of the page behind it."""
    owner = ClubUserFactory()
    add(PartnerPage(title="Garage", slug="garage", partner_owner=owner))
    client.force_login(owner)
    page = read(client, reverse("website:verify_member"))

    # Not on .page-verification itself: its own padding takes the margin away
    assert page.select_one(".page-verification .container form")
    assert page.select_one("form [type=submit]")["class"] == ["btn", "btn--primary"]
