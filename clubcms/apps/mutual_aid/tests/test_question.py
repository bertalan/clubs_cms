"""The site asks each helper once, by email, about requests from people who are not members."""

import re
from datetime import timedelta
from importlib import import_module
from threading import Event
from time import sleep

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.core.mail import EmailMessage
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from django_q.models import OrmQ
from wagtail.models import Page
from wagtail.users.models import UserProfile

from apps.core.schedules import JOBS
from apps.members.forms import AidAvailabilityForm
from apps.members.models import ClubUser
from apps.mutual_aid import question
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.mutual_aid.tests.test_open_requests import COUNTS

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on", "aid_page")]

PASSWORD = "a-long-Password-81"


@pytest.fixture
def aid_page():
    return Page.objects.get(depth=2).add_child(
        instance=MutualAidPage(title="Mutual aid", slug="question")
    )


def to_ask(number=1, verified=True, **fields):
    """Members who offered help before the update."""
    fields = {"aid_open_since": None, "aid_question_due": True} | fields
    helpers = add_helpers(number, **fields)
    for helper in helpers:
        EmailAddress.objects.create(
            user=helper, email=helper.email, verified=verified, primary=True
        )
    return helpers


def run():
    return import_string(JOBS["ask-helpers"].func)()


def run_all():
    """The job of the day, and the ones that it leaves in the queue."""
    run()
    while job := OrmQ.objects.first():
        import_string(job.task["func"])(*job.task["args"], **job.task["kwargs"])
        job.delete()


def asked():
    return sorted(address for message in mail.outbox for address in message.to)


# ---------------------------------------------------------------------------
# Who gets the email
# ---------------------------------------------------------------------------


def test_each_helper_is_asked_once():
    helpers = to_ask(3)

    run_all()
    run_all()

    assert asked() == sorted(helper.email for helper in helpers)
    assert all(len(message.recipients()) == 1 for message in mail.outbox)
    for helper in helpers:
        helper.refresh_from_db()
        assert helper.aid_question_sent_on == timezone.localdate()
        assert helper.aid_open_since is None


def test_the_staff_are_asked_without_a_membership():
    [helper] = to_ask(is_staff=True, membership_expiry=None)

    run()

    assert asked() == [helper.email]


@pytest.mark.parametrize(
    "fields",
    [
        {"aid_available": False},
        {"aid_question_due": False},  # they began to offer help after the update
        {"aid_open_since": timezone.localdate()},
        {"membership_expiry": timezone.localdate() - timedelta(days=1)},
        {"membership_expiry": None},
        {"card_status": "suspended"},
        {"is_active": False},
        {"verified": False},
        {"aid_requests": False},
        {"email_notifications": False},
    ],
    ids=str,
)
def test_nobody_else_is_asked(fields):
    available = fields.pop("aid_available", True)
    [helper] = to_ask(**fields)
    ClubUser.objects.filter(pk=helper.pk).update(aid_available=available)

    run_all()

    assert not mail.outbox
    helper.refresh_from_db()
    assert helper.aid_question_sent_on is None


def test_a_verified_address_that_is_not_the_one_in_use_does_not_count():
    [helper] = to_ask()
    ClubUser.objects.filter(pk=helper.pk).update(email="new@example.org")

    run()

    assert not mail.outbox


def test_who_renews_later_is_asked_then():
    [helper] = to_ask(membership_expiry=None)
    run()
    ClubUser.objects.filter(pk=helper.pk).update(
        membership_expiry=timezone.localdate() + timedelta(days=365)
    )

    run()

    assert asked() == [helper.email]


# ---------------------------------------------------------------------------
# When it leaves
# ---------------------------------------------------------------------------


def test_it_waits_while_the_function_is_off(switch):
    to_ask()
    switch(mutual_aid_enabled=False)
    run_all()
    assert not mail.outbox

    switch(mutual_aid_enabled=True)
    run_all()

    assert len(mail.outbox) == 1


@pytest.mark.parametrize("missing", ["draft", "deleted"])
def test_it_waits_while_there_is_no_page_to_answer(aid_page, missing):
    [helper] = to_ask()
    aid_page.unpublish() if missing == "draft" else aid_page.delete()

    run_all()

    assert not mail.outbox
    helper.refresh_from_db()
    assert helper.aid_question_due


