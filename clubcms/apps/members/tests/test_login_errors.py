"""A login that is refused says why. Its errors belong to the form, not to a field."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

pytestmark = pytest.mark.django_db


def log_in(client, login, password="wrong"):
    return client.post(reverse("account_login"), {"login": login, "password": password})


def boxes(response):
    soup = BeautifulSoup(response.content, "html.parser")
    return soup.select(".auth-card .alert.alert-error")


@pytest.mark.parametrize("login", ["ada", "ada@example.com", "nobody"])
def test_a_wrong_password_has_a_message(client, user_factory, login):
    user_factory(username="ada", email="ada@example.com")

    [box] = boxes(log_in(client, login))

    assert "password you specified are not correct" in box.get_text()
    # Read out when the page opens, without JavaScript.
    assert box["role"] == "alert"
    assert box["tabindex"] == "-1"
    assert box.has_attr("autofocus")


def test_too_many_attempts_have_a_message(client, settings):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": "1/m/ip"}
    log_in(client, "nobody")

    [box] = boxes(log_in(client, "somebody"))

    assert "Too many failed login attempts" in box.get_text()


def test_without_an_error_there_is_no_box(client):
    assert boxes(client.get(reverse("account_login"))) == []
