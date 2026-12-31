"""A low number of members never leaves the site, whatever is asked and whenever."""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from apps.factories import ClubUserFactory
from apps.mutual_aid.areas import describe, public_areas

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

BERGAMO = "45.6983,9.6773"
SERIATE = "45.6847,9.7267"
LECCO = "45.8566,9.3977"


def add_helpers(number, city="Bergamo", position=BERGAMO, **fields):
    """Members who also accept the requests of people who are not members."""
    today = timezone.localdate()
    fields = {"membership_expiry": today + timedelta(days=30), "aid_open_since": today} | fields
    return [
        ClubUserFactory(
            aid_available=True, aid_location_city=city, aid_coordinates=position, **fields
        )
        for _ in range(number)
    ]


@pytest.fixture
def move_to_tomorrow(monkeypatch):
    def move():
        tomorrow = timezone.now() + timedelta(days=1)
        monkeypatch.setattr("django.utils.timezone.now", lambda: tomorrow)

    return move


@pytest.mark.parametrize("number, shown", [(1, None), (2, None), (3, 3), (4, 4)])
def test_the_number_is_there_only_from_three_up(number, shown):
    add_helpers(number)

    assert public_areas() == [{"area": "Bergamo" if shown else "", "members": shown}]


@pytest.mark.parametrize("text", ["Lecco", "Casa di Mario Rossi"])
def test_a_name_is_there_only_when_three_members_wrote_it(text):
    """The members are enough, but the word of one of them would be public."""
    add_helpers(2, "Seriate", SERIATE)
    add_helpers(2)
    add_helpers(1, text)

    assert public_areas() == [{"area": "", "members": 5}]


def test_without_helpers_there_is_no_area():
    ClubUserFactory(aid_location_city="Bergamo", aid_coordinates=BERGAMO)

    assert public_areas() == []


def test_one_and_two_members_give_the_same_answer(move_to_tomorrow):
    add_helpers(1)
    one = public_areas()
    add_helpers(1)
    move_to_tomorrow()

    assert public_areas() == one


def test_the_towns_near_each_other_are_one_area():
    add_helpers(3)
    add_helpers(1, "Seriate", SERIATE)
    add_helpers(1, "Lecco", LECCO)

    assert public_areas() == [
        {"area": "Bergamo", "members": 4},
        {"area": "", "members": None},
    ]


def test_a_member_who_moves_inside_the_area_changes_nothing(move_to_tomorrow):
    [helper, *_others] = add_helpers(3)
    before = public_areas()
    helper.aid_coordinates = SERIATE
    helper.save()
    move_to_tomorrow()

    assert public_areas() == before


def test_the_answer_changes_once_a_day(move_to_tomorrow):
    [helper, *_others] = add_helpers(3)
    before = public_areas()
    helper.aid_available = False
    helper.save()

    assert public_areas() == before
    move_to_tomorrow()
    assert public_areas() == [{"area": "", "members": None}]


def test_the_first_helper_does_not_wait_for_tomorrow():
    assert public_areas() == []
    add_helpers(1)

    assert public_areas() == [{"area": "", "members": None}]


def test_the_order_does_not_tell_which_area_is_small():
    add_helpers(1, "Pavia", "45.1847,9.1582")
    add_helpers(3, "Lecco", LECCO)
    add_helpers(5, "Pisa", "43.7228,10.4017")
    add_helpers(4)

    assert [area["area"] for area in public_areas()] == ["Bergamo", "Lecco", "Pisa", ""]


def test_a_town_without_a_position_joins_the_members_who_have_one():
    add_helpers(2)
    add_helpers(1, "bergamo ", "")

    assert public_areas() == [{"area": "Bergamo", "members": 3}]


def test_a_village_without_a_position_has_no_name_until_three_members_write_it(move_to_tomorrow):
    add_helpers(2, "Carenno", "")
    assert public_areas() == [{"area": "", "members": None}]
    add_helpers(1, "Carenno", "")
    move_to_tomorrow()

    assert public_areas() == [{"area": "Carenno", "members": 3}]


def test_the_public_list_has_only_names_and_numbers():
    add_helpers(3)
    add_helpers(1, "Lecco", LECCO)

    assert [set(area) for area in public_areas()] == [{"area", "members"}] * 2
    assert "Lecco" not in str(public_areas())


@pytest.mark.parametrize("text", ["Via Roma 12", "+39 0341 000000", "ada@example.com"])
def test_a_text_that_is_not_a_town_stays_on_the_site(text):
    add_helpers(3, text)

    assert public_areas() == [{"area": "", "members": 3}]


@pytest.mark.parametrize("fields", [{"aid_requests": False}, {"email": ""}, {"is_active": False}])
def test_who_cannot_receive_a_request_is_not_counted(fields):
    add_helpers(2)
    add_helpers(1, **fields)

    assert public_areas() == [{"area": "", "members": None}]


@pytest.mark.parametrize("fields", [
    {"membership_expiry": None},
    {"membership_expiry": date(2020, 1, 1)},
    {"card_status": "suspended"},
])  # fmt: skip
def test_only_a_valid_member_is_a_helper(fields):
    """Everybody can open an account, and could then read who asks for help."""
    add_helpers(3, **fields)

    assert public_areas() == []


def test_the_staff_can_help_without_a_membership():
    add_helpers(3, membership_expiry=None, is_staff=True)

    assert public_areas() == [{"area": "Bergamo", "members": 3}]


def test_the_sentences():
    assert describe("Bergamo", 3) == "3 members available in the Bergamo area"
    assert describe("Bergamo", None) == "Some members available in the Bergamo area"
    assert describe("", 3) == "3 members available in other areas"
    assert describe("", None) == "Some members available in other areas"
