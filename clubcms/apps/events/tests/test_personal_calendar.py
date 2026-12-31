"""The address of a personal calendar, which a calendar app opens without a session."""

import hashlib
import hmac
import re
from html import unescape

import pytest
from django.test import Client
from django.urls import reverse
from wagtail.models import Page

from apps.events import views
from apps.factories import ClubUserFactory
from apps.members.models import MembersAreaPage

pytestmark = pytest.mark.django_db

BEFORE, OLDEST = "the key of before", "the key of long ago"


@pytest.fixture()
def member():
    return ClubUserFactory()


@pytest.fixture()
def answer(client, member):
    """The status of the answer to a token."""
    def answer(token, user=member):
        return client.get(
            reverse("events:my_events_ics"), {"uid": user.pk, "token": token}
        ).status_code

    return answer


def token_of(user, key):
    return hmac.new(key.encode(), str(user.pk).encode(), hashlib.sha256).hexdigest()[:32]


def test_the_address_works_with_the_key_in_use(answer, member, settings):
    assert views._generate_user_token(member) == token_of(member, settings.SECRET_KEY)
    assert answer(views._generate_user_token(member)) == 200


def test_the_address_still_works_after_a_new_key(answer, member, settings):
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = OLDEST, []
    oldest = views._generate_user_token(member)
    settings.SECRET_KEY = BEFORE
    before = views._generate_user_token(member)
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "the new key", [BEFORE, OLDEST]

    assert [answer(oldest), answer(before)] == [200, 200]
    # New addresses use only the new key.
    assert views._generate_user_token(member) == token_of(member, "the new key")
    assert answer(views._generate_user_token(member)) == 200


def test_a_key_that_is_not_in_the_list_any_more_opens_nothing(answer, member, settings):
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "the new key", [BEFORE]

    assert answer(token_of(member, OLDEST)) == 404
    assert answer(token_of(ClubUserFactory(), BEFORE)) == 404


def test_the_address_of_a_closed_account_does_not_work(answer, member):
    token = views._generate_user_token(member)
    assert answer(token) == 200

    member.is_active = False
    member.save()
    assert answer(token) == 404

    member.is_active = True
    member.save()
    assert answer(token) == 200


# ---------------------------------------------------------------------------
# The profile shows the address and replaces it
# ---------------------------------------------------------------------------


@pytest.fixture()
def profile_url():
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )
    return area.url + "profile/"


@pytest.fixture()
def shown(client, profile_url, member):
    """The address that the profile shows to its owner."""
    client.force_login(member)

    def shown():
        html = client.get(profile_url).text
        [field] = re.findall(r'<input[^>]*id="calendar-address"[^>]*>', html)
        assert "readonly" in field and 'for="calendar-address"' in html
        return unescape(re.search(r'value="([^"]+)"', field)[1])

    return shown


def opens(address):
    """What a calendar app gets, without a session."""
    return Client().get(address).status_code


def test_the_profile_shows_an_address_that_works(shown, member):
    address = shown()

    assert address.startswith("http://testserver/")
    assert f"uid={member.pk}&" in address
    assert opens(address) == 200


def test_a_new_address_closes_the_earlier_ones(client, shown, profile_url, member, settings):
    settings.SECRET_KEY_FALLBACKS = [BEFORE]
    other = ClubUserFactory()
    first = shown()
    older = first.replace(token_of(member, settings.SECRET_KEY), token_of(member, BEFORE))
    assert [opens(first), opens(older)] == [200, 200]

    page = client.post(f"{profile_url}calendar/", follow=True)

    assert "The earlier address does not work any more" in page.text
    second = shown()
    assert [opens(first), opens(older), opens(second)] == [404, 404, 200]

    client.post(f"{profile_url}calendar/")

    assert [opens(first), opens(second), opens(shown())] == [404, 404, 200]
    other.refresh_from_db()
    assert other.calendar_version == 0


def test_a_replaced_address_survives_a_new_key(client, shown, profile_url, settings):
    client.post(f"{profile_url}calendar/")
    address = shown()

    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "new", [settings.SECRET_KEY]

    assert opens(address) == 200


def test_only_the_owner_replaces_the_address_and_only_with_the_button(
    client, shown, profile_url, member
):
    address = shown()

    client.get(f"{profile_url}calendar/")
    visitor = Client().post(f"{profile_url}calendar/")
    client.force_login(ClubUserFactory())
    client.post(f"{profile_url}calendar/", {"uid": member.pk})

    assert visitor.status_code == 302 and "login" in visitor.url
    assert opens(address) == 200


@pytest.mark.parametrize("token", ["x", "é" * 32, "0" * 32])
def test_a_wrong_token_is_refused(answer, settings, token):
    settings.SECRET_KEY_FALLBACKS = [BEFORE]

    assert answer(token) == 404


def test_every_key_is_compared_in_constant_time(answer, member, settings, monkeypatch):
    """Also after the right one, so the time does not say which key is in use."""
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "the new key", [BEFORE, OLDEST]
    compared = []

    def spy(one, other, original=hmac.compare_digest):
        compared.append(other)
        return original(one, other)

    monkeypatch.setattr(views.hmac, "compare_digest", spy)

    assert answer(token_of(member, "the new key")) == 200
    assert len(compared) == 3
