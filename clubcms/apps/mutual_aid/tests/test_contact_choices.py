"""Each helper chooses, on the own page, what the members of the club read about them."""

import json
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.factories import ClubUserFactory, ImageFactory
from apps.mutual_aid.areas import public_areas
from apps.mutual_aid.models import AidPrivacySettings
from apps.mutual_aid.tests.test_areas import BERGAMO, add_helpers
from apps.mutual_aid.tests.test_open_requests import availability_url, form_data
from apps.mutual_aid.tests.test_who_sees_helpers import (
    NEXT_YEAR,
    NOT_MEMBERS,
    addresses,
    aid_page,
)

__all__ = ["aid_page", "availability_url"]  # fixtures

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

WHATSAPP = "show_whatsapp_on_aid"
MOBILE = "show_mobile_on_aid"
SHOWN = {
    "show_phone_on_aid": "+39 035 111222",
    MOBILE: "+39 333 1234567",
    "show_email_on_aid": "ada@example.org",
    "show_photo_on_aid": "helper-detail__avatar",
    "show_bio_on_aid": "Speaks German",
    "show_exact_location": BERGAMO.split(",")[0],
}
EVERYTHING = [*SHOWN, WHATSAPP]
MISSING = "Your profile does not have it yet, so nothing is shown."


@pytest.fixture
def helper():
    [helper] = add_helpers(
        1,
        phone="+39 035 111222",
        mobile="+39 333 1234567",
        email="ada@example.org",
        aid_notes="Speaks German",
        photo=ImageFactory(),
    )
    return helper


def save(helper, url, choices=(), **changes):
    """The helper sends the whole form, with these choices on and the others off."""
    client = Client()
    client.force_login(helper)
    data = form_data(aid_notes=helper.aid_notes, aid_coordinates=BERGAMO)
    return client.post(url, data | dict.fromkeys(choices, "on") | changes)


def saved(helper):
    """The choices that are on."""
    row = AidPrivacySettings.objects.filter(user=helper).first()
    return {name for name in EVERYTHING if getattr(row, name, False)}


def read_by(viewer, page, helper):
    """What *viewer* finds about the helper, at every address of the page of roadside help."""
    client = Client()
    if viewer:
        client.force_login(viewer)
    texts = [client.get(url, follow=True).text for url in addresses(page, helper).values()]
    return {name for name, detail in SHOWN.items() if any(detail in text for text in texts)} | {
        WHATSAPP for text in texts if "wa.me/" in text
    }


def active_member():
    return ClubUserFactory(membership_expiry=NEXT_YEAR)


# ---------------------------------------------------------------------------
# Who reads what
# ---------------------------------------------------------------------------


def test_everything_is_off_until_the_helper_chooses(client, aid_page, availability_url, helper):
    client.force_login(helper)

    form = client.get(availability_url).context["contacts"]

    assert set(form.fields) == set(EVERYTHING)
    assert not any(form[name].value() for name in form.fields)
    assert read_by(active_member(), aid_page, helper) == set()

    assert save(helper, availability_url).status_code == 302
    assert saved(helper) == set()
    assert read_by(active_member(), aid_page, helper) == set()


@pytest.mark.parametrize("choice", SHOWN)
def test_a_choice_shows_only_its_own_detail(client, aid_page, availability_url, helper, choice):
    save(helper, availability_url, [choice])

    assert saved(helper) == {choice}
    assert read_by(active_member(), aid_page, helper) == {choice}
    client.force_login(helper)
    assert client.get(availability_url).context["contacts"][choice].value() is True

    save(helper, availability_url)
    assert read_by(active_member(), aid_page, helper) == set()


@pytest.mark.parametrize("choices, is_there", [([], False), (["show_photo_on_aid"], True)])
def test_the_data_of_the_map_follow_the_choice_of_the_photo(
    client, aid_page, availability_url, helper, choices, is_there
):
    save(helper, availability_url, choices)
    client.force_login(active_member())

    [shown] = client.get(f"{aid_page.url}api/helpers/").json()["helpers"]

    assert ("photo_url" in shown) is is_there


@pytest.mark.parametrize("fields", [None, *NOT_MEMBERS])
def test_who_is_not_an_active_member_never_reads_them(aid_page, availability_url, helper, fields):
    save(helper, availability_url, EVERYTHING, aid_from_everybody="on")
    viewer = fields and ClubUserFactory(**fields)

    assert read_by(viewer, aid_page, helper) == set()
    assert not [detail for detail in SHOWN.values() if detail in json.dumps(public_areas())]


def test_members_and_staff_read_what_is_on(aid_page, availability_url, helper):
    save(helper, availability_url, EVERYTHING)

    for viewer in (active_member(), ClubUserFactory(is_staff=True), helper):
        assert read_by(viewer, aid_page, helper) == set(EVERYTHING)


def test_who_stops_helping_keeps_the_choices_and_shows_nothing(aid_page, availability_url, helper):
    save(helper, availability_url, EVERYTHING)

    save(helper, availability_url, EVERYTHING, aid_available="")
    assert saved(helper) == set(EVERYTHING)
    assert read_by(active_member(), aid_page, helper) == set()

    save(helper, availability_url, EVERYTHING)
    assert read_by(active_member(), aid_page, helper) == set(EVERYTHING)

    helper.refresh_from_db()
    helper.membership_expiry = timezone.localdate() - timedelta(days=1)
    helper.save()
    assert read_by(active_member(), aid_page, helper) == set()


