"""
A member asks another one for help on the road.

The helper is told at once, with everything needed to call back. Phone, place and description
stay in one place, where the daily job deletes them.
"""

import uuid
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission
from django.core.mail import EmailMessage
from django.utils import timezone
from django_q.models import OrmQ
from wagtail.models import Page

from apps.factories import AidRequestFactory, ClubUserFactory
from apps.mutual_aid.models import AidRequest, MutualAidPage
from apps.mutual_aid.services import delete_old_requests
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.mutual_aid.tests.test_ask_for_help import worker_emails
from apps.notifications import services as notification_services
from apps.notifications.models import NotificationQueue, PushSubscription
from apps.notifications.tasks import (
    process_notification_queue,
    send_daily_digest,
    send_weekly_digest,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

NEXT_YEAR = timezone.localdate() + timedelta(days=365)
PHONE = "+39 333 000009"
SECRETS = (PHONE, "luca@example.org", "Statale 42, km 12", "The rear tire has a hole.")
LIMIT = 10


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="request-to-a-member")
    )


@pytest.fixture
def helper():
    [helper] = add_helpers(1, display_name="AdaRider")
    return helper


@pytest.fixture
def member():
    return ClubUserFactory(membership_expiry=NEXT_YEAR)


def form_url(page, helper):
    return page.url + page.reverse_subpage("contact_form", kwargs={"pk": helper.pk})


def request_url(page, aid_request):
    return page.url + page.reverse_subpage("aid_request", kwargs={"pk": aid_request.pk})


def request_data(**changes):
    return {
        "requester_name": "Luca Bianchi",
        "requester_phone": PHONE,
        "requester_email": "luca@example.org",
        "issue_type": "flat_tire",
        "urgency": "emergency",
        "location": "Statale 42, km 12",
        "description": "The rear tire has a hole.",
    } | changes


def ask(client, page, helper, member, **changes):
    client.force_login(member)
    return client.post(form_url(page, helper), request_data(**changes), follow=True)


def turn_push_on(person):
    person.push_notifications = True
    person.save()
    PushSubscription.objects.create(
        user=person, endpoint="https://push.example.org/1", p256dh_key="k", auth_key="a"
    )


# ---------------------------------------------------------------------------
# The helper is told at once
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("digest", ["immediate", "daily", "weekly"])
def test_the_email_has_everything_to_call_back(client, aid_page, helper, member, digest):
    helper.digest_frequency = digest
    helper.save()

    page = ask(client, aid_page, helper, member)

    assert "Your help request has been sent." in page.text
    [mail] = worker_emails()
    assert mail.to == [helper.email]
    assert mail.reply_to == ["luca@example.org"]
    for value in ("Luca Bianchi", "Flat tire", "Emergency - immediate", *SECRETS):
        assert value in mail.body
    aid_request = AidRequest.objects.get()
    assert (aid_request.helper, aid_request.requester_user) == (helper, member)
    assert aid_request.emails == "sent"
    assert request_url(aid_page, aid_request) in mail.body
    # Nothing is left for the digest, not even a second notice.
    assert send_daily_digest() == send_weekly_digest() == {"digests_sent": 0}


def test_what_a_locked_screen_shows(client, aid_page, helper, member):
    """The subject of the email and the notices: nothing that the person wrote."""
    turn_push_on(helper)
    ask(client, aid_page, helper, member)

    [mail] = worker_emails()
    rows = list(NotificationQueue.objects.filter(recipient=helper))
    assert {row.channel for row in rows} == {"in_app", "push"}
    for text in [mail.subject, *(f"{row.title} {row.body}" for row in rows)]:
        assert "Flat tire" in text
        for value in ("Luca Bianchi", *SECRETS):
            assert value not in text


@pytest.mark.parametrize("digest", ["daily", "weekly"])
def test_the_notice_on_the_phone_does_not_wait_for_a_digest(
    client, aid_page, helper, member, digest, monkeypatch
):
    turn_push_on(helper)
    helper.digest_frequency = digest
    helper.save()
    sent = []
    monkeypatch.setattr(
        "apps.notifications.tasks.send_push_notification", lambda row: sent.append(row) or True
    )

    ask(client, aid_page, helper, member)
    worker_emails()

    [push] = sent
    assert push.scheduled_for is None
    assert push.url.endswith(request_url(aid_page, AidRequest.objects.get()))


