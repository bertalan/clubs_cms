"""The contact form delivers the messages to the club by email."""

import re
import smtplib
import time

import pytest
from bs4 import BeautifulSoup
from django.core.mail import EmailMessage
from django.test import Client
from django_q.models import OrmQ
from wagtail.models import Locale, Page, PageViewRestriction, Site

from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    ImageFactory,
    PrivacyPageFactory,
)
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db

CLUB = "club@example.com"
VISITOR = "ada@example.org"
LIMIT = 5
NOT_SENT = "Your message was not sent because of a problem on our side."
THANKS = "Thank you for your message."


@pytest.fixture(autouse=True)
def sender(settings):
    settings.DEFAULT_FROM_EMAIL = "site@example.com"


@pytest.fixture
def set_recipient():
    def save(address):
        site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        site_settings.email = address
        site_settings.save()

    return save


@pytest.fixture
def page(set_recipient):
    set_recipient(CLUB)
    return ContactPageFactory()


def message(**changes):
    return {
        "name": "Ada Rossi",
        "email": VISITOR,
        "subject": "Sunday ride",
        "message": "Can I join you?\nI have a 500 cc.",
        "website": "",
        "form_ts": str(int(time.time()) - 60),
    } | changes


def html_of(response):
    return response.content.decode()


def form_of(response):
    html = html_of(response)
    start = html.index('class="page-contact__form"')
    return html[start : html.index("</form>", start)]


def tag_of(response, field):
    """The opening tag of a field of the form."""
    return re.search(rf'<(?:input|textarea)[^>]*id="id_{field}"[^>]*>', html_of(response))[0]


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------


def test_a_message_reaches_the_club(client, page, mailoutbox):
    response = client.post(page.url, message())

    assert response.status_code == 302
    assert response["Location"] == f"{page.url}?sent=1"
    [mail] = mailoutbox
    assert mail.to == [CLUB]
    assert mail.from_email == "site@example.com"
    assert mail.reply_to == [VISITOR]
    assert mail.cc == mail.bcc == []
    assert "Sunday ride" in mail.subject
    for text in ("Ada Rossi", VISITOR, "Can I join you?\nI have a 500 cc.", page.url):
        assert text in mail.body


@pytest.mark.parametrize("public", [CLUB, ""])
def test_the_address_for_the_messages_comes_before_the_public_one(
    client, page, mailoutbox, public
):
    SiteSettings.objects.update(email=public, messages_email="messages@example.com")

    assert form_of(client.get(page.url))
    client.post(page.url, message())

    assert [mail.to for mail in mailoutbox] == [["messages@example.com"]]


def test_the_address_for_the_messages_is_never_on_the_page(client, page):
    SiteSettings.objects.update(messages_email="messages@example.com")

    assert "messages@example.com" not in html_of(client.get(page.url))


def test_the_settings_keep_the_two_addresses_apart(admin_client, page):
    """In two tabs, and the help text of each one names the other."""
    site = Site.objects.get(is_default_site=True)
    response = admin_client.get(f"/admin/settings/website/sitesettings/{site.pk}/")
    html = BeautifulSoup(response.content, "html.parser")

    def tab_and_help(name):
        field = html.find("input", id=f"id_{name}")
        words = html.find(id=field["aria-describedby"]).get_text()
        return field.find_parent(attrs={"role": "tabpanel"})["id"], words

    public, messages = tab_and_help("email"), tab_and_help("messages_email")
    assert public[0] != messages[0]
    assert "Email for messages from the site" in public[1] and "Forms tab" in public[1]
    assert "public address" in messages[1] and "Contact tab" in messages[1]


def test_the_email_does_not_change_the_characters_of_the_message(client, page, mailoutbox):
    client.post(page.url, message(name="D'Arc & Co", message="<b>5 > 3</b>"))

    [mail] = mailoutbox
    assert "D'Arc & Co" in mail.body
    assert "<b>5 > 3</b>" in mail.body


def test_the_subject_can_be_empty(client, page, mailoutbox):
    client.post(page.url, message(subject=""))

    [mail] = mailoutbox
    assert "Ada Rossi" in mail.subject


