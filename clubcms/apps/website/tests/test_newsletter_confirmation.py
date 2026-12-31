"""Nobody gets the newsletter before confirming the address with the link of an email."""

import re
import time
from datetime import timedelta
from importlib import import_module
from threading import Event

import pytest
from django.apps import apps
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.core.mail import EmailMessage
from django.db import connection, transaction
from django.db.migrations.loader import MigrationLoader
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.module_loading import import_string
from wagtail.models import Page, Site

from apps.core.schedules import JOBS
from apps.factories import (
    ClubUserFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.members.forms import PrivacySettingsForm, RegistrationForm
from apps.website.models import (
    HomePage,
    LastRun,
    NewsletterCategory,
    NewsletterDelivery,
    NewsletterPage,
    NewsletterSubscription,
)
from apps.website.services_newsletter import send_newsletter

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

ADDRESS = "ada@example.org"
BEFORE = "0050_remove_right_to_vote"
NAME = "0051_newsletter_confirmation"
LAST_RUN = "0055_lastrun"


@pytest.fixture
def page():
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="confirmation-home"))
    Site.objects.filter(is_default_site=True).update(root_page=home)
    Site.clear_site_root_paths_cache()
    return home.add_child(instance=NewsletterPage(title="Newsletter", slug="newsletter"))


@pytest.fixture
def subscribe(client, page, settings):
    """Send the form of the page and return the answer: status, address, messages."""
    settings.WAGTAILADMIN_BASE_URL = ""

    def _subscribe(email=ADDRESS, ip="203.0.113.7", **data):
        url = f"{page.url}subscribe/"
        form = {"email": email, "form_ts": str(int(time.time()) - 60), **data}
        response = client.post(url, form, REMOTE_ADDR=ip)
        messages = [(m.level, str(m)) for m in get_messages(response.wsgi_request)]
        client.get(url)  # shows the message, so that the next answer has only its own
        return response.status_code, response.get("Location"), messages

    return _subscribe


def ran(days):
    """The daily job ran some days ago."""
    LastRun.objects.update_or_create(
        job="newsletter-addresses", defaults={"at": timezone.now() - timedelta(days=days)}
    )


@pytest.fixture(autouse=True)
def job_ran_yesterday(request):
    if "in_threads" not in request.fixturenames:  # it would wait for this transaction
        ran(1)


def link_in(email):
    return re.search(r"\S*/newsletter/confirm/\S+", email.body).group()


def pending(email=ADDRESS, days_left=30, **fields):
    """Asked for the newsletter and did not confirm."""
    return NewsletterSubscriptionFactory(
        email=email,
        **{
            "is_active": False,
            "confirmed_at": None,
            "confirm_by": timezone.now() + timedelta(days=days_left),
            **fields,
        },
    )


def from_before(email=ADDRESS, **fields):
    """Subscribed before the site asked for a confirmation."""
    return pending(email, is_active=True, **fields)


# ---------------------------------------------------------------------------
# One email with a link, and nothing else until then
# ---------------------------------------------------------------------------


def test_who_subscribes_gets_one_email_with_a_link(subscribe, mailoutbox):
    status, _url, messages = subscribe()

    assert status == 302
    assert "until you confirm" in messages[0][1].lower()
    (email,) = mailoutbox
    assert email.to == [ADDRESS]
    assert link_in(email)
    assert ADDRESS not in link_in(email)
    subscription = NewsletterSubscription.objects.get()
    assert not subscription.is_active
    assert subscription.confirmed_at is None
    left = subscription.confirm_by - timezone.now()
    assert timedelta(days=29, hours=23) < left <= timedelta(days=30)


@pytest.mark.parametrize("make", [pending, from_before])
def test_who_did_not_confirm_gets_no_newsletter(make, mailoutbox):
    make()
    confirmed = NewsletterSubscriptionFactory()

    assert send_newsletter(NewsletterFactory().pk) == {"sent": 1, "failed": 0}

    assert [email.to for email in mailoutbox] == [[confirmed.email]]


def test_a_newsletter_that_was_already_leaving_skips_them(mailoutbox):
    """The recipients were written down before the update."""
    newsletter = NewsletterFactory(status="sending", progress_at=timezone.now())
    delivery = NewsletterDelivery.objects.create(
        newsletter=newsletter, subscription=from_before()
    )

    send_newsletter(newsletter.pk)

    delivery.refresh_from_db()
    assert delivery.status == "skipped"
    assert not mailoutbox


