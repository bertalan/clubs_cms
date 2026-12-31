"""What two clubs tell each other about roadside help: areas and numbers, never a person."""

import json
import logging

import pytest
from wagtail.models import Page, PageViewRestriction

from apps.factories import FederatedClubFactory
from apps.federation.api.security import build_signed_request
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_areas import LECCO, add_helpers

pytestmark = [pytest.mark.django_db, pytest.mark.urls("apps.federation.tests.urls_test")]

URL = "/api/federation/aid-areas/"


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="aid-areas", enable_federation=True)
    )


@pytest.fixture
def partner():
    return FederatedClubFactory(
        share_our_helpers=True,
        inbound_secret="sk_ours",
        outbound_key="pk_theirs",
        outbound_secret="sk_theirs",
    )


def ask(client, partner, path=URL):
    signed = build_signed_request(
        f"http://testserver{path}", partner.inbound_key, partner.inbound_secret
    )
    return client.get(path, headers=dict(signed.header_items()))


def test_the_partner_reads_areas_and_numbers_from_three_up(client, aid_page, partner):
    add_helpers(3)
    add_helpers(2, "Lecco", LECCO)

    answer = ask(client, partner).json()

    assert answer.pop("url").startswith("http://testserver/")
    assert answer == {
        "areas": [{"area": "Bergamo", "members": 3}, {"area": "Lecco", "members": None}]
    }


def test_no_data_of_a_member_is_in_the_answer(client, aid_page, partner):
    [helper] = add_helpers(
        1, phone="0341 000001", mobile="333 000002", display_name="AdaRider",
        first_name="Ada", last_name="Rossi", aid_notes="Van with a ramp", aid_radius_km=77,
    )  # fmt: skip

    text = ask(client, partner).content.decode()

    for value in (
        helper.username, helper.email, helper.phone, helper.mobile, "AdaRider", "Rossi",
        "ramp", "77", "45.6",
    ):  # fmt: skip
        assert value not in text


def test_an_area_cannot_be_asked_in_small_pieces(client, aid_page, partner):
    add_helpers(3)
    whole = ask(client, partner).json()

    for query in ("?area=Bergamo", "?lat=45.7&lng=9.68&radius=1", "?city=Seriate"):
        assert ask(client, partner, URL + query).json() == whole


def test_one_member_less_does_not_show_between_two_calls(client, aid_page, partner):
    [helper, *_others] = add_helpers(3)
    before = ask(client, partner)
    helper.delete()

    after = ask(client, partner)

    assert after.content == before.content
    assert after.headers.items() == before.headers.items()


def test_the_log_does_not_say_a_low_number(client, aid_page, partner, caplog):
    caplog.set_level(logging.DEBUG)
    add_helpers(2, "Lecco", LECCO)

    ask(client, partner)

    assert "Lecco" not in caplog.text


def test_a_partner_without_permission_reads_nothing(client, aid_page, partner):
    add_helpers(3)
    partner.share_our_helpers = False
    partner.save()

    answer = ask(client, partner)

    assert answer.status_code == 403
    assert "Bergamo" not in answer.content.decode()


@pytest.mark.parametrize("closed", ["draft", "private", "missing"])
def test_without_a_public_page_there_is_nothing_to_share(client, aid_page, partner, closed):
    add_helpers(3)
    if closed == "draft":
        aid_page.unpublish()
    elif closed == "private":
        PageViewRestriction.objects.create(page=aid_page, restriction_type="login")
    else:
        aid_page.delete()

    assert ask(client, partner).status_code == 403


def test_a_stranger_reads_nothing(client, aid_page):
    add_helpers(3)

    assert client.get(URL).status_code == 401


def test_the_cards_of_the_helpers_have_no_address(client, partner):
    cards = json.dumps({"helpers": [{"display_name": "Luca M."}]})

    for path, status in (("helpers/", 404), ("aid-areas/", 405)):
        response = client.post(
            f"/api/federation/{path}", cards, content_type="application/json", follow=True
        )
        assert response.status_code == status
