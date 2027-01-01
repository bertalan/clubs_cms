"""The account pages that come from allauth have the card and the fields of the login page."""

import json
import re

import pytest
from allauth.account.forms import default_token_generator
from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.account.utils import user_pk_to_url_str
from bs4 import BeautifulSoup
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import override

from apps.factories import ClubUserFactory

pytestmark = pytest.mark.django_db

PASSWORD = "right-password"
# Without a login
OPEN = [
    "account_login",
    "account_signup",
    "account_reset_password",
    "account_reset_password_done",
    "account_reset_password_from_key_done",
    "account_email_verification_sent",
    "account_inactive",
    "socialaccount_login_cancelled",
    "socialaccount_login_error",
]
# Of who is logged in
OWN = [
    "account_change_password",
    "account_email",
    "account_logout",
    "account_reauthenticate",
    "account_request_reauthentication_code",
    "mfa_index",
    "socialaccount_connections",
]


@pytest.fixture
def member():
    user = ClubUserFactory(username="mario", email="mario@example.com")
    user.set_password(PASSWORD)
    user.save()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def card_of(response):
    """The card of the page, after a look at everything that a theme must draw in it."""
    page = BeautifulSoup(response.content, "html.parser")
    main = page.select_one("main")
    cards = main.select(".auth-container > .auth-card")
    assert len(cards) == 1
    card = cards[0]
    assert card.h1
    assert len(main.select("h1")) == 1
    for field in main.select("input:not([type=hidden]), select, textarea"):
        assert field.find_parent(class_="auth-card"), field
        assert field.find_parent(class_="form-group"), field
        assert card.select(f'label[for="{field["id"]}"]'), field
    for button in main.select("button:not(.field-help-btn, .field-help-modal__close)"):
        assert "btn" in button["class"], button
    return card


@pytest.mark.parametrize("name", OPEN)
def test_a_page_without_login(client, name):
    card_of(client.get(reverse(name)))


@pytest.mark.parametrize("name", OWN)
def test_a_page_of_the_member(client, member, name):
    client.force_login(member)

    response = client.get(reverse(name))

    assert response.status_code == 200
    card_of(response)


def test_the_first_password_of_who_has_none(client, member, mailoutbox):
    """Without a password to ask for, the site sends a code to the address of the account."""
    member.set_unusable_password()
    member.save()
    client.force_login(member)

    asked = client.get(reverse("account_set_password"), follow=True)
    assert member.email in card_of(asked).text
    sent = client.post(asked.redirect_chain[-1][0], {"recipient": member.email}, follow=True)
    card_of(sent)
    code = re.search(r"^[A-Z0-9-]{6,}$", mailoutbox[0].body, re.MULTILINE)[0]
    answer = client.post(sent.redirect_chain[-1][0], {"code": code}, follow=True)

    assert len(card_of(answer).select("input[type=password]")) == 2


def test_the_link_that_confirms_an_address(client, member):
    address = EmailAddress.objects.create(user=member, email="new@example.com")
    url = reverse("account_confirm_email", args=[EmailConfirmationHMAC(address).key])

    card = card_of(client.get(url))

    assert "new@example.com" in card.text
    assert card.select("form[method=post] button.btn-primary")
    card_of(client.get(reverse("account_confirm_email", args=["wrong"])))


def test_the_link_that_resets_a_password(client, member):
    key = default_token_generator.make_token(member)
    url = reverse(
        "account_reset_password_from_key",
        kwargs={"uidb36": user_pk_to_url_str(member), "key": key},
    )

    card = card_of(client.get(url, follow=True))

    assert len(card.select("input[type=password]")) == 2
    wrong = reverse(
        "account_reset_password_from_key", kwargs={"uidb36": "zz", "key": "x"}
    )
    card_of(client.get(wrong))


def test_the_addresses_say_which_is_which(client, member):
    EmailAddress.objects.create(user=member, email="new@example.com", verified=False)
    client.force_login(member)

    card = card_of(client.get(reverse("account_email")))

    main, new = (radio.parent for radio in card.select("input[type=radio]"))
    assert [badge.text.strip() for badge in main.select(".badge")] == ["Verified", "Primary"]
    assert [badge.text.strip() for badge in new.select(".badge")] == ["Unverified"]