@pytest.mark.parametrize("make", [pending, from_before])
def test_who_did_not_confirm_does_not_read_the_private_archive(client, page, make):
    make()
    newsletter = NewsletterFactory(status="sent", sent_at=timezone.now(), is_public=False)
    client.force_login(ClubUserFactory(email=ADDRESS))

    assert newsletter.subject not in client.get(page.url).content.decode()
    assert client.get(f"{page.url}{newsletter.pk}/").status_code == 404


# ---------------------------------------------------------------------------
# The link
# ---------------------------------------------------------------------------


def test_opening_the_link_does_not_confirm(client, subscribe, mailoutbox):
    """Mail filters open the links. Only the button confirms."""
    subscribe()
    url = link_in(mailoutbox[0])

    html = client.get(url).content.decode()

    assert "a***@example.org" in html and ADDRESS not in html
    assert '<button type="submit"' in html
    assert NewsletterSubscription.objects.get().confirmed_at is None

    html = client.post(url).content.decode()

    subscription = NewsletterSubscription.objects.get()
    assert subscription.is_active and subscription.confirmed_at
    assert subscription.confirm_by is None
    assert "a***@example.org" in html
    assert len(mailoutbox) == 1
    # Now the newsletter arrives.
    assert send_newsletter(NewsletterFactory().pk)["sent"] == 1


def test_the_button_works_only_on_the_page(subscribe, mailoutbox):
    subscribe()

    response = Client(enforce_csrf_checks=True).post(link_in(mailoutbox[0]))

    assert response.status_code == 403
    assert NewsletterSubscription.objects.get().confirmed_at is None


def test_the_topics_count_only_after_the_confirmation(client, subscribe, mailoutbox):
    """Anybody can write the address of somebody else in the form."""
    news, events = (
        NewsletterCategory.objects.create(name=name, slug=name)
        for name in ("news", "events")
    )
    subscription = NewsletterSubscriptionFactory(email=ADDRESS)
    subscription.categories.set([news])

    subscribe(categories=[events.pk])
    assert list(subscription.categories.all()) == [news]

    client.post(link_in(mailoutbox[0]))
    assert list(subscription.categories.all()) == [events]


def test_who_confirms_knows_which_topics_change(client, subscribe, mailoutbox):
    """A stranger can choose the topics in the form, the owner of the address decides."""
    news, events, rides = (
        NewsletterCategory.objects.create(name=name, slug=name)
        for name in ("Club news", "Events", "Rides & more")
    )
    subscription = NewsletterSubscriptionFactory(email=ADDRESS)
    subscription.categories.set([news])

    subscribe(categories=[events.pk, rides.pk])
    subscribe()

    chosen, without_a_choice = mailoutbox
    assert "Topics: Events, Rides & more" in chosen.body
    assert "Topics" not in without_a_choice.body
    # The page can tell more than the email: only the owner of the address opens it.
    html = client.get(link_in(chosen)).content.decode()
    assert "Topics: Events, Rides &amp; more" in html
    assert "They replace the ones you have now: Club news" in html
    html = client.get(link_in(without_a_choice)).content.decode()
    assert "Topics: Club news" in html
    assert "They replace" not in html

    client.post(link_in(without_a_choice))
    assert list(subscription.categories.all()) == [news]


def test_without_a_choice_a_new_subscriber_gets_the_default_topics(
    client, subscribe, mailoutbox
):
    default = NewsletterCategory.objects.create(name="n", slug="n", is_default=True)
    NewsletterCategory.objects.create(name="e", slug="e")

    subscribe()
    client.post(link_in(mailoutbox[0]))

    assert list(NewsletterSubscription.objects.get().categories.all()) == [default]


def test_who_left_comes_back_only_after_the_confirmation(client, subscribe, mailoutbox):
    subscription = NewsletterSubscriptionFactory(
        email=ADDRESS, is_active=False, unsubscribed_at=timezone.now()
    )

    subscribe()
    subscription.refresh_from_db()
    assert not subscription.is_active

    client.post(link_in(mailoutbox[0]))
    subscription.refresh_from_db()
    assert subscription.is_active and subscription.unsubscribed_at is None


def test_a_wrong_link_confirms_nobody(client, subscribe, mailoutbox):
    subscribe()
    url = link_in(mailoutbox[0])
    subscription = NewsletterSubscription.objects.get()
    # The link of an address does not confirm the one that took its place.
    subscription.email = "bob@example.org"
    subscription.save()

    for wrong in (url, url[:-3] + "xx/", url.replace(":", "-")):
        html = client.post(wrong).content.decode()
        assert "This link is not valid" in html
        assert "***" not in html
    subscription.refresh_from_db()
    assert subscription.confirmed_at is None


