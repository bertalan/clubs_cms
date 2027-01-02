"""
Partner club admin page: page guide, read-only system fields, the
credential we issue (shown once, regenerated), the partner's credential
(pasted), connection test and scheduled sync.
"""

import io
import json
import urllib.error
from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser, Permission
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.urls import NoReverseMatch, reverse
from django.utils.html import escape

from apps.factories import ClubUserFactory
from apps.federation import views_admin
from apps.federation.models import FederatedClub

ADD_URL_NAME = "wagtailsnippets_federation_federatedclub:add"
EDIT_URL_NAME = "wagtailsnippets_federation_federatedclub:edit"


@pytest.fixture
def admin_client(db, django_user_model):
    user = django_user_model.objects.create_superuser("guide_admin", "g@example.com", "x")
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def club(all_functions_on):
    return FederatedClub.objects.create(
        name="Partner", short_code="PARTNER", base_url="https://partner.example",
        outbound_key="pk_partner", outbound_secret="sk_partner",
        is_active=True, is_approved=True, last_error="old error",
    )


def test_add_page_shows_guide_and_no_tooltip(admin_client):
    html = admin_client.get(reverse(ADD_URL_NAME)).content.decode()
    assert "data-admin-guide-open" in html
    assert "<dialog" in html
    assert "admin_field_help" not in html


def test_system_fields_are_read_only(admin_client, club):
    html = admin_client.get(reverse(EDIT_URL_NAME, args=[club.pk])).content.decode()
    for field in ("last_sync", "last_error", "created_at", "created_by", "inbound_key", "inbound_secret"):
        assert f'name="{field}"' not in html, field
    assert "old error" in html  # still visible, as read-only output
    for field in ("outbound_key", "outbound_secret", "short_code", "base_url"):
        assert f'name="{field}"' in html, field
    assert 'type="password" name="outbound_secret"' in html


def test_edit_page_shows_the_key_we_issued_and_the_end_of_the_secret(admin_client, club):
    html = admin_client.get(reverse(EDIT_URL_NAME, args=[club.pk])).text
    assert club.inbound_key in html
    assert club.inbound_secret not in html
    assert f"ends with {escape(club.inbound_secret[-4:])}." in html
    assert reverse("federation_regenerate_inbound", args=[club.pk]) in html


@pytest.mark.parametrize("address", [EDIT_URL_NAME, "admin:federation_federatedclub_change"])
def test_no_page_sends_the_secret_of_the_partner_back(admin_client, club, address):
    FederatedClub.objects.update(outbound_secret="sk_partner-long-enough-wxyz")

    html = admin_client.get(reverse(address, args=[club.pk])).text

    assert 'name="outbound_secret"' in html
    assert "sk_partner-long" not in html
    assert "ends with wxyz." in html


def test_a_partner_club_cannot_be_copied(admin_client, club):
    """The secret would not follow the copy, and the credentials belong to one club."""
    with pytest.raises(NoReverseMatch):
        reverse("wagtailsnippets_federation_federatedclub:copy", args=[club.pk])


def test_a_new_server_key_is_explained_and_breaks_nothing(admin_client, club, settings):
    settings.SECRET_KEY = "a-new-secret-key"
    admin_client.force_login(ClubUserFactory(is_superuser=True))

    response = admin_client.get(reverse(EDIT_URL_NAME, args=[club.pk]))

    assert response.status_code == 200
    assert "can no longer read the saved key" in response.text
    assert "The site has no access secret that it can read" in response.text
    assert not FederatedClub.objects.get().has_outbound_credential


def test_a_save_as_it_is_moves_both_secrets_to_the_new_server_key(admin_client, club, settings):
    settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
    settings.SECRET_KEY = "a-new-secret-key"

    response = admin_client.post(reverse(EDIT_URL_NAME, args=[club.pk]), {
        "name": club.name, "short_code": club.short_code, "base_url": club.base_url,
        "outbound_key": club.outbound_key, "outbound_secret": "",
    })
    assert response.status_code == 302
    settings.SECRET_KEY_FALLBACKS = []

    saved = FederatedClub.objects.get()
    assert saved.outbound_secret == "sk_partner"
    assert saved.inbound_secret == club.inbound_secret


