"""What two clubs tell each other about roadside help: areas and numbers, never a person."""

import io
import json
import logging
from urllib.error import HTTPError

import pytest
from wagtail.models import Page, PageViewRestriction

from apps.factories import FederatedClubFactory
from apps.federation.api.security import build_signed_request
from apps.federation.models import FederatedClub
from apps.federation.sync.tasks import sync_aid_areas, sync_all_clubs
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_areas import LECCO, add_helpers

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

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
        "areas": [{"area": "Bergamo", "members": 3}, {"area": "", "members": None}]
    }


def test_no_data_of_a_member_is_in_the_answer(client, aid_page, partner):
    [helper] = add_helpers(
        1, phone="0341 000001", mobile="333 000002", display_name="AdaRider",
        first_name="Ada", last_name="Rossi", aid_notes="Van with a ramp", aid_radius_km=77,
    )  # fmt: skip

    text = ask(client, partner).content.decode()

    for value in (
        helper.username, helper.email, helper.phone, helper.mobile, "AdaRider", "Rossi",
        "ramp", "77", "45.6", "Bergamo",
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


@pytest.mark.parametrize(
    "function, status", [("federation_enabled", 404), ("mutual_aid_enabled", 403)]
)
def test_nothing_leaves_the_site_when_a_function_is_off(
    client, aid_page, partner, switch, function, status
):
    add_helpers(3)
    switch(**{function: False})

    signed = build_signed_request(
        f"http://testserver{URL}", partner.inbound_key, partner.inbound_secret
    )
    answer = client.get(URL, headers=dict(signed.header_items()), follow=True)

    assert answer.status_code == status
    assert "Bergamo" not in answer.content.decode()


# ---------------------------------------------------------------------------
# The site that shows what a partner answers
# ---------------------------------------------------------------------------


@pytest.fixture
def answers(monkeypatch):
    """Sets what the partner answers to our request about roadside help."""

    def use(answer):
        def urlopen(request, timeout):
            assert request.full_url == "https://partner.example/api/federation/aid-areas/"
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

        monkeypatch.setattr("urllib.request.urlopen", urlopen)

    return use


GOOD = {
    "url": "https://partner.example/en/aid/",
    "areas": [{"area": "Bergamo", "members": 3}, {"area": "Lecco", "members": None}],
}


def test_a_visitor_reads_the_areas_and_opens_the_site_of_the_partner(
    client, aid_page, partner, answers, active_member
):
    answers(GOOD)
    sync_aid_areas(partner)
    client.force_login(active_member)

    html = client.get(aid_page.url).content.decode()

    assert "3 members available in the Bergamo area" in html
    assert "Some members available in the Lecco area" in html
    assert 'href="https://partner.example/en/aid/"' in html
    assert f"Ask for help on the site of {partner.name}" in html


@pytest.mark.parametrize("change", [{"is_active": False}, {"is_approved": False}])
def test_a_partner_that_is_off_is_not_shown(
    client, aid_page, partner, answers, active_member, change
):
    answers(GOOD)
    sync_aid_areas(partner)
    FederatedClub.objects.update(**change)
    client.force_login(active_member)

    assert "Bergamo" not in client.get(aid_page.url).content.decode()


def test_without_the_exchange_the_page_shows_only_our_helpers(
    client, aid_page, partner, answers, active_member, switch
):
    answers(GOOD)
    sync_aid_areas(partner)
    client.force_login(active_member)
    ask_page = aid_page.url + aid_page.reverse_subpage("ask_for_help")
    for url in (aid_page.url, ask_page):
        assert "3 members available in the Bergamo area" in client.get(url).content.decode()

    switch(federation_enabled=False)

    for url in (aid_page.url, ask_page):
        response = client.get(url)
        assert response.status_code == 200
        assert "3 members available" not in response.content.decode()


def test_a_club_without_roadside_help_keeps_no_area(aid_page, partner, answers, switch):
    answers(GOOD)
    sync_aid_areas(partner)
    partner.refresh_from_db()
    assert partner.aid_areas

    switch(mutual_aid_enabled=False)
    sync_aid_areas(partner)

    partner.refresh_from_db()
    assert partner.aid_areas == []
    assert partner.aid_url == ""


def test_the_cards_that_an_old_site_still_sends_are_not_read(aid_page, partner, answers):
    answers(
        {
            "helpers": [{"display_name": "Luca M.", "city": "Lecco"}],
            "areas": [
                {"area": "Lecco", "members": 1, "names": ["Luca M."]},
                {"area": "Luca M. 333 000002", "members": 5},
            ],
        }
    )

    sync_aid_areas(partner)

    partner.refresh_from_db()
    assert partner.aid_areas == [{"area": "Lecco", "members": None}]
    assert partner.aid_url == ""


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)", "https://other.example/aid/", None, "http://[partner",
        "https://partner.example/aid\x00/",
    ],
)  # fmt: skip
def test_the_button_opens_only_the_site_of_the_partner(aid_page, partner, answers, url):
    answers(GOOD | {"url": url})

    sync_aid_areas(partner)

    partner.refresh_from_db()
    assert partner.aid_url == ""