# ---------------------------------------------------------------------------
# Only the own choices
# ---------------------------------------------------------------------------


def test_nobody_changes_the_choices_of_another(client, availability_url, helper):
    [other] = add_helpers(1)
    row = AidPrivacySettings.objects.create(user=other)
    names = {"user": other.pk, "user_id": other.pk, "id": row.pk, "pk": row.pk}

    save(helper, f"{availability_url}?user={other.pk}&pk={row.pk}", [MOBILE], **names)

    assert saved(helper) == {MOBILE}
    assert saved(other) == set()

    answer = client.post(availability_url, form_data(**{MOBILE: "on"}, **names))
    assert answer.url.startswith(reverse("account_login"))
    assert saved(other) == set()


def test_in_the_django_admin_the_choices_can_only_be_read_or_deleted(admin_client, helper):
    row = AidPrivacySettings.objects.create(user=helper)
    address = "admin:mutual_aid_aidprivacysettings_{}".format
    change = reverse(address("change"), args=[row.pk])

    assert admin_client.get(reverse(address("changelist"))).status_code == 200
    page = BeautifulSoup(admin_client.get(change).content, "html.parser")
    assert "Show mobile number" in page.get_text()
    assert not page.select("[name^=show_]")
    answer = admin_client.post(change, {"user": helper.pk, MOBILE: "on"})
    assert answer.status_code == 403
    assert saved(helper) == set()

    assert admin_client.get(reverse(address("add"))).status_code == 403

    admin_client.post(reverse(address("delete"), args=[row.pk]), {"post": "yes"})
    assert not AidPrivacySettings.objects.exists()


def test_the_button_that_deletes_the_details_turns_them_off(availability_url, helper, switch):
    save(helper, availability_url, EVERYTHING)
    switch(mutual_aid_enabled=False)

    save(helper, availability_url)

    assert saved(helper) == set()


# ---------------------------------------------------------------------------
# A choice without effect says why
# ---------------------------------------------------------------------------


def page_of(client, helper, url):
    client.force_login(helper)
    return BeautifulSoup(client.get(url).content, "html.parser")


def description_of(soup, tag):
    return " ".join(soup.find(id=name).get_text() for name in tag["aria-describedby"].split())


def test_the_page_says_what_is_missing_in_the_profile(client, availability_url, helper):
    [empty] = add_helpers(1)

    def without_effect(member):
        soup = page_of(client, member, availability_url)
        boxes = {name: soup.find("input", {"name": name}) for name in EVERYTHING}
        return {name for name, box in boxes.items() if MISSING in description_of(soup, box)}

    assert without_effect(helper) == set()
    assert without_effect(empty) == {"show_phone_on_aid", MOBILE, "show_photo_on_aid"}


def test_the_choices_are_a_group_that_says_who_reads_them(client, availability_url, helper):
    soup = page_of(client, helper, availability_url)

    group = soup.find("input", {"name": MOBILE}).find_parent("fieldset")

    assert group.legend.get_text(strip=True)
    assert "Visitors and partner clubs never see it" in description_of(soup, group)
    for name in EVERYTHING:
        box = group.find("input", {"name": name, "type": "checkbox"})
        assert group.find("label", {"for": box["id"]}).get_text(strip=True)


def test_whatsapp_alone_is_refused_with_the_reason(availability_url, helper):
    answer = save(helper, availability_url, [WHATSAPP], aid_notes="Changed")

    soup = BeautifulSoup(answer.content, "html.parser")
    box = soup.find("input", {"name": WHATSAPP})
    assert box["aria-invalid"] == "true"
    assert "Show your mobile number too" in description_of(soup, box)
    assert soup.select(".alert-error[role=alert]")
    # Neither half of the page is saved
    helper.refresh_from_db()
    assert (saved(helper), helper.aid_notes) == (set(), "Speaks German")


def test_who_hides_the_mobile_is_not_stopped_by_whatsapp(aid_page, availability_url, helper):
    save(helper, availability_url, [MOBILE, WHATSAPP])

    assert save(helper, availability_url, [WHATSAPP]).status_code == 302

    assert read_by(active_member(), aid_page, helper) == set()


@pytest.mark.parametrize(
    "mobile, link",
    [
        ("+39 333 123-4567", "https://wa.me/393331234567"),
        ("0039 333 1234567", "https://wa.me/393331234567"),
        ("333 1234567", None),  # WhatsApp does not know the country
    ],
)
def test_the_whatsapp_button_has_a_number_that_works(client, aid_page, helper, mobile, link):
    helper.mobile = mobile
    helper.save()
    AidPrivacySettings.objects.create(user=helper, **dict.fromkeys([MOBILE, WHATSAPP], True))
    client.force_login(active_member())

    soup = BeautifulSoup(client.get(f"{aid_page.url}helper/{helper.pk}/").content, "html.parser")

    button = soup.select_one("a[href*='wa.me']")
    assert (button and button["href"]) == link
    assert mobile in soup.get_text()
