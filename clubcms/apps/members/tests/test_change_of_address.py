"""The addresses of an account change only after the password, like the other sensitive steps."""

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth.models import Permission
from django.urls import reverse
from wagtail.models import Page

from apps.factories import ClubUserFactory
from apps.members.models import DeletionRequest, MembersAreaPage

pytestmark = pytest.mark.django_db

PASSWORD = "a-long-Password-81"
NEW = "new@example.net"


@pytest.fixture
def area():
    return Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )


@pytest.fixture
def ada():
    user = ClubUserFactory(username="ada", email="ada@example.org")
    user.set_password(PASSWORD)
    user.save()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


@pytest.fixture
def open_session(client, ada):
    """Somebody is at the computer of Ada, without the password."""
    client.force_login(ada)
    return client


def addresses(member):
    return set(EmailAddress.objects.filter(user=member).values_list("email", flat=True))


def wants_the_password(answer):
    return answer.status_code == 302 and answer.url.startswith(reverse("account_reauthenticate"))


@pytest.mark.parametrize("action", ["action_add", "action_primary", "action_remove"])
def test_every_change_asks_for_the_password(open_session, ada, action):
    other = EmailAddress.objects.create(user=ada, email="second@example.org", verified=True)
    before = list(EmailAddress.objects.values("email", "primary").order_by("pk"))

    email = NEW if action == "action_add" else other.email
    answer = open_session.post(reverse("account_email"), {"email": email, action: ""})

    assert wants_the_password(answer)
    assert list(EmailAddress.objects.values("email", "primary").order_by("pk")) == before


def test_after_the_password_the_new_address_gets_its_email(open_session, ada, mailoutbox):
    asked = open_session.post(reverse("account_email"), {"email": NEW, "action_add": ""})

    answer = open_session.post(asked.url, {"password": PASSWORD}, follow=True)

    # Nothing has to be typed twice.
    assert answer.redirect_chain[-1][0] == reverse("account_email")
    assert addresses(ada) == {"ada@example.org", NEW}
    [message] = mailoutbox
    assert message.to == [NEW]


def give_access_to_the_admin(member):
    member.is_staff = True
    member.save()
    member.user_permissions.add(Permission.objects.get(codename="access_admin"))


def save_in_the_admin(client, email):
    """The page where staff change their own name."""
    url = reverse("wagtailadmin_account")
    panels = sum(client.get(url).context["panels_by_tab"].values(), [])
    fields = {
        field.html_name: field.value()
        for panel in panels
        for field in panel.get_form()
        if field.value()
    }
    names = {"name_email-first_name": "Augusta", "name_email-last_name": "Rossi"}
    return client.post(url, {**fields, **names, "name_email-email": email})


def test_the_admin_has_no_second_way(client, ada, settings):
    settings.STAFF_TWO_STEP = "optional"
    give_access_to_the_admin(ada)
    client.force_login(ada)

    save_in_the_admin(client, NEW)

    ada.refresh_from_db()
    assert (ada.first_name, ada.email) == ("Augusta", "ada@example.org")


@pytest.mark.parametrize("page", ["data/download/", "data/deletion/"])
def test_an_open_session_is_not_enough_for_the_data(open_session, area, page):
    assert wants_the_password(open_session.post(area.url + page))
    assert not DeletionRequest.objects.exists()
