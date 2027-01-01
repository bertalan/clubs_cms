"""The privacy page says which data the site collects, from the settings that are really on."""

import re

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse
from django.utils.html import strip_tags
from wagtail.models import GroupPagePermission, Page, Site

from apps.core.backups.models import BackupSettings
from apps.core.models import ContributionsPage
from apps.core.tests.css_page import Page as StyledPage
from apps.core.tests.test_theme_contrast import every_theme
from apps.events.models import LatePayment
from apps.factories import (
    AidRequestFactory,
    ClubUserFactory,
    ContactMessageFactory,
    ContactPageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ExternalEventFactory,
    NewsletterSubscriptionFactory,
    PrivacyPageFactory,
)
from apps.federation.models import ExternalEventInterest
from apps.members.export import SHOWN
from apps.members.models import MembersAreaPage
from apps.website import collected_data, functions
from apps.website.models import PartnerPage, PaymentSettings, SiteSettings, VerificationLog
from apps.website.wagtail_hooks import PrivacyReminderPanel

pytestmark = pytest.mark.django_db

NO_PAYMENTS = {
    "payment_mode": "test",
    "stripe_test_enabled": False,
    "paypal_test_enabled": False,
    "bank_transfer_enabled": False,
}


@pytest.fixture
def page():
    return PrivacyPageFactory()


@pytest.fixture
def club():
    club = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    for function in (functions.NEWSLETTER, functions.MUTUAL_AID, functions.FEDERATION):
        setattr(club, function, False)
    club.email = ""
    club.save()
    return club


@pytest.fixture
def entries(rf, club):
    """The list as the page shows it, by title. It is read again at every call."""

    def read():
        return {entry.title: entry for entry in collected_data.collected_data(rf.get("/"))}

    return read


def change(row, **fields):
    for name, value in fields.items():
        setattr(row, name, value)
    row.save()


def payment_settings():
    return PaymentSettings.for_site(Site.objects.get(is_default_site=True))


# ── What is on ─────────────────────────────────────────────────────────────


def test_a_new_site_lists_only_what_it_uses(entries):
    assert list(entries()) == [
        "Your account",
        "Membership and card",
        "Two-step verification",
        "Notifications",
        "Cookies",
        "Services of others",
        "Logs",
        "Backups",
    ]


@pytest.mark.parametrize(
    "function, title",
    [
        (functions.NEWSLETTER, "Newsletter"),
        (functions.MUTUAL_AID, "Roadside help"),
        (functions.FEDERATION, "Partner clubs"),
    ],
)
def test_a_function_is_in_the_list_while_it_is_on(entries, club, function, title):
    change(club, **{function: True})

    assert entries()[title].is_on

    change(club, **{function: False})

    assert title not in entries()


def test_the_events_and_the_photos_are_there_with_their_page(entries):
    event = EventPageFactory()
    shared = Page.objects.get(depth=2).add_child(
        instance=ContributionsPage(title="Contributions", slug="contributions")
    )
    assert {"Events", "Photos, articles and comments"} <= set(entries())

    event.unpublish()
    shared.unpublish()

    assert not {"Events", "Photos, articles and comments"} & set(entries())


@pytest.mark.parametrize("address", ["email", "messages_email"])
def test_the_contact_form_needs_its_page_and_an_address_of_the_club(entries, club, address):
    ContactPageFactory()
    assert "Contact form" not in entries()

    change(club, **{address: "club@example.org"})

    assert "Contact form" in entries()


def test_the_checks_of_the_card_need_a_partner_who_can_check(entries):
    partner = Page.objects.get(depth=2).add_child(instance=PartnerPage(title="Garage", slug="garage"))
    assert "Checks of the card" not in entries()

    change(partner, partner_owner=ClubUserFactory())

    assert "Checks of the card" in entries()


@pytest.mark.parametrize(
    "switched_on, words",
    [
        ({"stripe_test_enabled": True}, "the page of Stripe:"),
        ({"paypal_test_enabled": True}, "the page of PayPal:"),
        (
            {"stripe_test_enabled": True, "paypal_test_enabled": True},
            "the page of Stripe / PayPal:",
        ),
        ({"bank_transfer_enabled": True}, None),
    ],
)
def test_the_payments_name_the_services_that_are_on(entries, switched_on, words):
    change(payment_settings(), **NO_PAYMENTS)
    assert "Payments" not in entries()

    change(payment_settings(), **switched_on)

    what = entries()["Payments"].what
    assert words in what if words else "You pay on the page" not in what


