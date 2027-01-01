"""
A few emails a day for a new password, and nobody can use that to keep the owner out.

The rule behind every test: when the site sends no more emails, the owner has a link that works.
"""

import re
from datetime import datetime, timedelta
from time import time

import pytest
from allauth.account.models import EmailAddress
from bs4 import BeautifulSoup
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.mail import EmailMessage
from django.test import Client
from django.urls import reverse

from apps.factories import ClubUserFactory
from apps.members import password_reset
from apps.members.password_reset import EMAILS_A_DAY

pytestmark = pytest.mark.django_db

ADDRESS = "ada@example.com"
STRANGER = "nobody@example.com"
PASSWORD = "a-long-Passphrase-42"
PAGES = {"member": "account_reset_password", "staff": "wagtailadmin_password_reset"}


@pytest.fixture(autouse=True)
def account(settings):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example.org"
    # Without the limit of the minute, which answers before the one of the day.
    settings.ACCOUNT_RATE_LIMITS = {"reset_password": "1000/m/ip,1000/m/key"}
    user = ClubUserFactory(username="ada", email=ADDRESS, is_superuser=True)
    user.set_password("the-old-Passphrase-1")
    user.save()
    EmailAddress.objects.create(user=user, email=ADDRESS, verified=True, primary=True)
    return user


@pytest.fixture
def ask(run_jobs):
    """Ask on a page, let the worker do its job, and return all that the visitor sees."""

    def _ask(page="member", email=ADDRESS):
        answer = Client().post(reverse(PAGES[page]), {"email": email}, follow=True)
        run_jobs()
        text = BeautifulSoup(answer.content, "html.parser").find("h1").parent.get_text()
        return answer.redirect_chain, text

    return _ask


@pytest.fixture
def clock(monkeypatch):
    """Moves the time of the count and of the links."""

    class Clock:
        hours = 0

    monkeypatch.setattr(password_reset, "time", lambda: time() + Clock.hours * 3600)
    monkeypatch.setattr(
        PasswordResetTokenGenerator,
        "_now",
        lambda self: datetime.now() + timedelta(hours=Clock.hours),
    )
    return Clock


def open_link(message):
    """
    The page of the link, and the names of its two fields. Without fields the link does not
    work: then the page of allauth has the form only in its context, and does not show it.
    """
    browser = Client()
    path = re.search(r"https://club\.example\.org(/\S+)", message.body).group(1)
    page = browser.get(path, follow=True)
    fields = BeautifulSoup(page.content, "html.parser").select('input[type="password"]')
    return browser, page, [field["name"] for field in fields]


def works(message):
    return bool(open_link(message)[2])


@pytest.mark.parametrize("page", PAGES)
def test_after_some_emails_no_more_leave_and_every_link_works(ask, mailoutbox, account, page):
    answers = [ask(page) for _n in range(EMAILS_A_DAY + 2)]
    answers.append(ask(page, STRANGER))

    assert [message.to for message in mailoutbox] == [[ADDRESS]] * EMAILS_A_DAY
    assert all(answer == answers[0] for answer in answers)
    assert "The link in the last one still works" in answers[0][1]
    assert works(mailoutbox[0])

    browser, opened, names = open_link(mailoutbox[-1])
    browser.post(opened.redirect_chain[-1][0], dict.fromkeys(names, PASSWORD))

    account.refresh_from_db()
    assert account.check_password(PASSWORD)


def test_the_two_pages_and_every_spelling_count_together(ask, mailoutbox):
    for page, email in [
        ("member", ADDRESS),
        ("staff", "ADA@example.com"),
        ("member", "Ada@Example.com"),
        *[("staff", ADDRESS)] * EMAILS_A_DAY,
    ]:
        ask(page, email)

    assert len(mailoutbox) == EMAILS_A_DAY


def test_the_count_of_one_account_does_not_touch_another(ask, mailoutbox):
    ClubUserFactory(username="grace", email="grace@example.com")
    for _n in range(EMAILS_A_DAY + 1):
        ask()

    ask(email="grace@example.com")

    assert mailoutbox[-1].to == ["grace@example.com"]


def test_each_email_counts_for_twenty_four_hours(ask, mailoutbox, clock):
    ask()
    clock.hours = 10
    for _n in range(EMAILS_A_DAY):
        ask()
    assert len(mailoutbox) == EMAILS_A_DAY

    clock.hours = 23
    ask()
    assert len(mailoutbox) == EMAILS_A_DAY

    clock.hours = 25  # the first one is out of the count, the others are not
    ask()
    ask()
    assert len(mailoutbox) == EMAILS_A_DAY + 1


def log_in(account):
    Client().force_login(account)


def change_the_password(account):
    account.set_password(PASSWORD)
    account.save()


def add_an_address(account):
    EmailAddress.objects.create(user=account, email="ada@example.net")


@pytest.mark.parametrize("change", [log_in, change_the_password, add_an_address])
def test_the_count_starts_again_when_the_links_stop_working(ask, mailoutbox, account, change):
    """Otherwise the owner would have neither a link nor an email until the next day."""
    for _n in range(EMAILS_A_DAY + 1):
        ask()

    change(account)

    assert not works(mailoutbox[-1])
    ask()
    assert len(mailoutbox) == EMAILS_A_DAY + 1
    assert works(mailoutbox[-1])


def test_nobody_keeps_the_owner_out_for_ever(mailoutbox, account, clock):
    """
    A stranger asks all the time, for four days. The owner never waits for a link: the last
    email always has one that works, also after a login in the middle.
    """
    for hours in range(0, 100, 5):
        clock.hours = hours
        if hours == 40:
            log_in(account)
        for _n in range(EMAILS_A_DAY + 1):
            password_reset.send_to_member(ADDRESS, "en")
        assert works(mailoutbox[-1]), hours

    # After 0, 25, 40, 65 and 90 hours: once a day, and at the login.
    assert len(mailoutbox) == EMAILS_A_DAY * 5


def test_an_email_that_does_not_leave_does_not_count(ask, mailoutbox, monkeypatch, caplog):
    def refuse(self, *args, **kwargs):
        raise OSError(f"no such address: {ADDRESS}")

    with monkeypatch.context() as broken:
        broken.setattr(EmailMessage, "send", refuse)
        for _n in range(EMAILS_A_DAY):
            ask("member")
            ask("staff")
    assert not mailoutbox

    ask()

    assert len(mailoutbox) == 1
    assert ADDRESS not in caplog.text


def test_the_log_has_the_number_of_the_account_and_not_the_address(ask, account, caplog):
    with caplog.at_level("INFO"):
        for _n in range(EMAILS_A_DAY + 1):
            ask()

    assert f"account {account.pk}" in caplog.text
    assert ADDRESS not in caplog.text


def test_a_link_lasts_longer_than_the_count(settings):
    """If it were shorter, the links could end while the emails still count."""
    assert settings.PASSWORD_RESET_TIMEOUT > password_reset.DAY