def test_the_link_survives_a_new_key(client, subscribe, mailoutbox, settings):
    settings.SECRET_KEY = "the key of before"
    subscribe()
    url = link_in(mailoutbox[0])

    settings.SECRET_KEY = "the new key"
    assert "This link is not valid" in client.get(url).content.decode()
    settings.SECRET_KEY_FALLBACKS = ["the key of before"]
    client.post(url)

    assert NewsletterSubscription.objects.get().confirmed_at


def test_the_link_of_a_deleted_address_says_what_to_do(client, page, subscribe, mailoutbox):
    subscribe()
    NewsletterSubscription.objects.all().delete()

    html = client.get(link_in(mailoutbox[0])).content.decode()

    assert "This link is not valid" in html
    assert f"{page.url}subscribe/" in html


# ---------------------------------------------------------------------------
# Who is subscribed is private, and nobody can flood an address
# ---------------------------------------------------------------------------


def test_the_answer_is_the_same_for_every_address(subscribe, mailoutbox):
    NewsletterSubscriptionFactory(email="active@example.org")
    NewsletterSubscriptionFactory(
        email="gone@example.org", is_active=False, unsubscribed_at=timezone.now()
    )
    pending("pending@example.org")
    from_before("before@example.org")
    names = ["active", "gone", "pending", "before", "new"]

    answers = [
        subscribe(f"{name}@example.org", ip=f"203.0.113.{number}")
        for number, name in enumerate(names)
    ]

    assert all(answer == answers[0] for answer in answers)
    assert len(answers[0][2]) == 1
    # One email each, also to who is already subscribed: the time tells nothing either.
    assert [email.to for email in mailoutbox] == [[f"{n}@example.org"] for n in names]
    assert len({email.body.replace(link_in(email), "") for email in mailoutbox}) == 1


def test_an_address_gets_a_few_emails_a_day_whoever_asks(subscribe, mailoutbox):
    answers = [
        subscribe(address, ip=f"203.0.113.{number}")
        for number, address in enumerate([ADDRESS, ADDRESS.upper()] * 3)
    ]

    assert len(mailoutbox) == 3
    assert all(answer == answers[0] for answer in answers)
    subscribe("bob@example.org")
    assert len(mailoutbox) == 4


def test_an_address_gets_six_emails_in_thirty_days(subscribe, mailoutbox, monkeypatch):
    now, days = time.time, [0]
    monkeypatch.setattr(time, "time", lambda: now() + days[0] * 86400)

    def ask(day):
        days[0] = day
        answers = [subscribe(ip=f"203.0.113.{number}") for number in range(4)]
        assert all(answer == answers[0] and answer[0] == 302 for answer in answers)
        return len(mailoutbox)

    assert [ask(day) for day in (0, 2, 4, 20, 31)] == [3, 6, 6, 6, 9]


def test_a_visitor_can_ask_five_times_an_hour(subscribe, mailoutbox):
    for number in range(5):
        assert subscribe(f"rider{number}@example.org")[0] == 302

    status, _url, messages = subscribe("rider5@example.org")

    assert (status, messages) == (200, [])
    assert len(mailoutbox) == 5
    assert not NewsletterSubscription.objects.filter(email="rider5@example.org").exists()
    assert subscribe("rider5@example.org", ip="203.0.113.8")[0] == 302


def test_the_page_says_if_the_email_did_not_leave(client, page, monkeypatch, caplog):
    def fail(self, *args, **kwargs):
        raise TimeoutError(f"no answer for {ADDRESS}")

    monkeypatch.setattr(EmailMessage, "send", fail)
    data = {"email": ADDRESS, "form_ts": str(int(time.time()) - 60)}

    response = client.post(f"{page.url}subscribe/", data)

    assert response.status_code == 200
    assert "was not sent because of a problem on our side" in response.content.decode()
    assert "TimeoutError" in caplog.text and ADDRESS not in caplog.text


def test_a_demo_site_promises_no_email(client, page, subscribe, settings):
    promise = "We send you an email with a link to confirm"
    assert promise in client.get(f"{page.url}subscribe/").content.decode()

    settings.DEMO_SITE = True

    _status, _url, ((_level, message),) = subscribe()
    assert "it sends no emails" in message
    assert "link to confirm" not in message
    assert promise not in client.get(f"{page.url}subscribe/").content.decode()


# ---------------------------------------------------------------------------
# 30 days
# ---------------------------------------------------------------------------