@pytest.mark.parametrize(
    "answer",
    [
        HTTPError("https://partner.example", 404, "Not Found", {}, None),
        HTTPError("https://partner.example", 403, "Forbidden", {}, None),
        TimeoutError(),
        b"<html>",
        [],
        {"helpers": [{"display_name": "Luca M."}]},
        {"areas": [None]},
        {"areas": "all"},
    ],
)
def test_without_a_good_answer_nothing_stays(aid_page, partner, answers, answer):
    answers(GOOD)
    sync_aid_areas(partner)
    answers(answer)

    sync_aid_areas(partner)

    partner.refresh_from_db()
    assert (partner.aid_areas, partner.aid_url, partner.last_error) == ([], "", "")


def test_a_site_that_does_not_show_partners_asks_nothing(aid_page, partner, monkeypatch):
    aid_page.enable_federation = False
    aid_page.save()
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: pytest.fail())

    sync_aid_areas(partner)


@pytest.mark.parametrize("name", ["Lec\x00co", "Lecco\u202e", "Lec\u200bco", "Lecco\ud800"])
def test_a_name_with_hidden_characters_is_not_read(aid_page, partner, answers, name):
    answers({"areas": [{"area": name, "members": 3}, {"area": "Pisa", "members": 3}]})

    sync_aid_areas(partner)

    partner.refresh_from_db()
    assert partner.aid_areas == [{"area": "Pisa", "members": 3}]


def test_one_partner_that_fails_does_not_stop_the_others(monkeypatch, caplog, run_jobs):
    first, second = FederatedClubFactory.create_batch(
        2, outbound_key="pk_theirs", outbound_secret="sk_theirs"
    )
    asked = []

    def fail(club):
        asked.append(club)
        raise ValueError("Luca M. 333 000002")

    monkeypatch.setattr("apps.federation.sync.tasks.sync_club_events", lambda pk: None)
    monkeypatch.setattr("apps.federation.sync.tasks.sync_aid_areas", fail)

    sync_all_clubs()
    run_jobs()

    assert set(asked) == {first, second}
    assert first.short_code in caplog.text and second.short_code in caplog.text
    assert "Luca" not in caplog.text


def test_the_hourly_job_skips_a_club_whose_key_is_missing(
    partner, monkeypatch, caplog, run_jobs
):
    no_key = FederatedClubFactory(outbound_secret="sk_theirs")
    no_secret = FederatedClubFactory(outbound_key="pk_theirs")
    asked = []
    monkeypatch.setattr("apps.federation.sync.tasks.sync_club_events", asked.append)
    monkeypatch.setattr("apps.federation.sync.tasks.sync_aid_areas", lambda club: None)

    sync_all_clubs()
    run_jobs()

    assert asked == [str(partner.pk)]
    assert no_key.short_code not in caplog.text
    assert no_secret.short_code not in caplog.text


def test_the_hourly_job_reads_the_areas(aid_page, partner, monkeypatch, run_jobs):
    asked = []
    monkeypatch.setattr("apps.federation.sync.tasks.sync_club_events", lambda pk: 1 / 0)
    monkeypatch.setattr("apps.federation.sync.tasks.sync_aid_areas", asked.append)

    sync_all_clubs()
    run_jobs()

    assert asked == [partner]


def test_the_cards_of_the_helpers_have_no_address(client, partner):
    cards = json.dumps({"helpers": [{"display_name": "Luca M."}]})

    for path, status in (("helpers/", 404), ("aid-areas/", 405)):
        response = client.post(
            f"/api/federation/{path}", cards, content_type="application/json", follow=True
        )
        assert response.status_code == status
