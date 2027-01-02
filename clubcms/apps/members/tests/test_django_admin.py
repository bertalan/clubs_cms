"""Only administrators enter the Django admin: one rule, for every page and every model."""

import pytest
from bs4 import BeautifulSoup
from django.contrib import admin
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.factories import ClubUserFactory
from apps.members.tests.test_two_step import admin_views

pytestmark = pytest.mark.django_db

HOME = "/django-admin/"
LOGIN = "/django-admin/login/"
PASSWORD = "right-password"
REASON = "Only administrators can open this page."


@pytest.fixture(autouse=True)
def no_second_step(settings):
    settings.STAFF_TWO_STEP = "optional"


def person(username, *permissions, **data):
    made = ClubUserFactory(username=username, **data)
    made.set_password(PASSWORD)
    made.save()
    made.user_permissions.set(permissions)
    return made


@pytest.fixture
def office(db):
    """Staff with every permission there is, and not an administrator."""
    return person("office", *Permission.objects.all(), is_staff=True)


@pytest.fixture
def boss(db):
    return person("boss", is_staff=True, is_superuser=True)


def log_in(client, username, **options):
    return client.post(
        f"{LOGIN}?next={HOME}", {"username": username, "password": PASSWORD}, **options
    )


def links(answer):
    page = BeautifulSoup(answer.content, "html.parser")
    return [link["href"] for link in page.select(".auth-card a")]


def test_no_page_opens_for_the_staff(client, office):
    client.force_login(office)
    addresses = [address for address in admin_views() if address.startswith(HOME)]
    for model in admin.site._registry:
        name = f"admin:{model._meta.app_label}_{model._meta.model_name}"
        addresses += [reverse(f"{name}_change", args=[1]), reverse(f"{name}_delete", args=[1])]
    assert len(addresses) > 50

    opened = [
        address
        for address in addresses
        if client.get(address).status_code != 403 or client.post(address).status_code != 403
    ]

    assert opened == []


@pytest.mark.parametrize("is_staff", [True, False])
def test_an_administrator_enters(client, is_staff):
    client.force_login(person("chief", is_staff=is_staff, is_superuser=True))

    assert client.get(HOME).status_code == 200
    assert client.get(reverse("admin:django_q_schedule_changelist")).status_code == 200


def test_the_refusal_says_why_and_leads_to_the_panel(client, office):
    client.force_login(office)

    answer = client.get(HOME)

    assert REASON in answer.text
    assert reverse("wagtailadmin_home") in links(answer)


@pytest.mark.parametrize("is_staff", [True, False])
def test_who_cannot_open_the_panel_has_no_link_to_it(client, is_staff):
    client.force_login(person("ada", is_staff=is_staff))

    answer = client.get(HOME)

    assert answer.status_code == 403 and REASON in answer.text
    assert reverse("wagtailadmin_home") not in links(answer)


# ---------------------------------------------------------------------------
# The login page
# ---------------------------------------------------------------------------


def test_who_is_not_logged_in_goes_to_the_login(client):
    answer = client.get(HOME, follow=True)

    assert answer.redirect_chain == [(f"{LOGIN}?next={HOME}", 302)]
    assert answer.status_code == 200 and 'name="password"' in answer.text


def test_staff_who_log_in_there_read_why_they_are_refused(client, office):
    answer = log_in(client, "office", follow=True)

    assert answer.redirect_chain == [(HOME, 302)]
    assert answer.status_code == 403 and REASON in answer.text


def test_the_login_does_not_send_back_who_is_refused(client, office, boss):
    """It would be a loop. From there they can log in with the account of an administrator."""
    client.force_login(office)

    answer = client.get(f"{LOGIN}?next={HOME}")
    assert answer.status_code == 200
    assert "not authorized to access this page" in answer.text

    answer = log_in(client, "boss", follow=True)
    assert answer.redirect_chain == [(HOME, 302)] and answer.status_code == 200


def test_an_administrator_made_in_the_panel_logs_in_there(client):
    """The panel does not set ``is_staff``."""
    person("chief", is_superuser=True)

    answer = log_in(client, "chief", follow=True)

    assert answer.redirect_chain == [(HOME, 302)] and answer.status_code == 200


@pytest.mark.parametrize(
    "data, permissions",
    [
        ({}, []),
        ({}, ["access_admin", "change_clubuser"]),
        ({"is_superuser": True, "is_active": False}, []),
        ({"is_superuser": True, "is_staff": True, "is_active": False}, []),
    ],
    ids=["member", "staff without the flag", "stopped", "stopped with the flag"],
)
def test_nobody_else_logs_in_there(client, data, permissions):
    person("ada", *Permission.objects.filter(codename__in=permissions), **data)

    answer = log_in(client, "ada")

    assert answer.status_code == 200 and answer.context["form"].errors
    assert "_auth_user_id" not in client.session


def test_an_administrator_needs_the_right_password(client):
    chief = person("chief", is_superuser=True)
    chief.set_password("another-password")
    chief.save()

    assert log_in(client, "chief").status_code == 200
    assert "_auth_user_id" not in client.session


def test_the_second_step_comes_first(client, office, settings):
    settings.STAFF_TWO_STEP = "required"
    client.force_login(office)

    assert client.get(HOME).url == reverse("mfa_index")


def test_the_second_step_comes_after_the_password_of_an_administrator(client, settings):
    settings.STAFF_TWO_STEP = "required"
    person("chief", is_superuser=True)

    assert log_in(client, "chief").url == reverse("mfa_index")
    assert client.get(HOME).url == reverse("mfa_index")
