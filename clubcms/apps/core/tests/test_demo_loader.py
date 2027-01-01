"""Loading the demo writes to nobody and keeps the superusers."""

import re

import pytest
from bs4 import BeautifulSoup
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from django_q.models import OrmQ
from django_q.tasks import async_task
from wagtail.models import Site

from apps.core.demo import data_en, data_it
from apps.core.secret_field import MARK
from apps.factories import (
    ClubUserFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.federation.models import FederatedClub
from apps.members.models import ClubUser
from apps.mutual_aid.areas import public_areas
from apps.mutual_aid.models import MutualAidPage
from apps.notifications.models import NotificationQueue
from apps.notifications.services import create_notification
from apps.notifications.tasks import process_notification_queue, send_daily_digest
from apps.website import functions
from apps.website.models import (
    Footer,
    NewsPage,
    PaymentSettings,
    SaleConditionsPage,
    SiteSettings,
)
from apps.website.models.newsletter import SentNewsletter
from apps.website.services_newsletter import send_newsletter, send_scheduled_newsletters

pytestmark = pytest.mark.django_db


@pytest.fixture()
def load_demo():
    call_command("build_demo_db", verbosity=0)

    def load():
        call_command("load_demo", "--lang=en", "--primary", "--flush", "--apply")
        call_command("load_demo", "--lang=it", "--apply")

    return load


def run_the_worker():
    """Everything that sends, also the jobs in the queue."""
    for job in OrmQ.objects.all():
        assert job.task["func"] == "apps.website.services_newsletter.send_newsletter"
        send_newsletter(*job.task["args"], **job.task["kwargs"])
    process_notification_queue()
    send_daily_digest()
    send_scheduled_newsletters()


@pytest.mark.parametrize("data", [data_en.DATA, data_it.DATA], ids=["en", "it"])
def test_the_privacy_page_cites_no_law_and_no_legal_form(data):
    """The program writes no legal texts, and a club copies this one."""
    (page,) = [page for page in data["pages"] if page["page_type"] == "privacy"]
    text = repr(page["fields"])

    assert "Moto Club Aquile Rosse" in text
    assert not re.search(
        r"\b(GDPR|\d+/\d+|ASD|APS|Regulation|Regolamento|law|legal|legge|legislation|normativa"
        r"|controller|titolare|interessato)\b",
        text,
        re.IGNORECASE,
    )


@pytest.mark.parametrize(
    "data, example, note",
    [(data_en.DATA, "example", "(For a club"), (data_it.DATA, "esempio", "(Per il club")],
    ids=["en", "it"],
)
def test_the_conditions_of_sale_are_an_example_and_cite_no_law(data, example, note):
    (page,) = [page for page in data["pages"] if page["page_type"] == "sale_conditions"]
    body = BeautifulSoup(page["fields"]["body"], "html.parser")

    assert example in page["title"]
    assert example in body.p.text
    assert not re.search(r"\b(GDPR|\d+/\d+|law|legal|legge|normativa|art)\b", body.text, re.IGNORECASE)
    # What a club owes to who withdraws is not for the program to say
    assert [p.text[-1] for p in body.find_all("p") if p.text.startswith(note)] == [")"]


def test_a_visitor_of_the_demo_can_register_for_an_event_with_a_price(load_demo, client):
    """Without conditions of sale nobody could, in the language of the page."""
    addresses = {
        "/en/events/orobie-tour/": "/en/conditions-of-sale/",
        "/it/eventi/tour-orobie/": "/it/condizioni-di-vendita/",
    }

    def accepted():
        found = {}
        for event in addresses:
            form = BeautifulSoup(client.get(f"{event}register/").content, "html.parser")
            [link] = form.select('label[for="id_accept_terms"] a')
            found[event] = link["href"]
        return found

    load_demo()
    assert accepted() == addresses
    for conditions in addresses.values():
        assert "Moto Club Aquile Rosse" in client.get(conditions).text
        footer = BeautifulSoup(client.get(conditions).content, "html.parser").select_one("footer")
        assert footer.select(f'a[href="{conditions}"]')

    for language in ("en", "it"):
        call_command("load_demo", f"--lang={language}", "--apply")
    assert accepted() == addresses
    assert SaleConditionsPage.objects.count() == 2


@pytest.mark.parametrize("data", [data_en.DATA, data_it.DATA], ids=["en", "it"])
def test_the_club_of_the_demo_has_no_legal_form(data):
    assert not re.findall(
        r"\b(?:ASD|APS|SSD|amateur sports|sportiv\w+\s+dilettantistic\w+|dilettantistic\w+)\b",
        repr(data),
    )


@pytest.mark.parametrize("data", [data_en.DATA, data_it.DATA], ids=["en", "it"])
def test_the_addresses_of_the_demo_belong_to_nobody(data):
    """A visitor can write to them, and the contact form does it for the visitor."""
    domains = set(re.findall(r"[\w.+-]+@([\w.-]+\w)", repr(data)))

    assert domains == {"example.com"}


def test_the_contact_form_of_the_demo_writes_to_nobody(load_demo):
    load_demo()

    recipients = {*SiteSettings.objects.values_list("email", flat=True)}
    recipients |= {*Footer.objects.values_list("email", flat=True)}
    recipients |= {*SiteSettings.objects.values_list("messages_email", flat=True)}
    assert recipients == {"info@example.com", "messages@example.com"}


BUTTONS = {
    "/en/": {"Upcoming Events": "/en/events/", "Become a Member": "/en/membership/"},
    "/it/": {"Prossimi Eventi": "/it/eventi/", "Diventa Socio": "/it/diventa-socio/"},
    "/en/contact/": {"Join Now": "/en/membership/"},
    "/it/contatti/": {"Iscriviti Ora": "/it/diventa-socio/"},
}


def test_the_buttons_of_the_first_photo_and_of_the_contacts(load_demo, client):
    """A button without a page is not shown. The live demo loads its data again and again."""

    def shown():
        found = {}
        for url in BUTTONS:
            main = BeautifulSoup(client.get(url).content, "html.parser").main
            links = main.select(".block-hero-banner__actions a, .page-contact__cta-btn")
            found[url] = {link.get_text(strip=True): link["href"] for link in links}
        return found

    load_demo()
    assert shown() == BUTTONS
    assert {client.get(url).status_code for links in BUTTONS.values() for url in links.values()} == {200}

    load_demo()
    assert shown() == BUTTONS

    for language in ("en", "it"):
        call_command("load_demo", f"--lang={language}", "--apply")
    assert shown() == BUTTONS


def test_the_demo_shows_roadside_help_here_and_at_the_partners(load_demo):
    load_demo()

    areas = [row for club in FederatedClub.objects.all() for row in club.aid_areas]
    assert {row["members"] for row in areas} == {None, 3, 4}
    assert {"area": "Bergamo", "members": 4} in public_areas()


@pytest.mark.parametrize("data", [data_en.DATA, data_it.DATA], ids=["en", "it"])
def test_some_helpers_of_the_demo_have_a_pin_and_some_do_not(data):
    helpers = [row for row in data["members"] if row.get("aid_available")]
    pins = [row for row in helpers if row.get("aid_exact_position")]

    assert 0 < len(pins) < len(helpers)
    assert all(row["aid_coordinates"] for row in pins)


def test_the_map_of_the_demo_shows_somebody(client, load_demo):
    load_demo()
    client.force_login(ClubUserFactory(membership_expiry=timezone.localdate()))
    page = MutualAidPage.objects.live().first()

    pins = client.get(page.url + page.reverse_subpage("helpers_api")).json()["helpers"]
    assert {pin["city"] for pin in pins if "lat" in pin} == {"Bergamo", "Lecco"}


def test_nobody_hears_about_the_demo(load_demo):
    ClubUserFactory(email="member@example.com", news_updates=True)
    ClubUserFactory(email="digest@example.com", news_updates=True, digest_frequency="daily")
    NewsletterSubscriptionFactory(email="subscriber@example.com")

    load_demo()
    assert not OrmQ.objects.exists()
    run_the_worker()

    assert mail.outbox == []
    assert NewsPage.objects.exists()


def test_demo_news_saved_again_are_not_announced(load_demo):
    NewsletterSubscriptionFactory()
    load_demo()

    page = NewsPage.objects.filter(locale__language_code="en").first()
    page.save_revision().publish()
    run_the_worker()

    assert mail.outbox == []


def test_the_newsletters_of_the_club_stay_in_the_queue(load_demo):
    newsletter = NewsletterFactory()
    subscriber = NewsletterSubscriptionFactory()
    async_task("apps.website.services_newsletter.send_newsletter", newsletter.pk)

    load_demo()

    assert [job.task["args"] for job in OrmQ.objects.all()] == [(newsletter.pk,)]
    assert SentNewsletter.objects.get(pk=newsletter.pk).status == "draft"
    run_the_worker()
    assert [email.to for email in mail.outbox] == [[subscriber.email]]


def test_notifications_work_again_after_the_load(load_demo):
    load_demo()
    NotificationQueue.objects.all().delete()

    create_notification("news_published", "Ride", "Body", recipients=[ClubUserFactory()])

    assert NotificationQueue.objects.exists()


def test_the_demo_shows_every_function(load_demo):
    call_command("load_demo", "--lang=en", "--primary", "--flush", "--apply")
    payments = PaymentSettings.for_site(Site.objects.get(is_default_site=True))
    assert payments.available_providers == ["bank_transfer"]
    payments.stripe_test_secret_key = "sk_test_x"
    payments.save()

    call_command("load_demo", "--lang=it", "--apply")

    site_settings = SiteSettings.objects.get()
    assert all(getattr(site_settings, name) for name in functions.ALL)
    # PayPal has no keys, so nobody could pay with it.
    assert PaymentSettings.objects.get().available_providers == ["stripe", "bank_transfer"]


@pytest.mark.parametrize("language", ["en", "it"])
def test_the_demo_says_where_its_code_is(load_demo, client, language):
    load_demo()

    page = BeautifulSoup(client.get(f"/{language}/").content, "html.parser")

    links = page.select(".github-ribbon, .site-footer__github")
    assert [link["href"] for link in links] == ["https://github.com/bertalan/clubs_cms"] * 2


def test_the_demo_does_not_touch_the_bank_account_of_a_club(load_demo):
    load_demo()
    payments = PaymentSettings.for_site(Site.objects.get(is_default_site=True))
    payments.bank_iban = "DE89370400440532013000"
    payments.bank_transfer_enabled = False
    payments.save()

    call_command("load_demo", "--lang=en", "--primary", "--apply")

    payments = PaymentSettings.objects.get()
    assert (payments.bank_iban, payments.bank_transfer_enabled) == ("DE89370400440532013000", False)


@pytest.mark.parametrize("language, address", [("en", "/en/registrations/"), ("it", "/it/iscrizioni/")])
def test_a_member_of_the_demo_finds_the_registrations(load_demo, client, language, address):
    load_demo()
    client.force_login(ClubUserFactory())

    menu = BeautifulSoup(client.get(f"/{language}/").content, "html.parser").select(
        ".site-nav__user-menu a"
    )
    page = client.get(address, follow=True)

    assert not [link for link in menu if link["href"] in ("", "#")]
    assert f"{address}my-registrations/" in [link["href"] for link in menu]
    assert page.redirect_chain[-1][0] == f"{address}my-registrations/"
    assert page.status_code == 200


def test_a_superuser_with_a_demo_name_stays(load_demo):
    admin = ClubUserFactory(username="demo_admin", is_superuser=True, is_staff=True)
    ClubUserFactory(username="demo_somebody")

    load_demo()

    assert ClubUser.objects.filter(pk=admin.pk, is_superuser=True).exists()
    assert not ClubUser.objects.filter(username="demo_somebody").exists()


def test_the_demo_writes_no_key_in_clear(load_demo):
    call_command("load_demo", "--lang=en", "--primary", "--flush", "--apply")
    SiteSettings.objects.update(captcha_secret_key="the-key-of-the-captcha")

    call_command("load_demo", "--lang=it", "--apply")  # it saves the settings again

    with connection.cursor() as cursor:
        cursor.execute("SELECT inbound_secret FROM federation_federatedclub")
        secrets = [secret for (secret,) in cursor.fetchall()]
        cursor.execute("SELECT captcha_secret_key FROM website_sitesettings")
        secrets += [secret for (secret,) in cursor.fetchall()]
    assert len(secrets) > 1
    assert all(secret.startswith(MARK) for secret in secrets)
    assert SiteSettings.objects.get().captcha_secret_key == "the-key-of-the-captcha"