def test_the_news_of_the_last_hour_do_not_stop_the_notice(helper, settings, monkeypatch):
    """Three notices an hour are the limit for the others."""
    settings.DEMO_SITE = False
    settings.WEBPUSH_SETTINGS = {"VAPID_PRIVATE_KEY": "key", "VAPID_ADMIN_EMAIL": "a@example.org"}
    turn_push_on(helper)
    helper.digest_frequency = "immediate"
    helper.save()
    monkeypatch.setattr("pywebpush.webpush", lambda **kwargs: None)
    news = {"title": "News", "body": "Text", "recipients": [helper], "channels": ["push"]}
    for _ in range(4):
        notification_services.create_notification("news_published", **news)
    notification_services.create_notification("mutual_aid_request", **news)

    process_notification_queue()

    states = NotificationQueue.objects.order_by("pk").values_list("status", flat=True)
    assert list(states) == ["sent", "sent", "sent", "skipped", "sent"]


@pytest.mark.parametrize("choice", ["aid_requests", "email_notifications"])
def test_the_choice_to_receive_nothing_stays(client, aid_page, helper, member, choice):
    """Then who asks must know that nobody was told, instead of waiting on the road."""
    setattr(helper, choice, False)
    helper.save()

    page = ask(client, aid_page, helper, member)

    assert not worker_emails()
    assert "Your help request has been sent." not in page.text
    assert "does not receive messages from the site" in page.text
    assert AidRequest.objects.get().emails == ""
    notices = NotificationQueue.objects.filter(recipient=helper)
    assert notices.exists() == (choice == "email_notifications")


def test_the_email_has_the_link_to_stop(client, aid_page, helper, member):
    ask(client, aid_page, helper, member)

    [mail] = worker_emails()
    link = mail.extra_headers["List-Unsubscribe"].strip("<>")
    assert link in mail.body
    client.post(link.replace("http://localhost:8000", ""))

    helper.refresh_from_db()
    assert helper.aid_requests is False


def test_the_staff_see_when_the_email_did_not_leave(
    client, aid_page, helper, member, monkeypatch, caplog
):
    def fail(self, *args, **kwargs):
        raise TimeoutError(PHONE)

    monkeypatch.setattr(EmailMessage, "send", fail)
    ask(client, aid_page, helper, member)
    worker_emails()

    assert AidRequest.objects.get().emails == "failed"
    assert PHONE not in caplog.text


def test_many_requests_do_not_fill_the_mailbox_of_a_helper(client, aid_page, helper, member):
    for _ in range(LIMIT):
        ask(client, aid_page, helper, member)

    answer = ask(client, aid_page, helper, member)

    assert "You have sent too many messages." in answer.text
    assert "The rear tire has a hole." in answer.text
    assert AidRequest.objects.count() == LIMIT

    # The limit is of the person who asks, not of the address or of the helper.
    ask(client, aid_page, helper, ClubUserFactory(membership_expiry=NEXT_YEAR))
    assert AidRequest.objects.count() == LIMIT + 1


# ---------------------------------------------------------------------------
# How long the data stay
# ---------------------------------------------------------------------------


def test_phone_place_and_description_go_away_with_the_request(client, aid_page, helper, member):
    turn_push_on(helper)
    ask(client, aid_page, helper, member)

    kept = [str(job.task) for job in OrmQ.objects.all()]
    kept += [str(row) for row in NotificationQueue.objects.values()]
    assert len(kept) >= 3
    for value in ("Luca Bianchi", *SECRETS):
        assert not [text for text in kept if value in text]

    url = request_url(aid_page, AidRequest.objects.get())
    client.force_login(helper)
    assert client.get(url).status_code == 200
    AidRequest.objects.update(created_at=timezone.now() - timedelta(days=91))
    delete_old_requests()

    assert client.get(url).status_code == 404


# ---------------------------------------------------------------------------
# The page of the request
# ---------------------------------------------------------------------------


@pytest.fixture
def aid_request(helper, member):
    return AidRequestFactory(
        helper=helper,
        requester_user=member,
        requester_name="Luca Bianchi",
        requester_phone=PHONE,
        requester_email="luca@example.org",
        location="Statale 42, km 12",
        description="The rear tire has a hole.",
    )


def staff_who(*permissions):
    person = ClubUserFactory(is_staff=True)
    person.user_permissions.set(Permission.objects.filter(codename__in=permissions))
    return person