def test_the_payments_say_what_stays_of_a_member(entries, club):
    change(payment_settings(), bank_transfer_enabled=True)

    kept = entries()["Payments"].kept

    assert "Your name goes when the account is deleted" in kept
    assert "The number of your membership card stays with each payment." in kept


def test_the_external_check_against_unwanted_messages_is_named(entries, club):
    assert "unwanted messages" not in entries()["Services of others"].what

    change(club, captcha_provider="turnstile")

    assert "Cloudflare Turnstile, which sees your IP address" in entries()["Services of others"].what


def test_the_address_search_is_named_with_the_roadside_help(entries, club):
    assert "OpenStreetMap" not in entries()["Services of others"].what

    change(club, mutual_aid_enabled=True)

    assert "OpenStreetMap" in entries()["Services of others"].what


def test_the_devices_are_named_where_the_notifications_can_reach_them(entries, settings):
    settings.DEMO_SITE = False
    settings.WEBPUSH_SETTINGS = {"VAPID_PUBLIC_KEY": ""}
    assert "browser" not in entries()["Notifications"].what

    settings.WEBPUSH_SETTINGS = {"VAPID_PUBLIC_KEY": "a-key"}

    assert "type of browser" in entries()["Notifications"].what


def test_backups_that_are_off_are_not_in_the_list(entries):
    backups = BackupSettings.load()
    change(backups, frequency=BackupSettings.Frequency.WEEKLY, keep=9)
    assert entries()["Backups"].kept.startswith("The last 9 copies.")

    change(backups, frequency=BackupSettings.Frequency.OFF)

    assert "Backups" not in entries()


# ── What is left from a function that is off ───────────────────────────────


def _interest():
    ExternalEventInterest.objects.create(
        user=ClubUserFactory(), external_event=ExternalEventFactory(), interest_level="going"
    )


def _check():
    VerificationLog.objects.create(
        partner=ClubUserFactory(), card_number="C-1", ip_address="127.0.0.1"
    )


def _payment():
    change(payment_settings(), **NO_PAYMENTS)
    EventRegistrationFactory(payment_provider="stripe")


def _late_payment():
    change(payment_settings(), **NO_PAYMENTS)
    LatePayment.objects.create(amount=10)


@pytest.mark.parametrize(
    "title, leave",
    [
        ("Newsletter", NewsletterSubscriptionFactory),
        ("Roadside help", AidRequestFactory),
        ("Contact form", ContactMessageFactory),
        ("Partner clubs", _interest),
        ("Checks of the card", _check),
        ("Payments", _payment),
        ("Payments", _late_payment),
    ],
)
def test_data_from_before_stay_in_the_list(entries, title, leave):
    leave()

    assert entries()[title].is_left_over


def test_the_page_says_that_the_function_is_off(client, club, page):
    NewsletterSubscriptionFactory()

    assert "The club has turned this function off." in client.get(page.url).text

    change(club, newsletter_enabled=True)

    assert "The club has turned this function off." not in client.get(page.url).text


# ── How long: the same number as the job that deletes ──────────────────────


@pytest.mark.parametrize(
    "title, constant",
    [
        ("Your account", "NOTICE_DAYS"),
        ("Events", "PEOPLE_MONTHS"),
        ("Payments", "PEOPLE_MONTHS"),
        ("Photos, articles and comments", "POSITION_CONFIRM_DAYS"),
        ("Roadside help", "MESSAGE_DAYS"),
        ("Contact form", "MESSAGE_DAYS"),
        ("Checks of the card", "CHECK_DAYS"),
        ("Newsletter", "UNCONFIRMED_DAYS"),
        ("Newsletter", "LEFT_MONTHS"),
        ("Notifications", "NOTIFICATION_DAYS"),
    ],
)
def test_the_time_is_the_one_of_the_job(rf, club, monkeypatch, title, constant):
    monkeypatch.setattr(collected_data, constant, 4321)

    [entry] = [e for e in collected_data.all_entries(rf.get("/")) if e.title == title]

    assert "4321 " in entry.kept


def test_the_time_of_a_former_member_is_the_one_in_the_settings(entries, club):
    change(club, former_member_months=1)
    assert "Otherwise 1 month after" in entries()["Your account"].kept

    change(club, former_member_months=30)

    assert "Otherwise 30 months after" in entries()["Your account"].kept


def test_the_time_of_the_login_is_the_one_of_the_session(entries, settings):
    settings.SESSION_COOKIE_AGE = 3 * 24 * 60 * 60

    assert "after 3 days" in entries()["Cookies"].kept


# ── Nothing is forgotten ───────────────────────────────────────────────────