def test_the_daily_job_deletes_who_did_not_confirm(caplog):
    kept = [
        NewsletterSubscriptionFactory(),
        # Left the newsletter before the update: nothing to confirm.
        NewsletterSubscriptionFactory(is_active=False, confirmed_at=None),
        pending("in-time@example.org", days_left=1),
    ]
    pending("late@example.org", days_left=0)
    from_before("before@example.org", days_left=0)
    job = JOBS["cleanup-newsletter-addresses"]

    with caplog.at_level("INFO"):
        assert import_string(job.func)() == {"deleted": 2}

    assert job.at and job.weekday is None
    assert set(NewsletterSubscription.objects.all()) == set(kept)
    assert "@example.org" not in caplog.text


def days_left(subscription):
    subscription.refresh_from_db()
    left = subscription.confirm_by - timezone.now() + timedelta(minutes=1)
    return left.days


@pytest.mark.parametrize("off, expected", [(40, [30, 30, 30]), (10, [7, 15, 30])])
def test_the_days_while_the_site_is_off_do_not_count(off, expected):
    """Also after an old copy of the database is restored."""
    job = import_string(JOBS["cleanup-newsletter-addresses"].func)
    overdue = from_before("before@example.org", days_left=-3)
    waiting = pending("pending@example.org", days_left=5)
    recent = pending("recent@example.org", days_left=29)  # asked while the worker was off
    left = NewsletterSubscriptionFactory(is_active=False, confirmed_at=None)
    ran(off)

    assert job() == {"deleted": 0}
    assert [days_left(row) for row in (overdue, waiting, recent)] == expected

    # The dates move once.
    assert job() == {"deleted": 0}
    assert [days_left(row) for row in (overdue, waiting, recent)] == expected
    left.refresh_from_db()
    assert left.confirm_by is None


def test_without_a_known_run_nobody_is_deleted_at_once():
    overdue = from_before(days_left=-3)
    LastRun.objects.all().delete()

    assert import_string(JOBS["cleanup-newsletter-addresses"].func)() == {"deleted": 0}

    assert days_left(overdue) == 27


@pytest.mark.parametrize("form", [RegistrationForm, PrivacySettingsForm])
def test_the_box_of_the_account_promises_no_newsletter(form):
    """It subscribes nobody: only the newsletter page does."""
    text = str(form().fields["newsletter"].help_text)

    assert "does not subscribe you" in text
    assert "newsletter page" in text


def test_the_update_starts_to_count():
    """The site can also be off between the update and the first run."""
    LastRun.objects.all().delete()
    migration = import_module(f"apps.website.migrations.{LAST_RUN}")

    migration.start_to_count(apps, None)

    assert timezone.now() - LastRun.objects.get().at < timedelta(minutes=1)


@pytest.fixture
def late(in_threads, monkeypatch):
    """An address that the daily job is about to delete, visible to other connections."""
    # The switch of this test is in a transaction that the other connections wait for.
    monkeypatch.setattr("apps.website.services_subscription.is_on", lambda function: True)
    in_threads(lambda: ran(1))
    in_threads(lambda: pending("parallel@example.org", days_left=0))
    yield NewsletterSubscription.objects.get(email="parallel@example.org")
    in_threads(lambda: NewsletterSubscription.objects.all().delete())


def test_who_confirms_while_the_job_runs_stays(late, in_threads):
    ready = Event()

    def confirm():
        with transaction.atomic():
            NewsletterSubscription.objects.get(pk=late.pk).confirm([])
            ready.set()
            time.sleep(1)  # the job starts now, and must wait for the end

    def job():
        ready.wait(10)
        return import_string(JOBS["cleanup-newsletter-addresses"].func)()

    _none, result = in_threads(confirm, job)

    assert result == {"deleted": 0}
    assert NewsletterSubscription.objects.get(pk=late.pk).receives


def test_who_confirms_while_the_address_disappears_sees_the_page(
    client, monkeypatch, settings
):
    settings.WAGTAILADMIN_BASE_URL = ""
    subscription = pending()
    url = subscription.get_confirmation_url()
    read = NewsletterSubscription.from_confirmation_token

    def read_and_lose(pk, token):
        found = read(pk, token)
        NewsletterSubscription.objects.filter(pk=pk).delete()
        return found

    monkeypatch.setattr(NewsletterSubscription, "from_confirmation_token", read_and_lose)

    response = client.post(url)

    assert response.status_code == 200
    html = response.content.decode()
    assert "This link is not valid" in html
    assert "Subscription confirmed" not in html


def test_a_new_request_starts_the_30_days_again(subscribe):
    subscription = pending(days_left=1)

    subscribe()

    subscription.refresh_from_db()
    assert subscription.confirm_by > timezone.now() + timedelta(days=29)