def test_a_demo_site_asks_nobody(settings):
    settings.DEMO_SITE = True
    [helper] = to_ask()

    run_all()

    assert not mail.outbox
    helper.refresh_from_db()
    assert helper.aid_question_sent_on is None


# ---------------------------------------------------------------------------
# Never twice, and in small groups
# ---------------------------------------------------------------------------


def test_a_big_club_is_asked_in_groups(monkeypatch):
    monkeypatch.setattr(question, "GROUP", 2)
    helpers = to_ask(5)

    run()
    assert len(mail.outbox) == 2
    assert OrmQ.objects.count() == 1

    run_all()
    assert asked() == sorted(helper.email for helper in helpers)
    assert not OrmQ.objects.exists()


def test_a_slow_group_stops_in_time(monkeypatch, settings):
    settings.Q_CLUSTER = {**settings.Q_CLUSTER, "timeout": 60}
    to_ask(4)
    clock = iter([0, 1, 29, 31])
    monkeypatch.setattr(question, "monotonic", lambda: next(clock))

    run()

    assert len(mail.outbox) == 2
    assert OrmQ.objects.count() == 1


def test_a_worker_that_stops_halfway_writes_to_nobody_twice(monkeypatch):
    helpers = to_ask(3)
    real_send = EmailMessage.send

    def send_and_stop(self, *args, **kwargs):
        real_send(self, *args, **kwargs)
        raise SystemExit

    with monkeypatch.context() as patch, pytest.raises(SystemExit):
        patch.setattr(EmailMessage, "send", send_and_stop)
        run()
    assert len(mail.outbox) == 1

    run_all()

    assert asked() == sorted(helper.email for helper in helpers)


def test_two_workers_write_to_nobody_twice(monkeypatch):
    helpers = to_ask(3)
    real_send = EmailMessage.send

    def send_while_another_works(self, *args, **kwargs):
        monkeypatch.setattr(EmailMessage, "send", real_send)
        run()
        return real_send(self, *args, **kwargs)

    monkeypatch.setattr(EmailMessage, "send", send_while_another_works)
    run_all()

    assert asked() == sorted(helper.email for helper in helpers)


def test_two_workers_at_the_same_moment_do_not_both_take_a_helper(in_threads):
    [[helper]] = in_threads(to_ask)
    taken = Event()

    def first():
        with transaction.atomic():
            result = question._claim(helper)
            taken.set()
            sleep(0.5)  # the other one now waits for this row
        return result

    def second():
        assert taken.wait(10)
        return question._claim(helper)

    try:
        assert in_threads(first, second) == [1, 0]
    finally:
        in_threads(helper.delete)


def test_who_answers_while_the_group_is_leaving_is_not_asked(monkeypatch):
    [first, second] = to_ask(2)
    real_send = EmailMessage.send

    def send(self, *args, **kwargs):
        ClubUser.objects.filter(pk=second.pk).update(aid_available=False)
        return real_send(self, *args, **kwargs)

    monkeypatch.setattr(EmailMessage, "send", send)
    run_all()

    assert asked() == [first.email]


def test_a_mail_server_that_does_not_answer_costs_the_question_to_nobody(monkeypatch, caplog):
    helpers = to_ask(2)
    real_connection = question.get_connection

    def no_answer():
        raise TimeoutError(helpers[0].email)

    monkeypatch.setattr(question, "get_connection", no_answer)
    run()
    assert not OrmQ.objects.exists()  # tomorrow, not at once
    assert helpers[0].email not in caplog.text

    monkeypatch.setattr(question, "get_connection", real_connection)
    run()

    assert asked() == sorted(helper.email for helper in helpers)


def test_an_error_stops_the_group_until_tomorrow(monkeypatch, caplog):
    [refused, other] = to_ask(2)
    real_send = EmailMessage.send

    def send(self, *args, **kwargs):
        if self.to == [refused.email]:
            raise OSError(refused.email)
        return real_send(self, *args, **kwargs)

    monkeypatch.setattr(EmailMessage, "send", send)
    run()
    assert not mail.outbox
    assert not OrmQ.objects.exists()
    assert "was not sent: OSError" in caplog.text
    assert refused.email not in caplog.text

    run_all()

    assert asked() == [other.email]


