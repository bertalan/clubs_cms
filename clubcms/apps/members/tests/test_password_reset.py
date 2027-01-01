"""The emails for a new password leave through the worker, and only to who has an account."""

import re

import pytest
from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils.translation import get_language, override
from django_q.models import OrmQ
from wagtail.users.models import UserProfile

from apps.factories import ClubUserFactory
from apps.members import password_reset

pytestmark = pytest.mark.django_db

ADDRESS = "ada@example.com"
STRANGER = "nobody@example.com"
PASSWORD = "a-long-Passphrase-42"
PAGES = {
    "member": ("account_reset_password", "account_reset_password_done"),
    "staff": ("wagtailadmin_password_reset", "wagtailadmin_password_reset_done"),
}


@pytest.fixture(autouse=True)
def account(settings):
    settings.WAGTAILADMIN_BASE_URL = "https://club.example.org"
    user = ClubUserFactory(username="ada", email=ADDRESS, is_superuser=True)
    user.set_password("the-old-Passphrase-1")
    user.save()
    EmailAddress.objects.create(user=user, email=ADDRESS, verified=True, primary=True)
    return user


@pytest.fixture(params=PAGES)
def ask(client, request):
    """Ask for the link and return the answer: status, address, text of the next page."""
    form, done = (reverse(name) for name in PAGES[request.param])

    def _ask(email):
        response = client.post(form, {"email": email})
        assert response.get("Location") == done
        page = BeautifulSoup(client.get(done).content, "html.parser")
        return response.status_code, page.find("h1").parent.get_text()

    return _ask


def test_the_answer_says_nothing_about_the_account(
    ask, run_jobs, mailoutbox, django_assert_max_num_queries
):
    answers = []
    for email in (ADDRESS, STRANGER):
        with django_assert_max_num_queries(60) as captured:
            answers.append(ask(email))
        # The request never looks for the account, so it cannot be slower if there is one.
        tables = " ".join(query["sql"] for query in captured)
        assert "members_clubuser" not in tables and "account_emailaddress" not in tables
        assert OrmQ.objects.count() == len(answers)

    assert mailoutbox == []
    assert answers[0] == answers[1]

    run_jobs()
    assert [message.to for message in mailoutbox] == [[ADDRESS]]


def test_the_addresses_of_strangers_do_not_stay(ask):
    ask(STRANGER)

    (job,) = OrmQ.objects.all()
    assert job.task["save"] is False


def test_the_link_changes_the_password(ask, client, run_jobs, mailoutbox, account):
    ask(ADDRESS)
    run_jobs()

    path = re.search(r"https://club\.example\.org(/\S+)", mailoutbox[0].body).group(1)
    page = client.get(path, follow=True)
    fields = page.context["form"].fields
    names = [name for name in fields if "password" in name]
    assert len(names) == 2
    client.post(page.redirect_chain[-1][0], dict.fromkeys(names, PASSWORD))

    account.refresh_from_db()
    assert account.check_password(PASSWORD)


def test_the_email_is_in_the_language_of_the_page(client, run_jobs, mailoutbox):
    client.post(reverse("account_reset_password").replace("/en/", "/de/"), {"email": ADDRESS})
    run_jobs()

    assert "https://club.example.org/de/" in mailoutbox[0].body


@pytest.mark.parametrize(
    "chosen, in_the_admin, expected", [("fr", "it", "fr"), ("", "it", "it"), ("", "", "de")]
)
@pytest.mark.parametrize("kind", ["link of a member", "link of the staff", "new address"])
def test_a_choice_of_the_account_comes_before_the_language_of_the_page(
    account, monkeypatch, kind, chosen, in_the_admin, expected
):
    get_user_model().objects.update(email_language=chosen)
    UserProfile.objects.create(user=account, preferred_language=in_the_admin)
    languages = []
    bodies = []

    def send(self):
        languages.append(get_language())
        bodies.append(self.body)

    monkeypatch.setattr(EmailMessage, "send", send)

    if kind == "link of a member":
        password_reset.send_to_member(ADDRESS, "de")
        assert f"https://club.example.org/{expected}/" in bodies[0]
    elif kind == "link of the staff":
        password_reset.send_to_staff(ADDRESS, "de")
    else:
        account.refresh_from_db()
        with override("de"):
            get_adapter().send_mail(
                "account/email/email_confirmation", ADDRESS, {"user": account}
            )

    assert languages == [expected]


def test_an_error_of_the_mail_server_leaves_no_address_in_the_log(
    ask, run_jobs, monkeypatch, caplog
):
    ask(ADDRESS)

    def refuse(self):
        raise OSError(f"{ADDRESS} refused")

    monkeypatch.setattr(EmailMessage, "send", refuse)
    run_jobs()

    [note] = [record for record in caplog.records if record.levelname == "ERROR"]
    assert note.getMessage().startswith("The email for a new password was not sent: OSError")
    assert ADDRESS not in caplog.text


def test_who_was_switched_off_gets_no_link(ask, run_jobs, mailoutbox):
    get_user_model().objects.update(is_active=False)

    ask(ADDRESS)
    run_jobs()

    assert mailoutbox == []