def test_the_unsubscribe_link_works_after_the_address_is_deleted(client, settings):
    settings.WAGTAILADMIN_BASE_URL = ""
    subscription = from_before()
    url = subscription.get_unsubscribe_url()

    assert "Confirm unsubscribe" in client.get(url).content.decode()
    subscription.delete()

    for response in (client.get(url), client.post(url)):
        html = response.content.decode()
        assert "may already be off our list" in html


# ---------------------------------------------------------------------------
# The update
# ---------------------------------------------------------------------------


def test_the_update_gives_30_days_to_who_was_subscribed():
    migration = MigrationLoader(connection).get_migration("website", NAME)
    before = MigrationLoader(connection).project_state(("website", BEFORE))
    active = NewsletterSubscriptionFactory(
        email=ADDRESS, subscribed_at=timezone.now() - timedelta(days=900)
    )
    left = NewsletterSubscriptionFactory(is_active=False, unsubscribed_at=timezone.now())
    connection.check_constraints()

    with connection.schema_editor() as editor:
        migration.unapply(before.clone(), editor)
    with connection.schema_editor() as editor:
        migration.apply(before.clone(), editor)

    active.refresh_from_db()
    left.refresh_from_db()
    assert active.is_active and active.confirmed_at is None
    assert timedelta(days=29, hours=23) < active.confirm_by - timezone.now()
    assert (left.confirmed_at, left.confirm_by) == (None, None)


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------


@pytest.fixture
def staff():
    def _staff(*permissions):
        user = ClubUserFactory(is_staff=True)
        user.user_permissions.set(
            Permission.objects.filter(codename__in=["access_admin", *permissions])
        )
        client = Client()
        client.force_login(user)
        return client

    return _staff


def test_the_panel_says_how_many_addresses_disappear_and_when(staff):
    for number in range(3):
        from_before(f"rider{number}@example.org", days_left=12)
    from_before("other@example.org", days_left=20)
    pending("new@example.org", days_left=5)  # got an email: nothing to do
    NewsletterSubscriptionFactory()
    client = staff("view_newslettersubscription")

    html = client.get(reverse("wagtailadmin_home")).content.decode()

    now = timezone.localtime()
    notice = html[html.index("Newsletter addresses without a confirmation") :]
    days = [date_format(now + timedelta(days=days), "DATE_FORMAT") for days in (12, 20, 5)]
    lines = re.findall(r"<li>\s*(.*?)\s*</li>", notice.split("</ul>")[0], re.S)
    assert lines == [f"{days[0]}: 3", f"{days[1]}: 1"]
    assert reverse("newslettersubscription:index") in notice


def test_the_panel_says_nothing_to_the_others(staff):
    title = "Newsletter addresses without a confirmation"
    home = reverse("wagtailadmin_home")
    assert title not in staff("view_newslettersubscription").get(home).content.decode()

    from_before()

    assert title in staff("view_newslettersubscription").get(home).content.decode()
    assert title not in staff("change_sitesettings").get(home).content.decode()


def test_staff_cannot_subscribe_somebody(staff):
    """An address enters the list only from the site, and with a confirmation."""
    subscription = from_before()
    client = staff(
        "add_newslettersubscription",
        "change_newslettersubscription",
        "delete_newslettersubscription",
    )

    assert client.get(reverse("newslettersubscription:index")).status_code == 200
    data = {"email": "bob@example.org", "is_active": "on"}
    client.post(reverse("newslettersubscription:add"), data)
    client.post(reverse("newslettersubscription:edit", args=[subscription.pk]), data)

    subscription = NewsletterSubscription.objects.get()
    assert (subscription.email, subscription.confirmed_at) == (ADDRESS, None)


def test_staff_can_only_switch_a_subscription_off(staff):
    subscription = NewsletterSubscriptionFactory(email=ADDRESS)
    client = staff("change_newslettersubscription")
    url = reverse("newslettersubscription:edit", args=[subscription.pk])

    client.post(url, {})
    subscription.refresh_from_db()
    assert not subscription.is_active and subscription.unsubscribed_at

    # Who left comes back only with a new confirmation.
    left = subscription.unsubscribed_at
    html = client.get(url).content.decode()
    assert "Only the person can switch it on again" in html
    client.post(url, {"is_active": "on"})
    subscription.refresh_from_db()
    assert not subscription.is_active and subscription.unsubscribed_at == left


def test_the_sending_page_counts_only_who_confirmed(admin_client):
    from_before()
    newsletter = NewsletterFactory()
    url = reverse("newsletter_send", args=[newsletter.pk])

    assert admin_client.get(url).context["subscriber_count"] == 0
    NewsletterSubscriptionFactory()
    assert admin_client.get(url).context["subscriber_count"] == 1
