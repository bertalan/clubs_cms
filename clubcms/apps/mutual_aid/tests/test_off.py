"""A club without roadside help: no page, no form, no menu item."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse
from wagtail.models import Page, Site

from apps.factories import ClubUserFactory
from apps.members.forms import NotificationPreferencesForm
from apps.members.models import MembersAreaPage
from apps.mutual_aid.models import AidPrivacySettings, AidRequest, MutualAidPage

pytestmark = pytest.mark.django_db


@pytest.fixture
def home():
    Site.clear_site_root_paths_cache()
    return Page.objects.get(depth=2)


def test_every_address_of_the_page_is_closed(client, home):
    page = home.add_child(instance=MutualAidPage(title="Help", slug="help"))
    helper = ClubUserFactory(aid_available=True)
    client.force_login(ClubUserFactory())

    for path in ("", f"helper/{helper.pk}/", "api/helpers/", "ask/"):
        assert client.get(page.url + path).status_code == 404, path
    for path in (f"helper/{helper.pk}/contact/", "ask/"):
        assert client.post(page.url + path, {"message": "Help"}).status_code == 404, path
    assert not AidRequest.objects.exists()


def test_a_member_cannot_offer_help(client, home, switch):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    member = ClubUserFactory()
    client.force_login(member)
    url = area.url + "aid/"

    assert client.get(url).status_code == 404
    assert client.post(url, {"aid_available": "on", "aid_radius_km": 10}).status_code == 404
    member.refresh_from_db()
    assert not member.aid_available
    assert url not in client.get(area.url + "privacy/").content.decode()

    switch(mutual_aid_enabled=True)

    assert client.get(url).status_code == 200
    assert url in client.get(area.url + "privacy/").content.decode()


@pytest.mark.parametrize(
    "saved",
    [
        {"aid_available": True},
        {"aid_location_city": "Bergamo"},
        {"aid_coordinates": "45.69,9.67"},
        {"aid_notes": "Van with a ramp"},
    ],
)
def test_a_member_sees_and_clears_what_is_saved(client, home, saved):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    member = ClubUserFactory(aid_radius_km=40, **saved)
    other = ClubUserFactory(aid_available=True, aid_notes="Tools")
    client.force_login(member)
    url = area.url + "aid/"
    assert url in client.get(area.url + "privacy/").content.decode()

    html = client.get(url).content.decode()

    assert "Roadside assistance is switched off on this site" in html
    for value in saved.values():
        assert value is True or value in html
    assert "csrfmiddlewaretoken" in html
    assert "aid_radius_km" not in html  # nothing to fill in

    # Whatever the browser sends, it can only clear.
    response = client.post(url, {"aid_available": "on", "aid_notes": "New"}, follow=True)

    assert response.status_code == 200
    assert "deleted" in response.content.decode()
    member.refresh_from_db()
    assert not member.aid_available
    assert (member.aid_location_city, member.aid_coordinates, member.aid_notes) == ("", "", "")
    assert member.aid_radius_km == 25
    assert client.get(url).status_code == 404
    other.refresh_from_db()
    assert other.aid_available and other.aid_notes == "Tools"


@pytest.mark.parametrize("choice", ["show_mobile_on_aid", "show_hours_on_aid", None])
def test_the_contact_choices_alone_can_be_deleted(client, home, choice):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    member = ClubUserFactory()
    # Opening the page is enough to make the row: without a choice it says nothing.
    AidPrivacySettings.objects.create(user=member, **({choice: True} if choice else {}))
    client.force_login(member)
    url = area.url + "aid/"

    assert (url in client.get(area.url + "privacy/").text) is bool(choice)
    page = client.get(url)

    assert page.status_code == (200 if choice else 404)
    if choice:
        soup = BeautifulSoup(page.content, "html.parser")
        shown = [dt.get_text(strip=True) for dt in soup.select("dt")]
        assert str(AidPrivacySettings._meta.get_field(choice).verbose_name) in shown
        client.post(url)
        assert not AidPrivacySettings.objects.filter(user=member).exists()
        assert client.get(url).status_code == 404


def test_a_radius_alone_can_be_deleted(client, home):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    client.force_login(ClubUserFactory(aid_radius_km=40))

    assert client.get(area.url + "aid/").status_code == 200


def test_a_visitor_finds_no_page_of_the_availability(client, home):
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    ClubUserFactory(aid_available=True)

    assert client.get(area.url + "aid/").status_code == 404


def test_the_notification_settings_do_not_ask(switch):
    member = ClubUserFactory()
    assert "aid_requests" not in NotificationPreferencesForm(instance=member).fields

    switch(mutual_aid_enabled=True)

    assert "aid_requests" in NotificationPreferencesForm(instance=member).fields


def test_the_panel_has_no_menu_item(admin_menu_urls, switch):
    url = reverse(AidRequest.snippet_viewset.get_url_name("list"))
    assert url not in admin_menu_urls()

    switch(mutual_aid_enabled=True)

    assert url in admin_menu_urls()