def test_the_message_does_not_go_through_the_queue(client, page, mailoutbox):
    """The queue would keep a second copy, with another end date."""
    client.post(page.url, message())

    assert len(mailoutbox) == 1
    assert not OrmQ.objects.exists()


def test_after_sending_the_visitor_reads_a_thank_you(client, page):
    response = client.post(page.url, message(), follow=True)

    html = html_of(response)
    assert THANKS in html
    assert 'class="page-contact__form"' not in html


def test_the_thank_you_text_of_the_page(client, page):
    page.success_message = "<p>See you on the road.</p>"
    page.save()

    html = html_of(client.post(page.url, message(), follow=True))

    assert "See you on the road." in html
    assert THANKS not in html


# ---------------------------------------------------------------------------
# When the message cannot be delivered
# ---------------------------------------------------------------------------


def assert_kept_and_logged(response, caplog):
    """The visitor knows, the text is still there, the log has no personal data."""
    assert response.status_code == 200
    assert NOT_SENT in html_of(response)
    assert "Can I join you?" in form_of(response)
    [record] = [r for r in caplog.records if r.name == "apps.website.services_contact"]
    assert record.levelname == "ERROR"
    assert record.exc_info is None
    for private in ("Ada", VISITOR, "Sunday", "join"):
        assert private not in record.getMessage()


def test_without_a_recipient_the_message_is_not_lost_in_silence(
    client, page, set_recipient, mailoutbox, caplog
):
    set_recipient("")

    assert_kept_and_logged(client.post(page.url, message()), caplog)

    assert mailoutbox == []


def test_without_a_recipient_nobody_is_asked_to_write(client, page, set_recipient, caplog):
    set_recipient("")

    html = html_of(client.get(page.url))

    assert 'class="page-contact__form"' not in html
    assert "The contact form is not available at the moment." in html
    assert "ERROR" in [r.levelname for r in caplog.records]


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPRecipientsRefused({VISITOR: (550, b"Ada")}),
        smtplib.SMTPDataError(554, "Sunday ride".encode()),
        ConnectionRefusedError("Ada"),
        TimeoutError(),
    ],
    ids=["refused", "rejected", "no-server", "slow-server"],
)
def test_a_failed_delivery_is_told_and_logged(client, page, monkeypatch, caplog, error):
    def fail(self, *args, **kwargs):
        raise error

    monkeypatch.setattr(EmailMessage, "send", fail)

    assert_kept_and_logged(client.post(page.url, message()), caplog)


# ---------------------------------------------------------------------------
# Email headers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["name", "subject"])
@pytest.mark.parametrize("newline", ["\r\n", "\n", "\r", "\x0b", "\x85", "\u2028"])
def test_text_on_more_lines_adds_no_header(client, page, mailoutbox, field, newline):
    # The subject of the email shows the name when the visitor wrote no subject.
    data = message(subject="") | {field: f"Hello{newline}Bcc: other@example.net"}

    client.post(page.url, data)

    [mail] = mailoutbox
    assert mail.recipients() == [CLUB]
    assert "Hello Bcc: other@example.net" in mail.subject
    assert set(mail.message().keys()) == {
        "Content-Type", "Content-Transfer-Encoding", "MIME-Version", "Subject", "From",
        "To", "Reply-To", "Date", "Message-ID",
    }  # fmt: skip


@pytest.mark.parametrize(
    "address",
    [f"{VISITOR}\r\nBcc: other@example.net", f"{VISITOR}, other@example.net", "ada"],
)
def test_a_wrong_address_is_refused(client, page, mailoutbox, address):
    response = client.post(page.url, message(email=address))

    assert response.status_code == 200
    assert response.context["form"].has_error("email")
    assert mailoutbox == []


# ---------------------------------------------------------------------------
# Abuse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("changes", [{}, {"email": "not-an-address"}, {"message": ""}])
def test_a_bot_gets_the_same_answer_as_a_success(client, page, mailoutbox, changes):
    success = client.post(page.url, message())
    mailoutbox.clear()

    trapped = client.post(page.url, message(website="https://spam.example", **changes))

    assert trapped.status_code == success.status_code
    assert trapped["Location"] == success["Location"]
    assert trapped.content == success.content
    assert mailoutbox == []


