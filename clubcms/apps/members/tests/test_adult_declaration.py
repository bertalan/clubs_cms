"""Who signs up declares to be an adult. The members already there are not blocked."""

import re
from datetime import date

import pytest
from allauth.account.models import EmailAddress
from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.forms import SignupForm
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.contrib.auth import get_user_model
from django.forms import modelform_factory
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db

User = get_user_model()

PASSWORD = "a-long-Password-81"
DATA = {
    "username": "grace",
    "email": "grace@example.com",
    "password1": PASSWORD,
    "password2": PASSWORD,
    "first_name": "Grace",
    "last_name": "Bianchi",
}


def box(html):
    return re.search(r'<input[^>]*name="is_adult"[^>]*>', html)[0]


def test_the_declaration_and_its_day_are_saved(client):
    client.post(reverse("account_signup"), {**DATA, "is_adult": "on"})

    user = User.objects.get(username="grace")
    assert user.adult_declared_on == timezone.localdate()
    assert user.first_name == "Grace"


def test_without_the_declaration_there_is_no_account(client):
    response = client.post(reverse("account_signup"), DATA)

    assert not User.objects.filter(username="grace").exists()
    assert list(response.context["form"].errors) == ["is_adult"]
    html = response.content.decode()
    assert 'aria-invalid="true"' in box(html)
    error_id = re.search(r'aria-describedby="([^"]+)"', box(html))[1]
    error = re.search(rf'<ul[^>]*id="{error_id}"[^>]*>(.*?)</ul>', html, re.S)[1]
    assert "To sign up you must be at least 18 years old and tick this box." in error


def test_the_box_is_the_last_field_and_starts_empty(client):
    response = client.get(reverse("account_signup"))

    assert list(response.context["form"].fields)[-1] == "is_adult"
    html = response.content.decode()
    assert "checked" not in box(html)
    assert "required" in box(html)
    label = re.search(r'<label for="id_is_adult">(.*?)</label>', html, re.S)[1]
    assert "I am at least 18 years old" in label
    assert "*" in label


def social_form(data, email="grace@example.com"):
    login = SocialLogin(
        user=User(email=email), account=SocialAccount(provider="any", uid="1")
    )
    return SignupForm(data, sociallogin=login)


def test_a_social_account_asks_for_the_same_declaration(rf, settings):
    form = social_form({"username": "grace", "email": "grace@example.com"})
    assert list(form.errors) == ["is_adult"]

    form = social_form(
        {"username": "grace", "email": "grace@example.com", "is_adult": "on"}
    )
    assert form.is_valid(), form.errors
    request = rf.post("/")
    request.session = {}
    form.save(request)

    user = User.objects.get(username="grace")
    assert user.adult_declared_on == timezone.localdate()


def test_a_social_account_never_skips_the_form(rf):
    login = SocialLogin(user=User(email="grace@example.com"))
    assert not get_adapter().is_auto_signup_allowed(rf.get("/"), login)


def test_a_member_without_declaration_is_not_blocked(client, user_factory):
    user = user_factory(username="old", email="old@example.com", password=PASSWORD)
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)

    response = client.post(
        reverse("account_login"), {"login": "old", "password": PASSWORD}
    )

    assert response.status_code == 302
    assert client.session["_auth_user_id"] == str(user.pk)
    assert user.adult_declared_on is None


@pytest.mark.parametrize(
    ("day", "text"),
    [
        (None, "No declaration"),
        (date(2026, 12, 30), "At least 18 years old, declared on Dec. 30, 2026"),
    ],
)
@pytest.mark.parametrize("view", ["clubusers:edit", "clubusers:inspect"])
def test_the_panel_shows_the_declaration(client, user_factory, view, day, text):
    member = user_factory(adult_declared_on=day)
    client.force_login(user_factory(is_staff=True, is_superuser=True))

    html = client.get(reverse(view, args=[member.pk])).content.decode()

    assert text in html
    assert 'name="adult_declared_on"' not in html


def test_no_form_can_set_the_declaration():
    assert "adult_declared_on" not in modelform_factory(User, fields="__all__").base_fields
