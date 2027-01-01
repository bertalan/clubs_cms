"""Who cannot send a contribution reads why, and what to do about it."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from wagtail.models import GroupPagePermission, Page

from apps.core.models import ContributionsPage
from apps.factories import ClubUserFactory, ContactPageFactory
from apps.website.models import MembershipPlansPage

pytestmark = pytest.mark.django_db

YESTERDAY = timezone.localdate() - timedelta(days=1)
NEXT_YEAR = timezone.localdate() + timedelta(days=365)

RULE = "Only members with an active membership can send contributions."
JOIN, RENEW, CONTACT = "Become a Member", "Renew this membership", "Contact us"
PANEL = "Add a contribution in the admin"

# The fields of the account, the sentence after the rule and the ways out.
OUTSIDERS = {
    "never a member": (
        {"membership_expiry": None},
        "Your account has no membership.",
        [JOIN],
    ),
    "expired": (
        {"membership_expiry": YESTERDAY},
        f"Your membership expired on {date_format(YESTERDAY)}.",
        [RENEW],
    ),
    "suspended": (
        {"membership_expiry": NEXT_YEAR, "card_status": "suspended"},
        "Your card is suspended: to use it again, contact the club.",
        [CONTACT],
    ),
    # To renew would not give the card back.
    "suspended and expired": (
        {"membership_expiry": YESTERDAY, "card_status": "suspended"},
        "Your card is suspended: to use it again, contact the club.",
        [CONTACT],
    ),
    "terminated": (
        {"membership_expiry": NEXT_YEAR, "card_status": "terminated"},
        "Your card is no longer valid: you need a new membership.",
        [JOIN],
    ),
}


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def links(home):
    """The address of each way out."""
    plans = home.add_child(instance=MembershipPlansPage(title="Join", slug="plans")).url
    contact = ContactPageFactory(parent=home).url
    return {JOIN: plans, RENEW: plans, CONTACT: contact}


@pytest.fixture()
def hub(home):
    return home.add_child(instance=ContributionsPage(title="Contributions", slug="hub"))


def main(response):
    return BeautifulSoup(response.content, "html.parser").main


def ways_out(part):
    return {a.get_text(strip=True): a["href"] for a in part.select(".ways-out a")}


@pytest.mark.parametrize("case", OUTSIDERS)
def test_who_cannot_send_reads_why_and_what_to_do(client, hub, links, case):
    fields, why, ways = OUTSIDERS[case]
    client.force_login(ClubUserFactory(**fields))

    page = main(client.get(hub.url))

    assert page.select_one(".refusal p").get_text(strip=True) == f"{RULE} {why}"
    assert ways_out(page) == {way: links[way] for way in ways}
    assert hub.url + "submit/" not in str(page)


@pytest.mark.parametrize("case", OUTSIDERS)
@pytest.mark.parametrize("route", ["submit/", "submit/story/", "submit/news/"])
def test_the_refusal_says_the_same(client, hub, links, case, route):
    fields, why, ways = OUTSIDERS[case]
    client.force_login(ClubUserFactory(**fields))

    for response in (client.get(hub.url + route), client.post(hub.url + route)):
        assert response.status_code == 403
        page = main(response)
        assert page.select_one("h1 ~ p").get_text(strip=True) == f"{RULE} {why}"
        assert ways_out(page) == {way: links[way] for way in ways}


def test_a_script_reads_the_reason_too(client, hub):
    client.force_login(ClubUserFactory(membership_expiry=None))

    answer = client.post(hub.url + "submit/story/", headers={"accept": "application/json"})

    assert answer.status_code == 403
    assert answer.json() == {"error": f"{RULE} Your account has no membership."}


def test_an_active_member_has_the_button_and_no_reason(client, hub, links, active_member):
    client.force_login(active_member)

    page = main(client.get(hub.url))

    assert not page.select(".refusal")
    assert page.select(f'a[href="{hub.url}submit/"]')
    assert client.get(hub.url + "submit/").status_code == 200


def test_a_visitor_reads_that_it_is_for_members(client, hub, links):
    response = client.get(hub.url)

    assert response.status_code == 200
    page = main(response)
    assert page.select_one(".refusal p").get_text(strip=True) == (
        f"{RULE} If you are a member, log in."
    )
    assert ways_out(page) == {
        "Log in": f"{reverse('account_login')}?next={hub.url}",
        JOIN: links[JOIN],
    }
    assert "You have not submitted any content yet." not in page.get_text()


@pytest.mark.parametrize("route", ["submit/", "submit/story/"])
def test_a_visitor_logs_in_and_comes_back(client, hub, route):
    response = client.get(hub.url + route)

    assert response.status_code == 302
    assert response.url == f"{reverse('account_login')}?next={hub.url}{route}"


def test_the_ways_out_need_a_page(client, hub):
    """No plans page and no contact page: the reason stays, without a link that leads nowhere."""
    for fields, why, _ways in OUTSIDERS.values():
        client.force_login(ClubUserFactory(**fields))
        page = main(client.get(hub.url))
        assert why in page.get_text()
        assert not page.select(".ways-out")


# ── Who can add it in the panel ───────────────────────────────────────────


def editor(page, *codenames):
    """Someone without a membership who can enter the admin, with permissions on a page."""
    user = ClubUserFactory(membership_expiry=None)
    user.user_permissions.add(Permission.objects.get(codename="access_admin"))
    group = Group.objects.create(name=f"Editors {user.pk}")
    for codename in codenames:
        permission = Permission.objects.get(codename=codename)
        GroupPagePermission.objects.create(group=group, page=page, permission=permission)
    user.groups.add(group)
    return user


def test_who_can_add_contributions_in_the_panel_has_a_link(client, hub, links):
    boss = ClubUserFactory(membership_expiry=None, is_staff=True, is_superuser=True)
    for user in (boss, editor(hub, "add_page")):
        client.force_login(user)
        for address in (hub.url, hub.url + "submit/"):
            found = ways_out(main(client.get(address)))
            assert list(found) == [JOIN, PANEL], address
            assert client.get(found[PANEL]).status_code == 200


def test_the_link_to_the_panel_is_only_for_who_can_use_it(client, hub, links):
    for user in (
        ClubUserFactory(membership_expiry=None, is_staff=True),
        editor(hub, "change_page"),
    ):
        client.force_login(user)
        assert list(ways_out(main(client.get(hub.url)))) == [JOIN]
