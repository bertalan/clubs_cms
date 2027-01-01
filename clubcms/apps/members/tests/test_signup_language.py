"""Who signs up gets the emails in the language of the page, without a visit to the profile."""

import pytest
from allauth.socialaccount.forms import SignupForm
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse
from django.utils.translation import override

from apps.notifications.services import get_email_language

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
    "is_adult": "on",
}


def sign_up(client, language, **data):
    with override(language):
        address = reverse("account_signup")
    return client.post(address, {**DATA, **data})


@pytest.mark.parametrize("language", list(dict(django_settings.LANGUAGES)))
def test_the_language_of_the_page_is_stored(client, language):
    assert sign_up(client, language).status_code == 302

    user = User.objects.get(username="grace")
    assert user.email_language == language
    assert get_email_language(user) == language
    assert user.adult_declared_on


def test_the_usual_language_of_the_club_does_not_change_it_later(client, settings):
    """It is stored for the default language too: the club may choose another one."""
    sign_up(client, django_settings.LANGUAGE_CODE)
    settings.MEMBER_EMAIL_LANGUAGE = "fr"

    assert get_email_language(User.objects.get()) == django_settings.LANGUAGE_CODE


def test_the_language_of_the_browser_does_not_count(client):
    """The page is the choice of the person, also on a computer in another language."""
    client.defaults["HTTP_ACCEPT_LANGUAGE"] = "fr"
    sign_up(client, "de")

    assert User.objects.get().email_language == "de"


def test_the_first_email_is_in_that_language(client):
    sign_up(client, "de")

    message = mail.outbox[0]
    assert message.to == ["grace@example.com"]
    assert "/de/" in message.body


def test_an_account_from_another_site_gets_it_too(rf):
    """After the login there allauth asks for the rest with a form of its own."""
    login = SocialLogin(
        user=User(email="grace@example.com"),
        account=SocialAccount(provider="any", uid="1"),
    )
    form = SignupForm(
        {"username": "grace", "email": "grace@example.com", "is_adult": "on"},
        sociallogin=login,
    )
    assert form.is_valid(), form.errors
    request = rf.post("/")
    request.session = {}

    with override("es"):
        form.save(request)

    assert User.objects.get(username="grace").email_language == "es"


def test_a_language_that_the_site_does_not_have_is_not_stored(rf):
    from apps.members.signup import AdultDeclarationForm

    user = User.objects.create(username="grace")
    with override("pt"):
        AdultDeclarationForm().signup(rf.post("/"), user)

    user.refresh_from_db()
    assert user.email_language == ""
    assert user.adult_declared_on


def test_the_accounts_already_there_keep_their_choice(client, user_factory):
    automatic = user_factory(username="ada", email_language="")
    chosen = user_factory(username="bruno", email_language="it")

    sign_up(client, "de")

    automatic.refresh_from_db()
    chosen.refresh_from_db()
    assert automatic.email_language == ""
    assert chosen.email_language == "it"


def test_a_login_from_another_page_does_not_change_it(client, user_factory):
    user = user_factory(username="ada", password=PASSWORD, email_language="it")
    with override("de"):
        address = reverse("account_login")

    client.post(address, {"login": "ada", "password": PASSWORD})

    user.refresh_from_db()
    assert user.email_language == "it"
