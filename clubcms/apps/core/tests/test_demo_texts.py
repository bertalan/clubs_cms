"""A visitor cannot fill a demo site with long texts, or with many forms."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.core.demo import middleware

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def demo(settings, monkeypatch):
    settings.DEMO_SITE = True
    monkeypatch.setattr(middleware, "TEXT_MAX", 1000)
    monkeypatch.setattr(middleware, "RATE_LIMITS", {"demo_forms": "3/10m/ip"})
    return settings


@pytest.fixture()
def member(client, active_member):
    client.force_login(active_member)
    return client


def send(client, **kwargs):
    return client.post(reverse("demo_enter"), **kwargs)


def in_the_body(text):
    return {"data": f"text={text}", "content_type": "application/x-www-form-urlencoded"}


def in_json(text):
    return {"data": {"text": text}, "content_type": "application/json"}


def with_files(text):
    return {"data": {"text": text, "again": text}}


@pytest.mark.parametrize("form", [in_the_body, in_json, with_files])
def test_a_long_text_is_refused(member, form):
    assert send(member, **form("a" * 400)).status_code != 413

    answer = send(member, **form("a" * 1000))

    assert answer.status_code == 413
    assert "This text is too long. The limit is 1,000 characters." in answer.text


def test_many_forms_are_refused_for_one_address_only(member):
    for _ in range(3):
        assert send(member).status_code != 429

    answer = send(member)

    assert answer.status_code == 429
    assert "You sent many forms in a short time." in answer.text
    assert member.get("/", follow=True).status_code == 200
    assert send(member, REMOTE_ADDR="192.0.2.7").status_code != 429


def test_the_limits_are_not_for_superusers(client):
    client.force_login(get_user_model().objects.create_superuser("root", "root@example.org", "x"))

    for _ in range(5):
        assert send(client, **in_the_body("a" * 2000)).status_code not in (413, 429)


def test_other_sites_have_no_such_limits(settings, member):
    settings.DEMO_SITE = False

    for _ in range(5):
        assert send(member, **in_the_body("a" * 2000)).status_code not in (413, 429)