def test_an_address_is_removed_only_after_a_question(client, member):
    client.force_login(member)
    with override("it"):
        address = reverse("account_email")

    page = BeautifulSoup(client.get(address).content, "html.parser")

    scripts = [script.get("src", "") for script in page.select("script")]
    assert [name for name in scripts if "/account/js/" in name] == [
        static("account/js/account.js"), static("account/js/onload.js"),
    ]
    [words] = page.select("script[data-allauth-onload]")
    question = json.loads(words.string)["i18n"]["confirmDelete"]
    assert question == "Sei sicuro di voler rimuovere l'indirizzo email selezionato?"
    # The script looks for the button by its name.
    assert len(page.select("button[name=action_remove]")) == 1


def test_no_title_without_anything_below_it(client, member):
    """No service such as Google is installed, so there is nothing to connect."""
    client.force_login(member)

    card = card_of(client.get(reverse("socialaccount_connections")))

    assert "You currently have no third-party accounts" in card.text
    assert not card.select("h2")


@pytest.mark.parametrize("password", ["short", "1234567890123", "password1234", "mario-rossi-1"])
def test_every_refusal_of_a_password_is_translated(client, password):
    """Django changed some sentences and its Italian catalogue has the old ones."""
    with override("it"):
        address = reverse("account_signup")
    data = {"username": "mario-rossi", "password1": password, "password2": password}

    form = card_of(client.post(address, data)).select_one("form")

    refusals = [error.get_text(strip=True) for error in form.select("#id_password1_error li")]
    assert refusals
    assert not [text for text in refusals if "password is" in text or "must contain" in text]


def test_a_wrong_password_is_tied_to_its_field(client, member):
    client.force_login(member)

    response = client.post(
        reverse("account_change_password"),
        {"oldpassword": "wrong", "password1": "x", "password2": "x"},
    )

    card = card_of(response)
    field = card.select_one("#id_oldpassword")
    assert field["aria-invalid"] == "true"
    assert card.select_one("#id_oldpassword_error").text.strip()
    assert "id_oldpassword_error" in field["aria-describedby"]
    # The rules for the new password stay on the page.
    assert card.select("#id_password1_helptext li")
    summary = card.select_one("[role=alert][autofocus]")
    assert {link["href"] for link in summary.select("a")} >= {"#id_oldpassword", "#id_password1"}


def test_the_mistakes_of_a_sign_up_are_at_the_top(client):
    response = client.post(reverse("account_signup"), {"email": "wrong", "username": "mario"})

    card = card_of(response)
    form = card.select_one("form")
    summary = form.select_one('[role=alert][autofocus][tabindex="-1"]')
    # Before the first field
    assert not summary.find_all_previous("input", attrs={"id": True})
    wrong = [link["href"].removeprefix("#") for link in summary.select("a")]
    assert {"id_email", "id_password1", "id_first_name", "id_is_adult"} <= set(wrong)
    assert "id_username" not in wrong
    for name in wrong:
        field = form.select_one(f"#{name}")
        assert field["aria-invalid"] == "true"
        assert f"{name}_error" in field["aria-describedby"].split()
        assert form.select_one(f"#{name}_error").text.strip()


def test_the_rules_for_the_password_belong_to_the_field(client):
    """A list closes a paragraph: the browser then leaves the help of the field empty."""
    form = card_of(client.get(reverse("account_signup"))).select_one("form")

    help_text = form.find(id="id_password1_helptext")
    assert form.select_one("#id_password1")["aria-describedby"] == help_text["id"]
    assert len(help_text.select("ul > li")) == 4
    assert not form.select("p ul, p div")
    # The window of the "?" copies the text from there, instead of showing the tags.
    button = help_text.find_parent(class_="form-group").select_one(".field-help-btn")
    assert button["data-help"] == help_text["id"]


def test_the_texts_after_a_reset_are_paragraphs_with_space(client):
    """The card takes the space away from its paragraphs: they looked like one text."""
    card = card_of(client.get(reverse("account_reset_password_done")))

    assert len(card.select(".flow > p")) == 3


def test_a_sign_up_without_mistakes_has_no_box(client):
    assert not card_of(client.get(reverse("account_signup"))).select("[role=alert]")
