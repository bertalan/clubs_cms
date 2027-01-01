"""
Admin access alone (an editor who writes articles) must not be enough to change
memberships, answer requests or send a newsletter.
"""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone

from apps.factories import ClubUserFactory, ProductFactory
from apps.members.models import MembershipRequest
from apps.website.models import SentNewsletter

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

CARD_ACTIONS = ["issue", "renew", "suspend", "reactivate", "terminate"]
REQUEST_ACTIONS = ["approve", "reject"]


@pytest.fixture
def admin_client(client):
    """Return a function that signs in an admin user with the given permissions."""

    def sign_in(*codenames):
        user = ClubUserFactory(is_staff=True)
        user.user_permissions.add(
            *Permission.objects.filter(codename__in=["access_admin", *codenames])
        )
        client.force_login(user)
        return client

    return sign_in


@pytest.fixture
def member():
    return ClubUserFactory(
        card_number="CARD-1",
        card_status="active",
        membership_date=date(2020, 1, 1),
        membership_expiry=timezone.localdate() + timedelta(days=5),
    )


@pytest.fixture
def membership_request(member):
    return MembershipRequest.objects.create(user=member, product=ProductFactory())


@pytest.fixture
def newsletter():
    body = '[{"type": "text", "value": "<p>Ciao</p>"}]'
    return SentNewsletter.objects.create(subject="Notizie", body=body, status="draft")


def card_state(member):
    member.refresh_from_db()
    return member.card_number, member.card_status, member.membership_expiry


@pytest.mark.parametrize("action", CARD_ACTIONS)
def test_editor_cannot_change_a_card(admin_client, member, action):
    if action == "reactivate":
        member.card_status = "suspended"
        member.save()
    before = card_state(member)
    client = admin_client("view_clubuser", "change_membershiprequest")
    data = {"shown": member.card_as_shown}
    if action == "issue":
        data["force_new"] = "1"

    response = client.post(reverse(f"members_{action}_card", args=[member.pk]), data)

    assert response.status_code == 302
    assert response.url == reverse("wagtailadmin_home")
    assert card_state(member) == before


@pytest.mark.parametrize("action", REQUEST_ACTIONS)
def test_editor_cannot_answer_a_request(admin_client, membership_request, action):
    client = admin_client("view_membershiprequest", "change_clubuser")
    response = client.post(
        reverse(f"members_{action}_request", args=[membership_request.pk])
    )
    assert response.url == reverse("wagtailadmin_home")
    membership_request.refresh_from_db()
    assert membership_request.status == "pending"


@pytest.mark.parametrize(
    "name",
    [f"members_{a}_card" for a in CARD_ACTIONS]
    + [f"members_{a}_request" for a in REQUEST_ACTIONS],
)
def test_editor_cannot_tell_which_records_exist(admin_client, name):
    response = admin_client().post(reverse(name, args=[999999]))
    assert response.status_code == 302
    assert response.url == reverse("wagtailadmin_home")


def test_change_permission_is_enough(admin_client, member, membership_request):
    client = admin_client("change_clubuser", "change_membershiprequest")
    client.post(reverse("members_suspend_card", args=[member.pk]))
    assert card_state(member)[1] == "suspended"
    client.post(reverse("members_reject_request", args=[membership_request.pk]))
    membership_request.refresh_from_db()
    assert membership_request.status == "rejected"


@pytest.mark.parametrize("card_number", ["CARD-1", None])
@pytest.mark.parametrize("can_decide", [True, False])
def test_the_link_to_a_pending_request_is_for_who_can_open_it(
    admin_client, member, membership_request, card_number, can_decide
):
    type(member).objects.filter(pk=member.pk).update(card_number=card_number)
    permissions = ["change_membershiprequest"] if can_decide else ["view_membershiprequest"]
    client = admin_client("change_clubuser", *permissions)

    page = client.get(reverse("clubusers:edit", args=[member.pk])).text

    address = reverse("membership_requests:edit", args=[membership_request.pk])
    assert (address in page) is can_decide
    assert ("somebody who handles the membership requests" in page) is not can_decide
    assert "This member has a pending request for" in page
    assert (client.get(address).status_code == 200) is can_decide


def test_buttons_are_only_on_pages_that_need_the_permission(
    admin_client, member, membership_request
):
    pages = {
        reverse("clubusers:edit", args=[member.pk]):
            reverse("members_suspend_card", args=[member.pk]),
        reverse("membership_requests:edit", args=[membership_request.pk]):
            reverse("members_approve_request", args=[membership_request.pk]),
    }
    client = admin_client("view_clubuser", "view_membershiprequest")
    for page, action in pages.items():
        assert action not in client.get(page, follow=True).content.decode()
    client = admin_client("change_clubuser", "change_membershiprequest")
    for page, action in pages.items():
        assert action in client.get(page).content.decode()


# ---------------------------------------------------------------------------
# Newsletter and maintenance
# ---------------------------------------------------------------------------


def test_editor_cannot_send_or_read_a_newsletter(admin_client, newsletter):
    client = admin_client()
    for name in ("newsletter_send", "newsletter_preview"):
        response = client.get(reverse(name, args=[newsletter.pk]))
        assert response.status_code == 302
        assert response.url == reverse("wagtailadmin_home")
    with patch("django_q.tasks.async_task") as queue:
        client.post(reverse("newsletter_send", args=[newsletter.pk]))
    queue.assert_not_called()


def test_viewer_reads_a_newsletter_but_has_no_send_button(admin_client, newsletter):
    send = reverse("newsletter_send", args=[newsletter.pk])
    preview = reverse("newsletter_preview", args=[newsletter.pk])

    client = admin_client("view_sentnewsletter")
    assert send not in client.get(preview).content.decode()
    listing = client.get(reverse("sentnewsletter:index")).content.decode()
    assert preview in listing and send not in listing
    with patch("django_q.tasks.async_task") as queue:
        client.post(send)
    queue.assert_not_called()

    client = admin_client("change_sentnewsletter")
    assert send in client.get(preview).content.decode()
    assert send in client.get(reverse("sentnewsletter:index")).content.decode()
    with patch("django_q.tasks.async_task") as queue:
        client.post(send)
    queue.assert_called_once()


def test_maintenance_is_only_in_the_menu_of_superusers(rf):
    from apps.website.wagtail_hooks import register_maintenance_menu_item

    request = rf.get("/")
    item = register_maintenance_menu_item()
    request.user = ClubUserFactory(is_staff=True)
    assert not item.is_shown(request)
    request.user = ClubUserFactory(is_staff=True, is_superuser=True)
    assert item.is_shown(request)
