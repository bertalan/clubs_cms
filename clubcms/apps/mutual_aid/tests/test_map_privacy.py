"""
The helpers map must respect each helper's privacy choices.

Before 2026-10-26 the map listed a helper's notes even with "Show helper
notes" off (the JSON API already hid them), and computed names without
the viewer, ignoring "show real name to members".
"""

from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from wagtail.models import Page, Site

from apps.factories import FederatedClubFactory
from apps.mutual_aid.models import AidPrivacySettings, FederatedHelper, MutualAidPage
from apps.website.templatetags.website_tags import visible_name

User = get_user_model()


@pytest.fixture
def aid_page(all_functions_on):
    root = Page.objects.filter(depth=1).first() or Page.add_root(title="Root")
    home = Page.objects.filter(depth=2).first()
    if not home:
        home = Page(title="Test Home", slug="test-home")
        root.add_child(instance=home)
    Site.objects.update_or_create(
        hostname="localhost", defaults={"root_page": home, "is_default_site": True}
    )
    page = MutualAidPage(title="Mutual Aid", slug="mutual-aid-privacy")
    home.add_child(instance=page)
    page.save_revision().publish()
    return page


def _member(username, **kwargs):
    return User.objects.create_user(
        username=username, password="x", membership_expiry=date.today() + timedelta(days=365), **kwargs
    )


def test_map_hides_notes_unless_the_helper_allows_them(client, aid_page):
    hidden = _member("hidden", first_name="Ada", last_name="Bianchi", aid_available=True,
                     aid_location_city="Rome", aid_notes="SECRET-NOTE-A")
    shown = _member("shown", first_name="Bea", last_name="Neri", aid_available=True,
                    aid_location_city="Milan", aid_notes="PUBLIC-NOTE-B")
    AidPrivacySettings.objects.update_or_create(user=hidden, defaults={"show_bio_on_aid": False})
    AidPrivacySettings.objects.update_or_create(user=shown, defaults={"show_bio_on_aid": True})

    client.force_login(_member("viewer"))
    html = client.get(aid_page.url).content.decode()
    assert "SECRET-NOTE-A" not in html
    assert "PUBLIC-NOTE-B" in html


def test_map_shows_real_name_only_when_the_helper_allows_it(client, aid_page):
    _member("private", first_name="Carla", last_name="Verdi", display_name="RiderC",
            aid_available=True, aid_location_city="Rome", show_real_name_to_members=False)
    client.force_login(_member("viewer2"))
    html = client.get(aid_page.url).content.decode()
    assert "RiderC" in html
    assert "Verdi" not in html


@pytest.mark.django_db
def test_visible_name_filter_respects_viewer():
    author = _member("author", first_name="Dario", last_name="Rossi", display_name="DR",
                     show_real_name_to_members=False)
    assert visible_name(author, None) == "DR"
    assert visible_name(author, _member("member")) == "DR"
    staff = User.objects.create_user(username="staff", password="x", is_staff=True)
    assert "Rossi" in visible_name(author, staff)
    assert visible_name(None, staff) == ""


# ---------------------------------------------------------------------------
# Position: distance, order and radius must not reveal more than was shared
# ---------------------------------------------------------------------------

# Same area of about 10 km, almost 7 km apart.
HOME = "45.6612,9.6534"
SAME_AREA = "45.7421,9.7411"
STARTS = [(45.6612, 9.6534), (45.70, 9.70), (45.7421, 9.7411), (45.60, 9.60), (45.79, 9.70)]


def _found(client, aid_page, helper):
    """What the list says about *helper* from several starting points and radii."""
    answers = []
    for lat, lng in STARTS:
        for radius in (5, 8, 10, 15):
            response = client.get(aid_page.url, {"lat": lat, "lng": lng, "radius": radius})
            answers.append([
                (index, entry["distance_km"])
                for index, entry in enumerate(response.context["all_helpers"])
                if entry.get("pk") == helper.pk
            ])
    return answers


