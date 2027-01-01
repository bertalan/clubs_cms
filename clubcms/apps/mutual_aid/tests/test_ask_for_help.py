"""The request for help that is open to everybody, and that never shows who can help."""

import re
import time
from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.core.mail import EmailMessage
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from django_q.models import OrmQ
from wagtail.models import Page
from wagtail.users.models import UserProfile

from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory, FederatedClubFactory, PrivacyPageFactory
from apps.members.models import MembersAreaPage
from apps.mutual_aid.forms import OpenAidRequestForm
from apps.mutual_aid.models import AidRequest, MutualAidPage
from apps.mutual_aid.tests.test_areas import LECCO, SERIATE, add_helpers
from apps.notifications.models import NotificationQueue

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

VISITOR = "luca@example.org"
LIMIT = 5
AREA_LIMIT = 10


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="ask-for-help")
    )


@pytest.fixture
def url(aid_page):
    return aid_page.url + aid_page.reverse_subpage("ask_for_help")


def request_data(**changes):
    return {
        # One or two members have no area with a name.
        "area": OpenAidRequestForm.OTHER,
        "requester_name": "Luca Bianchi",
        "requester_phone": "+39 333 000009",
        "requester_email": VISITOR,
        "issue_type": "flat_tire",
        "urgency": "high",
        "location": "Statale 42, km 12",
        "description": "The rear tire has a hole.",
        "website": "",
        "form_ts": str(int(time.time()) - 60),
    } | changes


def html_of(response):
    return response.content.decode()


def worker_emails():
    """Do what the form left in the queue, and return all the emails."""
    for job in OrmQ.objects.all():
        import_string(job.task["func"])(*job.task["args"], **job.task["kwargs"])
        job.delete()
    return mail.outbox


def secrets_of(helper):
    return (
        helper.username, helper.email, helper.phone, helper.mobile, helper.display_name,
        helper.last_name, helper.aid_notes,
    )  # fmt: skip


@pytest.fixture
def helper():
    [helper] = add_helpers(
        1, phone="0341 000001", mobile="333 000002", display_name="AdaRider",
        first_name="Ada", last_name="Verdi", aid_notes="Van with a ramp",
    )  # fmt: skip
    return helper


def test_a_visitor_without_an_account_reaches_who_can_help(client, url, helper):
    assert client.get(url).status_code == 200

    page = client.post(url, request_data(), follow=True)

    assert "We received your request" in html_of(page)
    [mail] = worker_emails()
    assert mail.to == [helper.email]
    assert mail.reply_to == [VISITOR]
    for value in ("Luca Bianchi", "+39 333 000009", VISITOR, "Statale 42, km 12", "a hole"):
        assert value in mail.body
    assert "You decide whether to answer" in mail.body


def test_an_account_without_a_membership_receives_nothing(client, url, helper):
    add_helpers(1, membership_expiry=None)

    client.post(url, request_data())

    assert [mail.to for mail in worker_emails()] == [[helper.email]]


def test_nothing_of_the_helper_is_shown_to_who_asks(client, url, helper):
    pages = [
        client.get(url),
        client.post(url, request_data(description="")),
        client.post(url, request_data(), follow=True),
    ]

    for page in pages:
        assert page.status_code == 200
        for value in secrets_of(helper):
            assert value not in html_of(page)
        assert "helper/" not in html_of(page)


def test_no_helper_sees_another_one(client, url, helper):
    others = add_helpers(2)

    client.post(url, request_data(area="Bergamo"))

    assert sorted(mail.to[0] for mail in worker_emails()) == sorted(
        person.email for person in (helper, *others)
    )
    for email in worker_emails():
        text = email.message().as_string()
        assert len(email.recipients()) == 1
        for person in (helper, *others):
            assert (person.email in text) == (email.to == [person.email])
        assert "AdaRider" not in text


def test_the_page_gives_no_number(client, url):
    add_helpers(4)
    add_helpers(2, "Lecco", LECCO)

    html = html_of(client.get(url))

    assert re.findall(r'<option value="([^"]*)"', html.split('name="location"')[0]) == [
        "", "Bergamo", "-",
    ]  # fmt: skip
    assert "members available" not in html


def test_only_the_chosen_area_receives_the_request(client, url, helper):
    far = add_helpers(3, "Lecco", LECCO)

    client.post(url, request_data(area="Lecco"))

    assert [mail.to for mail in worker_emails()] == [[person.email] for person in far]
    saved = AidRequest.objects.get()
    assert (saved.area, saved.helper, saved.requester_user) == ("Lecco", None, None)