def test_every_table_of_the_file_of_a_member_has_its_entry(rf):
    """A new table in apps/members/export.py needs a text in collected_data.py too."""
    told = {table for entry in collected_data.all_entries(rf.get("/")) for table in entry.tables}

    assert {kind.model for kind in SHOWN} <= told


def test_every_entry_has_all_its_texts(rf):
    for entry in collected_data.all_entries(rf.get("/")):
        assert entry.title and entry.what and entry.kept
        assert "%(" not in entry.title + entry.what + entry.kept


def test_the_texts_name_no_law(client, club, page):
    change(club, newsletter_enabled=True, mutual_aid_enabled=True, federation_enabled=True)

    facts = client.get(page.url).text.split("page-privacy__facts")[1].split("</article>")[0]

    words = set(re.findall(r"\w+", strip_tags(facts).lower()))
    assert "roadside" in words
    assert not {"gdpr", "law", "regulation", "compliant", "compliance", "article"} & words


# ── The page ───────────────────────────────────────────────────────────────


@every_theme
def test_a_link_in_the_list_does_not_look_like_the_text(slug, client, club, page):
    change(club, email="club@example.org")
    styled = StyledPage(slug, "light", client.get(page.url).text)

    links = styled.soup.select(".page-privacy__facts a")

    assert links
    for link in links:
        assert "underline" in (styled.property(link, "text-decoration") or "")


def test_the_page_has_the_text_the_contact_and_the_list(client, club, page):
    change(club, site_name="Moto Club Aquile", email="club@example.org", address="Via Roma 1\nBologna")
    page.body = [("rich_text", "<p>We organise rides.</p>")]
    page.save()

    html = client.get(page.url).text

    for text in (
        "We organise rides.",
        "write to Moto Club Aquile:",
        'data-email="Y2x1YkBleGFtcGxlLm9yZw=="',  # club@example.org
        "Via Roma 1<br>Bologna",
        '<h2 id="privacy-collected">Which data this site collects</h2>',
        "<h3>Your account</h3>",
    ):
        assert text in html


def test_the_page_leads_to_the_data_of_the_member(client, club, page):
    change(club, email="club@example.org")
    assert "If you have an account" not in client.get(page.url).text

    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )

    assert f'href="{area.url}data/"' in client.get(page.url).text


def test_without_an_address_the_page_does_not_say_whom_to_ask(client, club, page):
    change(club, email="", address="")

    html = client.get(page.url).text

    assert "Whom to ask" not in html
    assert "Which data this site collects" in html


# ── What the panel reminds ─────────────────────────────────────────────────


@pytest.fixture
def missing(rf, club):
    def read(user=None):
        request = rf.get("/")
        request.user = user or ClubUserFactory(is_staff=True, is_superuser=True)
        context = PrivacyReminderPanel().get_context_data({"request": request})
        return " ".join(str(item["text"]) for item in context["missing"])

    return read


def test_the_panel_says_what_is_missing(missing, club):
    change(club, site_name="", email="")

    assert "no published privacy page" in missing()
    assert "name of the club is missing" in missing()
    assert "email address that people can write to is missing" in missing()

    PrivacyPageFactory()

    assert "no published privacy page" not in missing()
    assert "“Privacy” (English) has no text of the club." in missing()


def test_the_panel_is_quiet_when_everything_is_there(missing, club):
    change(club, site_name="Moto Club", email="club@example.org")
    PrivacyPageFactory(body=[("rich_text", "<p>We organise rides.</p>")])

    assert missing() == ""


def test_the_panel_speaks_only_to_who_can_write(missing, club):
    change(club, site_name="", email="")
    page = PrivacyPageFactory()
    editor = ClubUserFactory(is_staff=True)
    assert missing(editor) == ""

    group = Group.objects.create(name="Privacy writers")
    GroupPagePermission.objects.create(group=group, page=page, permission_type="change")
    editor = type(editor).objects.get(pk=editor.pk)
    editor.groups.add(group)

    assert "no text of the club" in missing(editor)
    assert "name of the club" not in missing(editor)


def test_the_reminder_is_on_the_home_page_of_the_admin(club, settings):
    settings.STAFF_TWO_STEP = "optional"
    change(club, email="")
    page = PrivacyPageFactory()
    browser = Client()
    browser.force_login(ClubUserFactory(is_staff=True, is_superuser=True))

    html = browser.get(reverse("wagtailadmin_home")).text

    assert "The privacy page is not complete" in html
    assert reverse("wagtailadmin_pages:edit", args=[page.pk]) in html