def test_a_form_sent_at_once_is_refused(client, page, mailoutbox):
    response = client.post(page.url, message(form_ts=str(int(time.time()))))

    assert response.status_code == 200
    assert "Form submitted too quickly." in html_of(response)
    assert mailoutbox == []


def test_limit_per_visitor(client, page, settings, mailoutbox):
    settings.TRUSTED_PROXY_IPS = ["127.0.0.1"]

    def send(address, **headers):
        return client.post(page.url, message(), HTTP_X_REAL_IP=address, **headers)

    for _attempt in range(LIMIT):
        assert send("203.0.113.1").status_code == 302

    # The header that a client can write by itself opens no new count.
    refused = send("203.0.113.1", HTTP_X_FORWARDED_FOR="198.51.100.7")

    assert refused.status_code == 200
    assert "You have sent too many messages." in html_of(refused)
    assert "Can I join you?" in form_of(refused)
    assert len(mailoutbox) == LIMIT

    assert send("203.0.113.2").status_code == 302
    assert len(mailoutbox) == LIMIT + 1


def test_mistakes_do_not_count_for_the_limit(client, page, mailoutbox):
    for _attempt in range(LIMIT + 1):
        client.post(page.url, message(message=""))

    assert client.post(page.url, message()).status_code == 302
    assert len(mailoutbox) == 1


def test_the_csrf_token_is_required(page, mailoutbox):
    browser = Client(enforce_csrf_checks=True)
    html = html_of(browser.get(page.url))
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)[1]

    assert browser.post(page.url, message()).status_code == 403
    assert mailoutbox == []

    assert browser.post(page.url, message(csrfmiddlewaretoken=token)).status_code == 302
    assert len(mailoutbox) == 1


@pytest.mark.parametrize(
    "restriction", [PageViewRestriction.LOGIN, PageViewRestriction.PASSWORD]
)
def test_a_private_contact_page_accepts_no_message_from_outside(
    client, page, mailoutbox, restriction
):
    PageViewRestriction.objects.create(
        page=page, restriction_type=restriction, password="secret"
    )

    response = client.post(page.url, message())

    assert "sent=1" not in response.get("Location", "")
    assert 'class="page-contact__form"' not in html_of(response)
    assert mailoutbox == []


# ---------------------------------------------------------------------------
# The form on the page
# ---------------------------------------------------------------------------


def test_errors_are_next_to_the_fields(client, page, mailoutbox):
    response = client.post(page.url, message(email="ada", message="", name="<i>Ada</i>"))

    assert response.status_code == 200
    html = html_of(response)
    for field in ("email", "message"):
        tag = tag_of(response, field)
        assert 'aria-invalid="true"' in tag
        assert f"id_{field}_error" in re.search(r'aria-describedby="([^"]+)"', tag)[1].split()
        assert html.count(f'id="id_{field}_error"') == 1
        assert f'href="#id_{field}"' in html
    assert "aria-invalid" not in tag_of(response, "name")
    # What the visitor wrote is still there, and is only text.
    assert 'value="ada"' in tag_of(response, "email")
    assert 'value="Sunday ride"' in tag_of(response, "subject")
    assert 'value="&lt;i&gt;Ada&lt;/i&gt;"' in tag_of(response, "name")
    assert mailoutbox == []


def test_the_summary_of_the_errors_receives_the_focus(client, page):
    html = html_of(client.post(page.url, message(message="")))

    [summary] = re.findall(r'<div class="[^"]*form-errors-box"[^>]*>', html)
    assert 'role="alert"' in summary
    assert 'tabindex="-1"' in summary
    assert "autofocus" in summary


def test_fields_for_assistive_technology(client, page):
    response = client.get(page.url)
    html = html_of(response)

    assert 'autocomplete="name"' in tag_of(response, "name")
    assert 'autocomplete="email"' in tag_of(response, "email")
    for field in ("name", "email", "subject", "message"):
        assert html.count(f'<label for="id_{field}"') == 1
    for field in ("name", "email", "message"):
        assert " required" in tag_of(response, field)
    assert " required" not in tag_of(response, "subject")
    assert "id_message_helptext" in tag_of(response, "message")
    assert html.count('id="id_message_helptext"') == 1


