"""Nobody is deleted before 30 days have passed since the site wrote to them."""

import re
import smtplib
from datetime import timedelta

import pytest
from django.conf import settings
from django.core.mail.backends.locmem import EmailBackend
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import override
from wagtail.models import Locale, Page, Site
from wagtail.users.models import UserProfile

from apps.factories import ClubUserFactory, NewsletterSubscriptionFactory, ProductFactory
from apps.members import retention
from apps.members.models import MembersAreaPage
from apps.members.tests.test_retention import (  # noqa: F401
    closed,
    former,
    is_there,
    job_ran_yesterday,
    local_date_on,
    never,
    ran,
    run,
    today,
)
from apps.website.models import Product, SiteSettings

pytestmark = pytest.mark.django_db

CLUB = "club@example.org"


@pytest.fixture(autouse=True)
def english(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.email = CLUB
    site_settings.save()


@pytest.fixture
def on_day(monkeypatch):
    """Run the job some days from now, as the worker does every night."""
    localdate = timezone.localdate

    def _on_day(days):
        ran(1)
        day = today() + timedelta(days=days)
        monkeypatch.setattr(
            retention.timezone, "localdate", lambda value=None: localdate(value) if value else day
        )
        return run()

    return _on_day


@pytest.fixture
def mail_server(monkeypatch):
    """The addresses in the set are refused. ``"all"``: the server does not answer."""
    refused = set()
    send = EmailBackend.send_messages

    def _send(self, messages):
        for message in messages:
            if refused & {"all", *message.to}:
                raise smtplib.SMTPRecipientsRefused({message.to[0]: (550, b"no")})
        return send(self, messages)

    monkeypatch.setattr(EmailBackend, "send_messages", _send)
    return refused


def not_told(leaver, **fields):
    return leaver(**{"delete_on": None, "delete_email_sent_on": None, **fields})


# ---------------------------------------------------------------------------
# Nothing without the email
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("leaver", [former, never])
def test_one_email_then_30_days_then_the_deletion(leaver, on_day, mailoutbox):
    member = not_told(leaver)

    for days, there in ((0, True), (1, True), (29, True), (30, False)):
        on_day(days)
        assert is_there(member) is there
        assert [message.to for message in mailoutbox] == [[member.email]]


@pytest.mark.parametrize("leaver", [former, never])
def test_who_was_only_in_the_panel_gets_the_email_and_all_the_days(leaver, mailoutbox):
    """The day was announced to staff, and nobody wrote to the person."""
    member = not_told(leaver, delete_on=today())

    assert run() == {"planned": 1, "deleted": 0}

    member.refresh_from_db()
    assert (member.delete_on, member.delete_email_sent_on) == (today() + timedelta(days=30), today())
    assert len(mailoutbox) == 1


def test_without_a_mail_server_nobody_is_deleted(on_day, mail_server, mailoutbox):
    member = not_told(former)
    mail_server.add("all")
    for days in (0, 15, 30, 45):
        assert on_day(days) == {"planned": 1, "deleted": 0}
        member.refresh_from_db()
        assert member.delete_on == today() + timedelta(days=days + 30)
        assert member.delete_email_sent_on is None

    mail_server.clear()
    on_day(46)
    assert len(mailoutbox) == 1
    on_day(75)
    assert is_there(member)
    on_day(76)
    assert not is_there(member)
    assert len(mailoutbox) == 1


def test_a_refused_address_does_not_stop_the_others(mail_server, mailoutbox, caplog):
    refused, other = (
        not_told(former, email=f"{name}@example.org") for name in ("ada", "bea")
    )
    mail_server.add(refused.email)

    assert run() == {"planned": 2, "deleted": 0}

    assert [message.to for message in mailoutbox] == [[other.email]]
    refused.refresh_from_db()
    assert refused.delete_email_sent_on is None
    assert f"account {refused.pk}" in caplog.text
    assert "ada@" not in caplog.text


def test_the_email_is_checked_again_before_the_deletion():
    """In the last step, whatever the list of the job said."""
    member = former()
    member.counted_from = member.membership_expiry
    type(member).objects.filter(pk=member.pk).update(delete_email_sent_on=None)

    assert retention._delete(member, today()) is False
    assert is_there(member)


@pytest.mark.parametrize("leaver", [former, never])
def test_without_an_address_the_days_count_from_the_panel(leaver, on_day, mailoutbox):
    member = not_told(leaver, email="")

    on_day(0)
    on_day(29)
    assert is_there(member)
    on_day(30)
    assert not is_there(member)
    assert not mailoutbox


def test_an_address_added_during_the_notice_gets_the_email(on_day, mailoutbox):
    member = not_told(former, email="")
    on_day(0)
    type(member).objects.filter(pk=member.pk).update(email="ada@example.org")

    on_day(30)

    member.refresh_from_db()
    assert member.delete_on == today() + timedelta(days=60)
    assert [message.to for message in mailoutbox] == [["ada@example.org"]]


def test_a_demo_site_writes_to_nobody_and_does_not_say_it_did(settings, on_day, mailoutbox):
    settings.DEMO_SITE = True
    member = not_told(former)

    on_day(0)

    member.refresh_from_db()
    assert (member.delete_on, member.delete_email_sent_on) == (today() + timedelta(days=30), None)
    on_day(30)
    assert not is_there(member)
    assert not mailoutbox


def test_the_days_while_the_site_is_off_move_the_day_without_a_new_email(mailoutbox):
    member = former(notice=5)
    ran(12)

    run()

    member.refresh_from_db()
    assert member.delete_on > today() + timedelta(days=15)
    assert not mailoutbox


def test_who_leaves_again_gets_a_new_email(on_day, mailoutbox):
    member = not_told(former)
    on_day(0)
    member.refresh_from_db()
    member.membership_expiry = today() + timedelta(days=100)
    member.save()
    on_day(1)
    member.refresh_from_db()
    assert (member.delete_on, member.delete_email_sent_on) == (None, None)

    on_day(100 + 366)

    member.refresh_from_db()
    assert member.delete_on == today() + timedelta(days=100 + 366 + 30)
    assert len(mailoutbox) == 2


def test_who_stays_gets_no_email(mailoutbox):
    ClubUserFactory(is_staff=True, membership_expiry=today() - timedelta(days=900))
    not_told(former, expired=-10)
    not_told(former, expired=100)
    not_told(never, seen=100)

    run()

    assert not mailoutbox


def test_many_emails_go_on_in_a_new_task(monkeypatch, settings, mailoutbox):
    """The worker kills a job that is too slow."""
    members = [not_told(former) for _number in range(3)]
    late = settings.Q_CLUSTER["timeout"] - 1
    clock = iter([0, 0, 0])
    tasks = []
    monkeypatch.setattr(retention, "monotonic", lambda: next(clock, late))
    monkeypatch.setattr(retention, "async_task", tasks.append)

    run()
    assert len(mailoutbox) == 2
    assert tasks == ["apps.members.retention.delete_former_members"]

    monkeypatch.setattr(retention, "monotonic", lambda: 0)
    run()
    assert sorted(message.to[0] for message in mailoutbox) == sorted(
        member.email for member in members
    )
    assert len(tasks) == 1


def test_without_a_mail_server_no_task_follows(monkeypatch, settings, mail_server):
    """Or the worker would try for ever."""
    for _number in range(3):
        not_told(former)
    mail_server.add("all")
    clock = iter([0, 0])
    monkeypatch.setattr(
        retention, "monotonic", lambda: next(clock, settings.Q_CLUSTER["timeout"])
    )
    monkeypatch.setattr(retention, "async_task", lambda *args: pytest.fail("a new task"))

    assert run() == {"planned": 3, "deleted": 0}


# ---------------------------------------------------------------------------
# What it says
# ---------------------------------------------------------------------------


def text_for(member, mailoutbox):
    run()
    (message,) = mailoutbox
    assert message.to == [member.email]
    assert message.reply_to == [CLUB]
    return message.subject, " ".join(message.body.split())


def test_what_a_former_member_reads(mailoutbox):
    member = not_told(former, username="adarossi")

    subject, text = text_for(member, mailoutbox)

    day = date_format(today() + timedelta(days=30), "DATE_FORMAT")
    ended = date_format(member.membership_expiry, "DATE_FORMAT")
    assert day in subject
    assert f"ended on {ended}" in text
    assert f"On {day} the site deletes your account, adarossi," in text
    assert f"To stay, renew the membership before that day. Write to the club: {CLUB}" in text
    assert "copy of your data" in text
    assert "log in" not in text


def test_what_who_never_became_a_member_reads(mailoutbox):
    member = not_told(never, username="adarossi")

    subject, text = text_for(member, mailoutbox)

    day = date_format(today() + timedelta(days=30), "DATE_FORMAT")
    seen = date_format(timezone.localdate(member.last_login), "DATE_FORMAT")
    assert day in subject
    assert f"since {seen}" in text
    assert f"On {day} the site deletes your account, adarossi," in text
    with override("en"):
        login = reverse("account_login")
    assert f"To keep it, log in before that day: http" in text and login in text
    assert "copy of your data" in text
    assert "renew" not in text


def test_an_account_switched_off_is_not_told_to_log_in(mailoutbox):
    member = not_told(never, is_active=False)

    _subject, text = text_for(member, mailoutbox)

    assert "log in" not in text and "http" not in text
    assert f"To keep it, write to the club before that day: {CLUB}" in text


def test_without_an_address_of_the_club(mailoutbox):
    SiteSettings.objects.update(email="")
    not_told(former)

    run()

    (message,) = mailoutbox
    assert message.reply_to == []
    assert "Write to the club." in " ".join(message.body.split())


# ---------------------------------------------------------------------------
# How to renew on the site: only to who can
# ---------------------------------------------------------------------------


@pytest.fixture
def area():
    return Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )


