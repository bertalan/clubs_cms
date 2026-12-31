"""The box to accept the terms links to a privacy page that the reader can open, or to nothing."""

import re

import pytest
from wagtail.models import PageViewRestriction

from apps.factories import ClubUserFactory, EventPageFactory, PrivacyPageFactory, translate

pytestmark = pytest.mark.django_db


@pytest.fixture(params=["member", "guest"])
def reader(request, client):
    if request.param == "member":
        client.force_login(ClubUserFactory())
    return client


def label_in(html):
    return re.search(r'<label for="id_accept_terms">(.*?)</label>', html, re.S)[1]


def links_in(label):
    return re.findall(r"href='([^']*)'", label)


def test_the_link_opens_the_privacy_page_in_the_language_of_the_event(reader):
    event, privacy = EventPageFactory(), PrivacyPageFactory()

    for event_page, page in [(event, privacy), (translate(event, "it"), translate(privacy, "it"))]:
        address = event_page.url + "register/"
        assert links_in(label_in(reader.get(address).text)) == [page.url]
        # Also when the form comes back with an error
        assert links_in(label_in(reader.post(address, {}).text)) == [page.url]
        assert reader.get(page.url).status_code == 200


@pytest.mark.parametrize("state", ["no page", "draft", "closed"])
def test_without_a_page_to_open_there_is_only_the_text(client, state):
    if state != "no page":
        page = PrivacyPageFactory(live=state == "closed")
    if state == "closed":
        PageViewRestriction.objects.create(page=page, restriction_type=PageViewRestriction.LOGIN)

    label = label_in(client.get(EventPageFactory().url + "register/").text)

    assert "I accept the terms and conditions" in label
    assert "<a" not in label