def test_who_cannot_be_placed_is_in_the_other_areas(client, url):
    [lonely] = add_helpers(1, "Carenno", "")

    assert "Carenno" not in html_of(client.get(url))
    client.post(url, request_data())

    assert [mail.to for mail in worker_emails()] == [[lonely.email]]


def test_the_email_is_in_the_language_of_the_helper(client, url, helper, add_translations):
    add_translations("it", {"Request for help on the road: {issue}": "Aiuto: {issue}"})
    UserProfile.objects.create(user=helper, preferred_language="it")

    client.post(url, request_data())

    assert worker_emails()[0].subject.startswith("Aiuto: ")


def test_a_phone_with_other_text_is_refused(client, url, helper):
    client.post(url, request_data(requester_phone="+39 333 1234567\r\nBcc: other@example.net"))

    assert not worker_emails()
    assert not AidRequest.objects.exists()


@pytest.mark.parametrize("field", ["requester_name", "location"])
def test_the_text_of_the_visitor_adds_no_header(client, url, helper, field):
    client.post(url, request_data(**{field: "Luca\r\nBcc: other@example.net"}))

    [mail] = worker_emails()
    assert mail.recipients() == [helper.email]
    assert "Luca" not in mail.subject
    assert set(mail.message().keys()) == {
        "Content-Type", "Content-Transfer-Encoding", "MIME-Version", "Subject", "From",
        "To", "Reply-To", "Date", "Message-ID", "Auto-Submitted", "X-Auto-Response-Suppress",
    }  # fmt: skip


def test_a_holiday_reply_does_not_show_the_helper(client, url, helper):
    client.post(url, request_data())

    message = worker_emails()[0].message()
    assert message["Auto-Submitted"] == "auto-generated"
    assert message["X-Auto-Response-Suppress"] == "All"


def test_without_an_email_there_is_no_address_for_the_reply(client, url, helper):
    client.post(url, request_data(requester_email=""))

    [mail] = worker_emails()
    assert "Reply-To" not in mail.message()
    assert "+39 333 000009" in mail.body


@pytest.mark.parametrize(
    "changes, field",
    [
        ({"area": ""}, "area"),
        ({"area": "Paris"}, "area"),
        ({"requester_name": ""}, "requester_name"),
        ({"requester_phone": "", "requester_email": ""}, "requester_phone"),
        ({"requester_email": "luca"}, "requester_email"),
        ({"description": "x" * 5001}, "description"),
    ],
)
def test_a_mistake_is_tied_to_its_field(client, url, changes, field):
    add_helpers(1)
    add_helpers(1, "Lecco", LECCO)

    html = html_of(client.post(url, request_data(**changes)))

    [tag] = re.findall(rf"<(?:input|select|textarea)[^>]*\bid=\"id_{field}\"[^>]*>", html)
    assert 'aria-invalid="true"' in tag
    [described] = re.findall(r'aria-describedby="([^"]*)"', tag)
    for name in described.split():
        assert f'id="{name}"' in html
    assert f"id_{field}_error" in described
    assert re.search(r'<div class="[^"]*form-errors-box"[^>]* autofocus>', html)
    assert f'<a href="#id_{field}">' in html
    assert f'<label for="id_{field}"' in html
    assert not worker_emails() and not AidRequest.objects.exists()


@pytest.mark.parametrize(
    "changes, status", [({"website": "https://spam.example"}, 302), ({"form_ts": ""}, 200)]
)
def test_a_bot_sends_nothing(client, url, helper, changes, status):
    assert client.post(url, request_data(**changes)).status_code == status
    assert not worker_emails() and not AidRequest.objects.exists()


def test_the_limit_for_each_hour(client, url, helper):
    for _ in range(LIMIT):
        client.post(url, request_data())

    answer = client.post(url, request_data())

    assert "You have sent too many messages." in html_of(answer)
    assert "The rear tire has a hole." in html_of(answer)
    assert len(worker_emails()) == AidRequest.objects.count() == LIMIT


