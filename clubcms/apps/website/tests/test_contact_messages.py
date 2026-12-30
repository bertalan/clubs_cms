"""The site keeps a copy of the messages of the contact form for 90 days."""

import time
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.models import ModelLogEntry, Site
from wagtail.search import index

from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory, ContactMessageFactory, ContactPageFactory
from apps.website.models import ContactMessage, SiteSettings

pytestmark = pytest.mark.django_db

LIST = "contactmessage:index"
PRIVATE = ("Ada Rossi", "ada@example.org", "Sunday ride", "Can I join you?")


@pytest.fixture
def page():
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.email = "club@example.com"
    site_settings.save()
    return ContactPageFactory()


def message(**changes):
    return {
        "name": "Ada Rossi",
        "email": "ada@example.org",
        "subject": "Sunday ride",
        "message": "Can I join you?\nI have a 500 cc.",
        "website": "",
        "form_ts": str(int(time.time()) - 60),
    } | changes


# ---------------------------------------------------------------------------
# The copy
# ---------------------------------------------------------------------------


def test_a_message_leaves_a_copy(client, page, mailoutbox):
    client.post(page.url, message())

    copy = ContactMessage.objects.get()
    assert (copy.name, copy.email, copy.subject) == PRIVATE[:3]
    assert copy.message == "Can I join you?\nI have a 500 cc."
    assert copy.email_sent
    assert len(mailoutbox) == 1


def test_the_copy_tells_that_the_email_did_not_leave(client, page, monkeypatch):
    def fail(self, *args, **kwargs):
        assert ContactMessage.objects.exists()  # saved before, so nothing is lost
        raise TimeoutError

    monkeypatch.setattr(EmailMessage, "send", fail)

    response = client.post(page.url, message())

    assert response.status_code == 200
    assert "Your message was not sent" in response.content.decode()
    assert not ContactMessage.objects.get().email_sent


def test_a_message_without_a_recipient_leaves_a_copy(client, page):
    """A page opened before the club deleted its address."""
    SiteSettings.objects.update(email="")

    client.post(page.url, message())

    assert not ContactMessage.objects.get().email_sent


@pytest.mark.parametrize(
    "changes",
    [
        {"website": "https://spam.example"},
        {"form_ts": ""},
        {"email": "not-an-address"},
        {"message": ""},
    ],
    ids=["bot", "no-time", "address", "empty"],
)
def test_a_refused_message_leaves_no_copy(client, page, changes):
    client.post(page.url, message(**changes))

    assert not ContactMessage.objects.exists()


def test_the_longest_message_fits(client, page):
    longest = message(
        name="n" * 150, subject="s" * 150, message="m" * 5000,
        email=f"{'a' * 64}@{'b' * 63}.{'c' * 63}.{'d' * 63}.{'e' * 61}",
    )  # fmt: skip

    client.post(page.url, longest)

    assert ContactMessage.objects.get().email == longest["email"]


def test_personal_data_stay_in_the_copy():
    """The text of a row goes in the log of the admin, which has no end date."""
    copy = ContactMessageFactory()

    assert not issubclass(ContactMessage, index.Indexed)
    for private in PRIVATE:
        assert private not in str(copy)


# ---------------------------------------------------------------------------
# 90 days
# ---------------------------------------------------------------------------


def test_the_daily_job_deletes_the_copies_after_90_days(caplog):
    now = timezone.now()
    kept = ContactMessageFactory(created_at=now - timedelta(days=89, hours=23))
    ContactMessageFactory(created_at=now - timedelta(days=90, minutes=1))
    job = JOBS["cleanup-contact-messages"]

    with caplog.at_level("INFO"):
        import_string(job.func)()

    assert job.at and job.weekday is None
    assert list(ContactMessage.objects.all()) == [kept]
    for private in PRIVATE:
        assert private not in caplog.text


def test_the_page_says_how_long_a_message_is_kept(client, page):
    html = client.get(page.url).content.decode()

    form = html[html.index('class="page-contact__form"') : html.index("</form>")]
    assert "We keep a copy of your message for 90 days, then we delete it." in form


# ---------------------------------------------------------------------------
# Who reads them
# ---------------------------------------------------------------------------


@pytest.fixture
def sign_in(client):
    def sign_in(*codenames):
        user = ClubUserFactory(is_staff=True)
        permissions = Permission.objects.filter(codename__in=["access_admin", *codenames])
        user.user_permissions.set(permissions)
        client.force_login(user)
        return client

    return sign_in


def urls(copy):
    return {
        action: reverse(f"contactmessage:{action}", args=[copy.pk])
        for action in ("inspect", "edit", "delete")
    } | {"index": reverse(LIST), "add": reverse("contactmessage:add")}


@pytest.mark.parametrize(
    "codenames",
    [
        (),
        # The editors of the newsletter, and who can only delete
        ("change_newslettersubscription", "view_newslettersubscription"),
        ("delete_contactmessage",),
    ],
)
def test_admin_access_is_not_enough_to_read_the_messages(sign_in, codenames):
    copy = ContactMessageFactory()
    client = sign_in(*codenames)

    for url in urls(copy).values():
        assert client.get(url).status_code in (302, 403)
    assert client.post(urls(copy)["delete"]).status_code in (302, 403)
    assert ContactMessage.objects.exists()
    assert reverse(LIST) not in client.get(reverse("wagtailadmin_home")).content.decode()


def test_who_has_the_permission_reads_the_messages(sign_in):
    copy = ContactMessageFactory(
        email_sent=False, message="Can I join you?\n<b>I have a 500 cc.</b>"
    )
    client = sign_in("view_contactmessage")

    assert reverse(LIST) in client.get(reverse("wagtailadmin_home")).content.decode()
    listing = client.get(urls(copy)["index"]).content.decode()
    assert copy.name in listing
    assert urls(copy)["inspect"] in listing
    detail = client.get(urls(copy)["inspect"]).content.decode()
    assert "Can I join you?<br>&lt;b&gt;I have a 500 cc.&lt;/b&gt;" in detail
    assert copy.email in detail

    for action in ("add", "edit", "delete"):
        assert urls(copy)[action] not in listing + detail
        assert client.get(urls(copy)[action]).status_code in (302, 403)


@pytest.mark.parametrize("sent, answer", [(True, "Yes"), (False, "No")])
def test_the_admin_shows_if_the_email_left(sign_in, sent, answer):
    copy = ContactMessageFactory(email_sent=sent)

    html = sign_in("view_contactmessage").get(urls(copy)["inspect"]).content.decode()

    rows = " ".join(html.split())
    assert f"<dt>Email sent</dt> <dd> {answer} </dd>" in rows


def test_a_superuser_cannot_write_or_change_a_message(client):
    copy = ContactMessageFactory()
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    for action in ("add", "edit"):
        assert client.get(urls(copy)[action]).status_code in (302, 403)


def test_a_message_can_be_deleted_before_its_date(sign_in):
    """For a visitor who asks for it. The log of the admin says who did it, not whose it was."""
    copy = ContactMessageFactory()
    client = sign_in("view_contactmessage", "delete_contactmessage")

    client.post(urls(copy)["delete"])

    assert not ContactMessage.objects.exists()
    entry = ModelLogEntry.objects.get(action="wagtail.delete")
    for private in PRIVATE:
        assert private not in f"{entry.label} {entry.data}"