@pytest.fixture
def plan(area):
    return ProductFactory(locale=area.locale)


@pytest.mark.parametrize("leaver, fields", [
    (former, {}),
    (closed, {"days": 400}),
])  # fmt: skip
def test_who_can_ask_for_a_plan_reads_where(area, plan, client, mailoutbox, leaver, fields):
    member = not_told(leaver, **fields)
    member.products.add(plan)

    _subject, text = text_for(member, mailoutbox)

    [address] = re.findall(r"Log in and choose a plan: (\S+)", text)
    assert f"Or write to the club: {CLUB}" in text
    assert address == f"{area.full_url}card/"
    # The address says the truth: the button is there, and the request stops the deletion.
    client.force_login(member)
    request = f"{area.url}membership-request/{plan.pk}/"
    assert request in client.get(address).text
    client.post(request)
    assert run() == {"planned": 0, "deleted": 0}


@pytest.mark.parametrize("fields", [{"is_active": False}, {"card_status": "suspended"}])
def test_who_cannot_come_back_with_a_request_writes_to_the_club(area, plan, mailoutbox, fields):
    """An approval does not open a suspended card, and a closed account cannot log in."""
    _subject, text = text_for(not_told(former, **fields), mailoutbox)

    assert f"before that day. Write to the club: {CLUB}" in text
    assert "/card/" not in text