def test_the_length_of_the_message_is_limited(client, page, mailoutbox):
    response = client.post(page.url, message(message="a" * 5001))

    assert response.context["form"].has_error("message")
    assert mailoutbox == []


def test_a_line_break_counts_as_one_character(client, page, mailoutbox):
    """As in the browser, which sends it as two."""
    client.post(page.url, message(message="a" * 4990 + "\r\n" * 9 + "b"))

    assert len(mailoutbox) == 1


def test_a_member_finds_name_and_address_already_written(client, page):
    member = ClubUserFactory(first_name="Ada", last_name="Rossi", email=VISITOR)
    client.force_login(member)

    response = client.get(page.url, {"subject": "Membership"})

    assert 'value="Ada Rossi"' in tag_of(response, "name")
    assert f'value="{VISITOR}"' in tag_of(response, "email")
    assert 'value="Membership"' in tag_of(response, "subject")


# ---------------------------------------------------------------------------
# Languages and privacy page
# ---------------------------------------------------------------------------


@pytest.fixture
def italian_home():
    home = Page.objects.filter(depth=2).first()
    translated = home.copy_for_translation(Locale.objects.get_or_create(language_code="it")[0])
    translated.save_revision().publish()
    return translated


def test_the_language_is_kept_after_sending(client, page, italian_home, settings, mailoutbox):
    settings.MEMBER_EMAIL_LANGUAGE = "en"
    contatti = ContactPageFactory(parent=italian_home, title="Contatti", slug="contatti")
    assert contatti.url.startswith("/it/")

    response = client.post(contatti.url, message())

    assert response["Location"] == f"{contatti.url}?sent=1"
    assert client.get(response["Location"])["Content-Language"] == "it"
    # The club reads its own language, whatever the visitor uses.
    [mail] = mailoutbox
    assert "Name: Ada Rossi" in mail.body


def test_link_to_the_privacy_page_in_the_same_language(client, page, italian_home):
    english = PrivacyPageFactory()
    italian = PrivacyPageFactory(parent=italian_home)
    contatti = ContactPageFactory(parent=italian_home, title="Contatti", slug="contatti")

    assert f'href="{english.url}"' in form_of(client.get(page.url))
    assert f'href="{italian.url}"' in form_of(client.get(contatti.url))


def test_no_link_to_a_privacy_page_that_the_visitor_cannot_open(client, page):
    privacy = PrivacyPageFactory()
    PageViewRestriction.objects.create(
        page=privacy, restriction_type=PageViewRestriction.LOGIN
    )

    assert privacy.url not in form_of(client.get(page.url))


# ── The photo at the top of the page ───────────────────────────────────────


@pytest.fixture
def show(page, client, settings, tmp_path):
    """The HTML of the contact page with the given photo."""
    settings.MEDIA_ROOT = tmp_path

    def get(photo):
        page.hero_image = photo
        page.save()
        return html_of(client.get(page.url))

    return get


def photo_of(html):
    """The <img> tag of the photo, which comes between the header and the form."""
    between = html[html.index("</header>", html.index('class="page-contact__header"')) :]
    between = between[: between.index('class="page-contact__layout"')]
    return re.search(r"<img[^>]*>", between)[0]


@pytest.mark.parametrize("description", ['Bikes at the "Garda" lake', ""])
def test_the_photo_is_shown_under_the_title_as_decoration(show, description):
    """One description serves every language, so the page never reads it out."""
    html = show(ImageFactory(title="IMG_2041.jpg", description=description))
    tag = photo_of(html)

    assert 'class="page-contact__cover-image"' in tag
    assert 'alt=""' in tag
    assert re.search(r'src="[^"]*fill-1200x500[^"]*"', tag)
    assert re.search(r'width="\d+"', tag) and re.search(r'height="\d+"', tag)


def test_without_a_photo_there_is_no_box_for_it(show):
    assert "page-contact__cover" not in show(None)