def test_add_page_does_not_show_a_credential_that_will_change(admin_client):
    html = admin_client.get(reverse(ADD_URL_NAME)).content.decode()
    assert "federation-inbound-key" not in html
    assert "regenerate-access" not in html
    assert "test-connection" not in html


def test_add_page_saves_a_long_partner_secret(admin_client):
    from apps.federation.utils import generate_public_key, generate_secret_key

    secret = generate_secret_key()  # 67 characters: longer than the old 64 limit
    resp = admin_client.post(reverse(ADD_URL_NAME), {
        "name": "New Partner", "short_code": "NEWP", "base_url": "https://new.example",
        "outbound_key": generate_public_key(), "outbound_secret": secret,
        "auto_import": "on",
    })
    club = FederatedClub.objects.get(short_code="NEWP")
    assert club.outbound_secret == secret
    assert club.inbound_secret.startswith("sk_") and club.inbound_secret != secret
    assert club.created_by.username == "guide_admin"
    check_new_credential_page(resp, club)
    assert secret not in resp.text


def check_new_credential_page(response, club):
    """The only page with the secret we issued."""
    assert response.status_code == 200
    assert club.inbound_key in response.text and club.inbound_secret in response.text
    assert "no-store" in response["Cache-Control"]
    assert reverse(EDIT_URL_NAME, args=[club.pk]) in response.text


# ---------------------------------------------------------------------------
# Regenerate the credential we issued
# ---------------------------------------------------------------------------


def test_regenerate_replaces_key_and_secret(admin_client, club):
    old_key, old_secret = club.inbound_key, club.inbound_secret
    resp = admin_client.post(reverse("federation_regenerate_inbound", args=[club.pk]))
    club.refresh_from_db()
    assert club.inbound_key != old_key
    assert club.inbound_secret != old_secret
    check_new_credential_page(resp, club)
    assert old_secret not in resp.text
    assert club.outbound_key == "pk_partner"  # the partner's credential is untouched


def test_regenerate_requires_post_and_permission(admin_client, club, django_user_model):
    url = reverse("federation_regenerate_inbound", args=[club.pk])
    assert admin_client.get(url).status_code == 405
    member = django_user_model.objects.create_user("member", "m@example.com", "x")
    c = Client()
    c.force_login(member)
    old_key = club.inbound_key
    assert c.post(url).status_code in (302, 403)
    club.refresh_from_db()
    assert club.inbound_key == old_key


@pytest.mark.parametrize("name", ["federation_regenerate_inbound", "federation_test_connection"])
def test_who_may_not_reads_why(client, club, staff_user, name):
    """Not an empty page: the panel says it and goes back to its home page."""
    staff_user.user_permissions.add(Permission.objects.get(codename="access_admin"))
    client.force_login(staff_user)

    response = client.post(reverse(name, args=[club.pk]), follow=True)

    assert response.redirect_chain[0][0] == reverse("wagtailadmin_home")
    assert "do not have permission" in response.content.decode()


# ---------------------------------------------------------------------------
# Who may press the two buttons
# ---------------------------------------------------------------------------

BUTTONS = ["federation_regenerate_inbound", "federation_test_connection"]
MANAGE = ("access_admin", "change_federatedclub")
# The panel makes accounts without ``is_staff``, also the ones of the administrators.
MAY = {
    "administrator": (dict(is_superuser=True), ()),
    "staff": ({}, MANAGE),
    "staff with the flag of Django": (dict(is_staff=True), MANAGE),
}
NO_PANEL = "permission without the panel"
MAY_NOT = {
    "member": ({}, ()),
    "member with the flag of Django": (dict(is_staff=True), ()),
    "staff for other things": ({}, ("access_admin", "view_federatedclub")),
    "the same, with the flag": (dict(is_staff=True), ("access_admin", "view_federatedclub")),
    NO_PANEL: (dict(is_staff=True), ("change_federatedclub",)),
    "account that is not active": (dict(is_superuser=True, is_staff=True, is_active=False), ()),
}


