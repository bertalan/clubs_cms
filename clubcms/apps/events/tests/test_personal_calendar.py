"""The address of a personal calendar, which a calendar app opens without a session."""

import hashlib
import hmac

import pytest
from django.urls import reverse

from apps.events import views
from apps.factories import ClubUserFactory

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