def _helper(username, coordinates, exact):
    helper = _member(username, aid_available=True, aid_location_city="Bergamo",
                     aid_coordinates=coordinates)
    AidPrivacySettings.objects.update_or_create(
        user=helper, defaults={"show_exact_location": exact})
    return helper


def _move(helper, coordinates):
    helper.aid_coordinates = coordinates
    helper.save()


def test_search_does_not_reveal_a_position_that_is_not_shared(client, aid_page):
    helper = _helper("coarse", HOME, exact=False)
    _helper("neighbour", "45.68,9.68", exact=True)  # the order must not tell either
    client.force_login(_member("viewer"))
    before = _found(client, aid_page, helper)
    _move(helper, SAME_AREA)
    assert _found(client, aid_page, helper) == before


def test_search_still_finds_a_helper_near_the_start(client, aid_page):
    for coordinates in (HOME, SAME_AREA):
        helper = _helper(f"near-{coordinates[:7]}", coordinates, exact=False)
        lat, lng = coordinates.split(",")
        client.force_login(_member(f"viewer-{coordinates[:7]}"))
        response = client.get(aid_page.url, {"lat": lat, "lng": lng, "radius": 5})
        assert helper.pk in [h.get("pk") for h in response.context["all_helpers"]]
        response = client.get(aid_page.url, {"lat": 45.0, "lng": 9.0, "radius": 25})
        assert helper.pk not in [h.get("pk") for h in response.context["all_helpers"]]


def test_shared_position_gives_the_exact_distance_to_active_members_only(client, aid_page):
    helper = _helper("exact", HOME, exact=True)
    client.force_login(_member("viewer"))
    before = _found(client, aid_page, helper)
    assert before[0] == [(0, 0.0)]
    _move(helper, SAME_AREA)
    assert _found(client, aid_page, helper) != before

    # Users who are not active members cannot see the map either.
    client.force_login(User.objects.create_user(username="guest", password="x"))
    before = _found(client, aid_page, helper)
    _move(helper, HOME)
    assert _found(client, aid_page, helper) == before


def test_partner_helper_position_is_coarse_for_inactive_users(client, aid_page):
    aid_page.enable_federation = True
    aid_page.save()
    helper = FederatedHelper.objects.create(
        source_club=FederatedClubFactory(), external_id="h1", display_name="Partner rider",
        city="Bergamo", latitude=45.6612, longitude=9.6534,
    )

    def distances():
        return [
            [h["distance_km"] for h in client.get(
                aid_page.url, {"lat": lat, "lng": lng, "radius": 10}
            ).context["all_helpers"]]
            for lat, lng in STARTS
        ]

    client.force_login(User.objects.create_user(username="guest", password="x"))
    before = distances()
    assert any(before)
    FederatedHelper.objects.filter(pk=helper.pk).update(latitude=45.7421, longitude=9.7411)
    assert distances() == before


def test_helpers_api_ignores_a_position_that_is_not_shared(client, aid_page):
    helper = _helper("coarse", HOME, exact=False)
    client.force_login(_member("viewer"))
    url = aid_page.url + aid_page.reverse_subpage("helpers_api")

    def answers():
        return [
            client.get(url, {"lat": lat, "lng": lng, "radius": 5}).json() for lat, lng in STARTS
        ]

    before = answers()
    assert "distance_km" not in before[0]["helpers"][0]
    assert "lat" not in before[0]["helpers"][0]
    _move(helper, SAME_AREA)
    assert answers() == before


@pytest.mark.parametrize("value", ["inf", "nan"])
def test_impossible_start_is_like_no_start(client, aid_page, value):
    helper = _helper("coarse", HOME, exact=True)
    client.force_login(_member("viewer"))
    params = {"lat": value, "lng": "9.1", "radius": 5}

    response = client.get(aid_page.url, params)
    assert response.status_code == 200
    assert not response.context["search_active"]
    assert [h["pk"] for h in response.context["all_helpers"]] == [helper.pk]

    response = client.get(aid_page.url + aid_page.reverse_subpage("helpers_api"), params)
    assert [h["id"] for h in response.json()["helpers"]] == [helper.pk]