def test_the_members_of_an_area_do_not_receive_everything(client, url, helper):
    """Many visitors, or one with many addresses, must not fill the mailbox of a member."""
    add_helpers(3, "Lecco", LECCO)
    for number in range(AREA_LIMIT):
        client.post(url, request_data(), REMOTE_ADDR=f"203.0.113.{number}")

    answer = client.post(url, request_data(), REMOTE_ADDR="203.0.113.200")

    assert "The members of this area have received many requests" in html_of(answer)
    assert "The rear tire has a hole." in html_of(answer)
    assert len(worker_emails()) == AidRequest.objects.count() == AREA_LIMIT

    client.post(url, request_data(area="Lecco"), REMOTE_ADDR="203.0.113.201")
    assert len(worker_emails()) == AREA_LIMIT + 3


def test_the_form_asks_for_the_csrf_token(url, helper):
    assert Client(enforce_csrf_checks=True).post(url, request_data()).status_code == 403


def test_nobody_is_left_in_the_area_since_this_morning(client, url, helper):
    client.get(url)
    helper.aid_available = False
    helper.save()

    html = html_of(client.post(url, request_data()))

    assert "Nobody can help in this area any more." in html
    assert "The rear tire has a hole." in html
    assert not worker_emails() and not AidRequest.objects.exists()


def test_an_area_keeps_its_name_all_day(client, url):
    """The visitor chooses in the list of this morning, whatever the members write since."""
    first = add_helpers(3)
    client.get(url)
    new = add_helpers(4, "Seriate", SERIATE) + add_helpers(1, "Bergamo", "")
    first[0].delete()

    client.post(url, request_data(area="Bergamo"))

    assert [mail.to for mail in worker_emails()] == [[person.email] for person in first[1:] + new]


def test_a_member_who_moves_to_a_new_place_can_still_be_reached(client, url):
    [helper, *others] = add_helpers(3, "Carenno", "")
    client.get(url)
    helper.aid_coordinates = LECCO
    helper.save()
    for other in others:
        other.delete()

    client.post(url, request_data(area="Carenno"))

    assert [mail.to for mail in worker_emails()] == [[helper.email]]


def test_the_answer_does_not_wait_for_the_emails(client, url, helper):
    """The time would tell how many members are in the area."""
    client.post(url, request_data())

    assert not mail.outbox
    assert AidRequest.objects.get().emails == "pending"
    assert [message.to for message in worker_emails()] == [[helper.email]]
    assert AidRequest.objects.get().emails == "sent"


def test_the_staff_see_when_no_email_left(client, url, helper, monkeypatch, caplog):
    def fail(self, *args, **kwargs):
        raise TimeoutError(f"{helper.email} {VISITOR}")

    monkeypatch.setattr(EmailMessage, "send", fail)
    client.post(url, request_data())
    worker_emails()

    for private in (helper.email, VISITOR, "Luca"):
        assert private not in caplog.text
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    panel = reverse(AidRequest.snippet_viewset.get_url_name("list"))
    [row] = re.findall(r"<tbody>.*</tbody>", html_of(client.get(panel)), re.DOTALL)
    assert "Luca Bianchi" in row and "Failed" in row
    assert "Luca Bianchi" in html_of(client.get(f"{panel}?emails=failed"))
    assert "Luca Bianchi" not in html_of(client.get(f"{panel}?emails=sent"))


def test_one_address_that_fails_does_not_stop_the_others(client, url, helper, monkeypatch):
    others = add_helpers(1)
    reached = []

    def send(self, *args, **kwargs):
        if self.to == [helper.email]:
            raise TimeoutError
        reached.append(self.to)

    monkeypatch.setattr(EmailMessage, "send", send)
    client.post(url, request_data())
    worker_emails()

    assert reached == [[others[0].email]]
    assert AidRequest.objects.get().emails == "partial"


def test_a_worker_that_stops_does_not_send_twice(client, url, helper, monkeypatch):
    """The queue gives the job again: the members reached before must not read it twice."""

    def stop(self, *args, **kwargs):
        raise SystemExit

    client.post(url, request_data())
    with monkeypatch.context() as patch, pytest.raises(SystemExit):
        patch.setattr(EmailMessage, "send", stop)
        worker_emails()

    assert not worker_emails()
    assert AidRequest.objects.get().emails == "failed"


def test_the_queue_keeps_no_copy(client, url, helper):
    client.post(url, request_data())

    assert not NotificationQueue.objects.exists()
    [job] = OrmQ.objects.all()
    for private in (*secrets_of(helper), "Luca", VISITOR, "333 000009", "Statale", "tire"):
        assert private not in str(job.task)