def test_the_helper_reads_everything_and_can_call(client, aid_page, aid_request, helper):
    client.force_login(helper)

    page = client.get(request_url(aid_page, aid_request))

    for value in ("Luca Bianchi", *SECRETS):
        assert value in page.text
    links = {a["href"] for a in BeautifulSoup(page.content, "html.parser").select("main a[href]")}
    assert {"tel:+39333000009", "mailto:luca@example.org"} <= links
    # No copy on a shared phone, and none in a proxy.
    assert "no-store" in page["Cache-Control"]


def test_who_asked_reads_the_own_request(client, aid_page, aid_request, member):
    client.force_login(member)

    page = client.get(request_url(aid_page, aid_request))

    assert "Statale 42, km 12" in page.text
    assert "AdaRider" in page.text


@pytest.mark.parametrize("permission", ["view_aidrequest", "change_aidrequest"])
def test_the_staff_who_read_it_in_the_panel_read_it_here(
    client, aid_page, aid_request, permission
):
    client.force_login(staff_who(permission))

    assert "Statale 42, km 12" in client.get(request_url(aid_page, aid_request)).text


def test_nobody_else_knows_that_the_request_exists(client, aid_page, aid_request):
    url = request_url(aid_page, aid_request)
    [other_helper] = add_helpers(1)
    others = [
        ClubUserFactory(),
        ClubUserFactory(membership_expiry=NEXT_YEAR),
        other_helper,
        staff_who(),
        staff_who("view_clubuser"),
    ]

    for person in others:
        client.force_login(person)
        page = client.get(url)
        missing = client.get(url.replace(str(aid_request.pk), str(uuid.uuid4())))
        assert page.status_code == missing.status_code == 404
        for value in ("Luca Bianchi", *SECRETS):
            assert value not in page.text


def test_a_visitor_goes_to_the_login(client, aid_page, aid_request):
    page = client.get(request_url(aid_page, aid_request))

    assert page.status_code == 302
    assert "login" in page.url
    assert str(aid_request.pk) in page.url


def test_a_request_of_the_open_form_has_no_page(client, aid_page, member):
    """It goes to an area. Who asked must not learn who can help, and nobody else sees it."""
    aid_request = AidRequestFactory(helper=None, area="Bergamo", requester_user=member)
    client.force_login(member)

    assert client.get(request_url(aid_page, aid_request)).status_code == 404


@pytest.mark.parametrize("phone, link", [("", None), ("ask at the bar", None), ("0341 12", "tel:034112")])
def test_the_phone_is_a_link_only_if_it_can_be_called(
    client, aid_page, helper, member, phone, link
):
    """Older requests have any text."""
    aid_request = AidRequestFactory(helper=helper, requester_user=member, requester_phone=phone)
    client.force_login(helper)

    page = BeautifulSoup(client.get(request_url(aid_page, aid_request)).content, "html.parser")

    found = {a["href"] for a in page.select("main .helper-detail a[href^='tel:']")}
    assert found == ({link} if link else set())


# ---------------------------------------------------------------------------
# A mistake in the form
# ---------------------------------------------------------------------------


def test_the_page_says_at_the_top_what_is_wrong(client, aid_page, helper, member):
    page = ask(client, aid_page, helper, member, description="", requester_phone="abc")

    soup = BeautifulSoup(page.content, "html.parser")
    [summary] = soup.select("[autofocus]")
    assert summary["tabindex"] == "-1"
    assert [a["href"] for a in summary.select("a")] == ["#id_requester_phone", "#id_description"]
    for name in ("requester_phone", "description"):
        field = soup.find(id=f"id_{name}")
        assert field["aria-invalid"] == "true"
        assert f"id_{name}_error" in field["aria-describedby"].split()
        assert soup.find(id=f"id_{name}_error").get_text(strip=True) in summary.get_text()
    assert field.sourceline > summary.sourceline
    assert not AidRequest.objects.exists()


def test_without_a_mistake_there_is_no_summary(client, aid_page, helper, member):
    client.force_login(member)

    assert "autofocus" not in client.get(form_url(aid_page, helper)).text


@pytest.mark.parametrize(
    "changes, sent",
    [
        ({"requester_phone": ""}, True),
        ({"requester_email": ""}, True),
        ({"requester_phone": "", "requester_email": ""}, False),
    ],
)
def test_without_a_contact_nobody_could_answer(
    client, aid_page, helper, member, changes, sent
):
    page = ask(client, aid_page, helper, member, **changes)

    assert AidRequest.objects.exists() == sent
    assert ("Write a phone number or an email address" in page.text) == (not sent)