def test_help_switched_off_and_on_is_not_asked_again():
    [helper] = to_ask()
    run()
    for available in ("", "on"):
        helper.refresh_from_db()
        data = {"aid_available": available, "aid_radius_km": 25, "aid_location_city": "Pisa"}
        form = AidAvailabilityForm(data, instance=helper)
        assert form.is_valid()
        form.save()

    run_all()

    assert len(mail.outbox) == 1


def test_who_saved_the_box_empty_has_answered():
    [helper] = to_ask()
    data = {"aid_available": "on", "aid_radius_km": 25, "aid_location_city": "Pisa"}
    form = AidAvailabilityForm(data, instance=helper)
    assert form.is_valid()
    form.save()

    run_all()

    assert not mail.outbox


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_who_answered_on_the_page_is_not_asked(client, aid_page, answer):
    [helper] = to_ask()
    client.force_login(helper)
    client.post(
        aid_page.url + aid_page.reverse_subpage("open_requests"), {"answer": answer}
    )
    ClubUser.objects.filter(pk=helper.pk).update(aid_open_since=None)

    run_all()

    assert not mail.outbox


def test_who_deleted_the_details_is_not_asked():
    [helper] = to_ask()
    helper.clear_aid_data()
    ClubUser.objects.filter(pk=helper.pk).update(aid_available=True)

    run_all()

    assert not mail.outbox


# ---------------------------------------------------------------------------
# What it says, and the answer
# ---------------------------------------------------------------------------


def test_the_email_is_in_the_language_of_the_helper(add_translations):
    source = "Can people who are not members ask you for help?"
    add_translations("it", {source: "Possono scriverti gli estranei?"})
    [helper] = to_ask()
    UserProfile.objects.create(user=helper, preferred_language="it")

    run()

    assert mail.outbox[0].subject == "Possono scriverti gli estranei?"


def test_the_link_alone_changes_nothing_and_the_button_answers(client, aid_page, settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"
    [helper] = to_ask()
    helper.set_password(PASSWORD)
    helper.save()
    run()
    [message] = mail.outbox
    assert "without seeing your contacts" in message.body
    assert COUNTS in message.body
    assert "If you do nothing, only members can ask you for help" in message.body
    link = re.search(r"https?://\S+", message.body)[0]
    path = "/" + link.split("/", 3)[3]

    # A mail filter opens the link, then the person does.
    refused = Client().get(path)
    assert refused.url.startswith(reverse("account_login"))
    page = client.post(
        refused.url, {"login": helper.username, "password": PASSWORD}, follow=True
    )

    helper.refresh_from_db()
    assert helper.aid_open_since is None
    assert "Do you also accept requests from people who are not members?" in page.text

    client.post(path, {"answer": "yes"})

    helper.refresh_from_db()
    assert helper.aid_open_since == timezone.localdate()


def test_the_staff_read_the_day_and_cannot_change_it(admin_client):
    [helper] = to_ask()
    run()

    for view in ("edit", "inspect"):
        page = admin_client.get(reverse(f"clubusers:{view}", args=[helper.pk]))
        assert "Email about people who are not members sent on" in page.text
        assert 'name="aid_question_sent_on"' not in page.text


# ---------------------------------------------------------------------------
# The update
# ---------------------------------------------------------------------------


def test_the_update_asks_only_who_offers_help_and_has_not_said_yes():
    update = "0023_question_to_the_helpers"
    before = import_module(f"apps.members.migrations.{update}").Migration.dependencies
    [helper] = to_ask(aid_question_due=False)
    [willing] = add_helpers(1)
    [member] = to_ask()
    ClubUser.objects.filter(pk=member.pk).update(aid_available=False)

    for target in (before, [("members", update)]):
        # The queued foreign key checks would block the ALTER TABLE.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        MigrationExecutor(connection).migrate(target)

    # Only the key: the newer columns are not in the table now
    due = ClubUser.objects.filter(aid_question_due=True).values_list("pk", flat=True)
    assert list(due) == [helper.pk]
    assert willing.pk not in due