def account(data, permissions):
    user = ClubUserFactory(**data)
    user.user_permissions.set(Permission.objects.filter(codename__in=permissions))
    return user


def browser_of(data, permissions):
    client = Client()
    client.force_login(account(data, permissions))
    return client


def press(client, club, name, method="post"):
    """The answer, and whether the button did its work."""
    key = club.inbound_key
    body = json.dumps({"events": [], "total": 0, "club": "X"}).encode()
    with patch("urllib.request.urlopen", return_value=_Resp(body)) as urlopen:
        answer = getattr(client, method)(reverse(name, args=[club.pk]))
    club.refresh_from_db()
    return answer, urlopen.called or club.inbound_key != key


@pytest.mark.parametrize("name", BUTTONS)
@pytest.mark.parametrize("who", MAY)
def test_who_manages_the_partners_can_press_the_buttons(club, name, who):
    client = browser_of(*MAY[who])

    answer, worked = press(client, club, name)

    assert worked and "login" not in answer.get("Location", "")


@pytest.mark.parametrize("name", BUTTONS)
@pytest.mark.parametrize("who", MAY_NOT)
def test_nobody_else_can(club, name, who):
    answer, worked = press(browser_of(*MAY_NOT[who]), club, name)

    assert answer.status_code == 302 and not worked


@pytest.mark.parametrize("name", BUTTONS)
def test_a_visitor_goes_to_the_login_of_the_panel(club, name):
    answer, worked = press(Client(), club, name)

    assert answer.status_code == 302 and not worked
    assert answer.url.startswith(reverse("wagtailadmin_login"))


@pytest.mark.parametrize("name", BUTTONS)
@pytest.mark.parametrize("who", MAY)
@pytest.mark.parametrize("method", ["get", "head", "put", "delete"])
def test_the_buttons_only_post(club, name, who, method):
    answer, worked = press(browser_of(*MAY[who]), club, name, method)

    assert answer.status_code == 405 and not worked


@pytest.mark.parametrize("view", [views_admin.regenerate_inbound, views_admin.test_connection])
@pytest.mark.parametrize("who", [None, *(who for who in MAY_NOT if who != NO_PANEL)])
def test_each_view_checks_the_permission_by_itself(club, rf, view, who):
    """Also without the check of the panel, which Wagtail does before."""
    request = rf.post("/")
    request.user = account(*MAY_NOT[who]) if who else AnonymousUser()

    with pytest.raises(PermissionDenied):
        view(request, club.pk)


# ---------------------------------------------------------------------------
# Connection test
# ---------------------------------------------------------------------------


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _test_connection(admin_client, club):
    url = reverse("federation_test_connection", args=[club.pk])
    return admin_client.post(url, follow=True)


def test_connection_ok(admin_client, club):
    body = json.dumps({"events": [], "total": 0, "club": "X"}).encode()
    with patch("urllib.request.urlopen", return_value=_Resp(body)) as urlopen:
        resp = _test_connection(admin_client, club)
    request = urlopen.call_args.args[0]
    assert request.get_header("X-federation-key") == "pk_partner"
    assert request.get_header("X-signature").startswith("sha256=")
    assert request.get_header("X-nonce")
    messages = [str(m) for m in resp.context["messages"]]
    assert any("OK" in m for m in messages), messages


@pytest.mark.parametrize("code", [401, 403, 404])
def test_connection_http_errors_are_explained(admin_client, club, code):
    err = urllib.error.HTTPError(club.base_url, code, "Error", {}, None)
    with patch("urllib.request.urlopen", side_effect=err):
        resp = _test_connection(admin_client, club)
    messages = " ".join(str(m) for m in resp.context["messages"])
    assert str(code) in messages


def test_connection_without_secret_does_not_call_partner(admin_client, club):
    FederatedClub.objects.filter(pk=club.pk).update(outbound_secret="")
    with patch("urllib.request.urlopen") as urlopen:
        _test_connection(admin_client, club)
    urlopen.assert_not_called()