def test_without_plans_on_the_site_nobody_is_sent_there(area, plan, mailoutbox):
    Product.objects.update(is_active=False)

    _subject, text = text_for(not_told(former), mailoutbox)

    assert "/card/" not in text


@pytest.mark.parametrize("is_active", [True, False])
def test_the_email_says_where_to_download_the_data(area, mailoutbox, is_active):
    """An account that is off cannot log in: there only the club can help."""
    _subject, text = text_for(not_told(former, is_active=is_active), mailoutbox)

    assert (f"download it before that day: {area.full_url}data/" in text) == is_active
    assert ("ask the club for it before that day" in text) != is_active


def test_the_address_is_the_page_in_the_language_of_the_person(area, plan, settings, mailoutbox):
    settings.MEMBER_EMAIL_LANGUAGE = "it"
    italian = Locale.objects.get_or_create(language_code="it")[0]
    page = area.get_parent().copy_for_translation(italian).add_child(
        instance=MembersAreaPage(
            title="Soci", slug="soci", locale=italian, translation_key=area.translation_key
        )
    )
    member = not_told(former)

    # No plan in Italian: the Italian page would be empty.
    run()
    assert "/card/" not in mailoutbox.pop().body

    ProductFactory(locale=italian)
    type(member).objects.update(delete_email_sent_on=None)
    run()
    assert f"{page.full_url}card/" in mailoutbox.pop().body


# ---------------------------------------------------------------------------
# The newsletter, that stays
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("leaver", [former, never])
def test_who_receives_the_newsletter_reads_how_to_stop_it(client, mailoutbox, leaver):
    member = not_told(leaver, email="Ada@example.org")
    subscription = NewsletterSubscriptionFactory(
        email="ada@example.org", confirmed_at=timezone.now()
    )

    _subject, text = text_for(member, mailoutbox)

    [address] = re.findall(
        r"newsletter subscription stays active, also without the account. To stop it: (\S+)", text
    )
    client.post(address.replace(settings.WAGTAILADMIN_BASE_URL.rstrip("/"), ""))
    subscription.refresh_from_db()
    assert not subscription.is_active


@pytest.mark.parametrize("fields", [
    None,
    {"email": "somebody@example.org"},
    {"is_active": False},
    {"confirmed_at": None},
])  # fmt: skip
def test_who_receives_no_newsletter_reads_nothing_about_it(mailoutbox, fields):
    if fields is not None:
        NewsletterSubscriptionFactory(
            **{"email": "ada@example.org", "confirmed_at": timezone.now(), **fields}
        )

    _subject, text = text_for(not_told(former, email="ada@example.org"), mailoutbox)

    assert "newsletter" not in text.lower()


def test_the_email_is_in_the_language_of_the_person(settings, mailoutbox):
    settings.MEMBER_EMAIL_LANGUAGE = "de"
    german, french = not_told(never), not_told(never)
    UserProfile.objects.create(user=french, preferred_language="fr")

    run()

    by_address = {message.to[0]: message for message in mailoutbox}
    for member, language in ((german, "de"), (french, "fr")):
        with override(language):
            day, login = date_format(today() + timedelta(days=30), "DATE_FORMAT"), reverse("account_login")
        assert day in by_address[member.email].subject
        assert login in by_address[member.email].body