def test_the_page_says_who_reads_and_for_how_long(client, url, helper):
    privacy = PrivacyPageFactory()

    html = html_of(client.get(url))

    assert "the staff of the club can read it" in html
    assert "We keep your request for 90 days, then we delete it." in html
    assert f'href="{privacy.url}"' in html


def test_a_demo_site_does_not_promise_ninety_days(client, url, helper, settings):
    settings.DEMO_SITE = True
    settings.DEMO_RESET_MINUTES = 30

    assert "We keep your request" not in html_of(client.get(url))


@pytest.mark.parametrize("demo", [True, False])
def test_a_demo_site_says_that_no_email_leaves(client, url, helper, settings, demo):
    settings.DEMO_SITE = demo
    client.force_login(helper)
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members-aid")
    )

    for address in (f"{url}?sent=1", f"{area.url}aid/"):
        page = client.get(address)
        assert page.status_code == 200
        assert ("it sends no emails" in html_of(page)) == demo


def test_without_helpers_there_is_no_form(client, url):
    html = html_of(client.get(url))

    assert "None of our members can help at the moment." in html
    assert "form_ts" not in html


def test_the_help_page_sends_a_visitor_to_the_form(client, aid_page, url, helper):
    page = client.get(aid_page.url, follow=True)

    assert page.redirect_chain == [(url, 302)]
    [login] = re.findall(r'<a href="([^"]+)">Log in to see who can help near you</a>', html_of(page))
    assert login == f"{reverse('account_login')}?next={aid_page.url}"


def test_the_login_of_a_member_goes_on_to_the_list(client, aid_page, helper):
    helper.set_password("a-long-Password-81")
    helper.save()
    EmailAddress.objects.create(user=helper, email=helper.email, verified=True, primary=True)

    page = client.post(
        f"{reverse('account_login')}?next={aid_page.url}",
        {"login": helper.username, "password": "a-long-Password-81", "next": aid_page.url},
        follow=True,
    )

    assert page.redirect_chain[-1][0] == aid_page.url
    assert "Available Helpers" in html_of(page)


def test_a_member_on_the_form_finds_the_list(client, aid_page, url, active_member):
    client.force_login(active_member)

    html = html_of(client.get(url))

    assert f'<a href="{aid_page.url}">See who can help near you</a>' in html
    assert "Log in to see" not in html


def test_an_account_without_a_membership_finds_the_form(client, aid_page, url):
    client.force_login(ClubUserFactory())

    page = client.get(aid_page.url, follow=True)

    assert page.redirect_chain == [(url, 302)]
    # A link to the list would only lead back here.
    assert "See who can help near you" not in html_of(page)
    assert "Log in to see" not in html_of(page)


@pytest.mark.parametrize("path", ["helper/{pk}/", "helper/{pk}/contact/", "api/helpers/"])
def test_a_visitor_still_opens_no_page_of_a_helper(client, aid_page, helper, path):
    answer = client.get(aid_page.url + path.format(pk=helper.pk))

    assert answer.status_code == 302
    assert answer.url.startswith(reverse("account_login"))


def test_a_visitor_reads_where_the_partners_can_help(client, aid_page, url):
    aid_page.enable_federation = True
    aid_page.save_revision().publish()
    FederatedClubFactory(aid_areas=[{"area": "Pisa", "members": 3}])

    assert "3 members available in the Pisa area" in html_of(client.get(url))


@pytest.mark.parametrize("path", ["helper/{pk}/unlock/", "request-access/"])
def test_the_old_addresses_refuse_cleanly(client, aid_page, active_member, helper, path):
    client.force_login(active_member)
    address = aid_page.url + path.format(pk=helper.pk)

    assert client.get(address).status_code == 404
    assert client.post(address).status_code == 404


def test_the_daily_job_deletes_the_requests_after_90_days(helper):
    old, recent = (
        AidRequest.objects.create(requester_name="Luca", description="x", helper=who)
        for who in (helper, None)
    )
    now = timezone.now()
    AidRequest.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=90, minutes=1))
    AidRequest.objects.filter(pk=recent.pk).update(created_at=now - timedelta(days=89, hours=23))

    import_string(JOBS["cleanup-aid-requests"].func)()

    assert AidRequest.objects.get() == recent


def test_the_name_of_a_request_has_no_personal_data():
    """The log of the admin keeps it, and has no end date."""
    aid_request = AidRequest.objects.create(
        requester_name="Luca Bianchi", requester_phone="333 000009", description="Hole"
    )

    for private in ("Luca", "333", "Hole"):
        assert private not in str(aid_request)
