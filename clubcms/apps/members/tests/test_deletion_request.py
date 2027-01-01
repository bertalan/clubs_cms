"""A member asks for the deletion of the account, and nothing goes before staff confirm."""

from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth.models import Group, Permission
from django.core.files.base import ContentFile
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page, Site
from wagtail.search.index import RelatedFields, get_indexed_models
from wagtail.users.models import UserProfile
from wagtail_localize.models import TranslationSource

from apps.core.email_links import complete_address
from apps.core.schedules import JOBS
from apps.events import cancellations
from apps.events.models import EventRegistration, LatePayment
from apps.factories import (
    AidRequestFactory,
    ClubUserFactory,
    ContactMessageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    NewsletterSubscriptionFactory,
    ProductFactory,
)
from apps.members import deletion
from apps.members.models import ClubUser, DeletionRequest, MembersAreaPage, MembershipRequest
from apps.mutual_aid.models import AidRequest
from apps.notifications.models import NotificationQueue
from apps.website.models import (
    ContactMessage,
    NewsIndexPage,
    NewsletterSubscription,
    NewsPage,
    PartnerPage,
    SiteSettings,
)

pytestmark = pytest.mark.django_db

PASSWORD = "a-long-Password-81"
ASK = "data/deletion/"
WITHDRAW = "data/deletion/withdraw/"


@pytest.fixture(autouse=True)
def english(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.email = "club@example.org"
    site_settings.save()


@pytest.fixture
def area():
    return Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )


@pytest.fixture
def ada():
    user = ClubUserFactory(username="ada", email="ada@example.org", first_name="Ada", last_name="Rossi")
    user.set_password(PASSWORD)
    user.save()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


@pytest.fixture
def boss():
    return ClubUserFactory(username="boss", email="boss@example.org", is_staff=True, is_superuser=True)


@pytest.fixture
def signed_in(client, ada, area):
    """After the password, which counts for five minutes."""
    client.force_login(ada)
    client.post(client.get(area.url + "data/").url, {"password": PASSWORD})
    return client


@pytest.fixture
def panel(boss, settings):
    settings.STAFF_TWO_STEP = "optional"
    browser = Client()
    browser.force_login(boss)
    return browser


def event_in(days, **fields):
    return EventPageFactory(start_date=timezone.now() + timedelta(days=days), **fields)


def confirm(panel, member):
    return panel.post(reverse("members_deletion", args=[member.pk]), follow=True)


def is_there(member):
    return ClubUser.objects.filter(pk=member.pk).exists()


# ── The member ─────────────────────────────────────────────────────────────


def test_a_member_reads_before_that_the_card_number_stays(signed_in, ada, area):
    sentence = "The number of your membership card stays with each payment."
    assert sentence not in signed_in.get(area.url + "data/").text

    ClubUser.objects.filter(pk=ada.pk).update(card_number="RC-2026-0042")

    assert sentence in signed_in.get(area.url + "data/").text


def test_a_member_asks_and_sees_the_state(signed_in, ada, area, boss):
    assert "Ask the club to delete my account" in signed_in.get(area.url + "data/").text

    answer = signed_in.post(area.url + ASK, follow=True)

    assert answer.redirect_chain[0][0] == area.url + "data/#deletion"
    for page in (answer, signed_in.get(area.url + "profile/")):
        assert "you asked the club to delete your account" in page.text
        assert f'action="{area.url}{WITHDRAW}"' in page.text
        assert "Ask the club to delete my account" not in page.text
    assert is_there(ada)
    [notice] = NotificationQueue.objects.filter(recipient=boss)
    assert notice.url == reverse("members_deletion", args=[ada.pk])
    assert "Ada" not in notice.title + notice.body and "ada" not in notice.body


def test_asking_twice_is_one_request_and_one_email(signed_in, area, boss):
    signed_in.post(area.url + ASK)
    signed_in.post(area.url + ASK)

    assert DeletionRequest.objects.count() == 1
    assert NotificationQueue.objects.count() == 1


def test_the_member_gets_an_email_at_once(signed_in, ada, area, mailoutbox):
    """Whoever asked with the password of somebody else must not be able to do it in silence."""
    # No notification reaches this member.
    ClubUser.objects.filter(pk=ada.pk).update(
        email_notifications=False, digest_frequency="weekly", card_number="CARD-81"
    )

    signed_in.post(area.url + ASK)

    [message] = mailoutbox
    assert message.to == ["ada@example.org"]
    assert message.reply_to == ["club@example.org"]
    assert message.subject.startswith("Your request to delete your account on ")
    assert "Ada R." in message.body
    assert "nothing is deleted" in message.body
    assert f"{area.full_url}profile/#data" in message.body
    assert complete_address(reverse("account_change_password")) in message.body
    assert "write to the club: club@example.org" in message.body
    for private in ("Rossi", "ada@example.org", "CARD-81"):
        assert private not in message.subject + message.body


def test_the_member_gets_one_email_for_each_request(signed_in, area, mailoutbox):
    signed_in.post(area.url + ASK)
    signed_in.post(area.url + ASK)
    assert len(mailoutbox) == 1

    signed_in.post(area.url + WITHDRAW)
    assert len(mailoutbox) == 1
    signed_in.post(area.url + ASK)
    assert len(mailoutbox) == 2


@pytest.mark.parametrize("chosen, expected", [("de", "/de/"), ("", "/en/")])
def test_the_email_is_in_the_language_of_the_member(
    signed_in, ada, area, settings, mailoutbox, chosen, expected
):
    """Without a choice it is the one of the page, as for every email that a page asks for."""
    settings.MEMBER_EMAIL_LANGUAGE = "fr"
    ClubUser.objects.filter(pk=ada.pk).update(email_language=chosen)

    signed_in.post(area.url + ASK)

    [message] = mailoutbox
    path = reverse("account_change_password").replace("/en/", expected, 1)
    assert complete_address(path) in message.body


def test_the_request_stays_if_the_email_does_not_leave(
    signed_in, ada, area, boss, monkeypatch, caplog
):
    def broken(self, messages):
        raise OSError("no mail server for ada@example.org")

    monkeypatch.setattr("django.core.mail.backends.locmem.EmailBackend.send_messages", broken)

    answer = signed_in.post(area.url + ASK, follow=True)

    assert "The club has your request" in answer.text
    assert DeletionRequest.objects.filter(user=ada).exists()
    assert NotificationQueue.objects.filter(recipient=boss).count() == 1
    assert "was not sent: OSError" in caplog.text and "ada@" not in caplog.text


def test_a_member_without_an_address_can_ask(signed_in, ada, area, mailoutbox):
    ClubUser.objects.filter(pk=ada.pk).update(email="")

    signed_in.post(area.url + ASK)

    assert DeletionRequest.objects.filter(user=ada).exists() and not mailoutbox


def test_the_member_takes_the_request_back(signed_in, ada, area, panel):
    signed_in.post(area.url + ASK)

    answer = signed_in.post(area.url + WITHDRAW, follow=True)

    assert answer.redirect_chain[0][0] == area.url + "profile/#data"
    assert "You keep your account" in answer.text
    assert not DeletionRequest.objects.exists()
    assert "took the request back" in confirm(panel, ada).text
    assert is_there(ada)


def test_to_ask_again_writes_to_the_staff_again_up_to_a_limit(signed_in, area, boss):
    for _attempt in range(3):
        signed_in.post(area.url + ASK)
        signed_in.post(area.url + WITHDRAW)
    assert NotificationQueue.objects.filter(recipient=boss).count() == 3

    refused = signed_in.post(area.url + ASK, follow=True)

    assert "You asked several times today" in refused.text
    assert not DeletionRequest.objects.exists()


def test_the_site_asks_for_the_password_first(client, ada, area):
    client.force_login(ada)

    asked = client.post(area.url + ASK)

    assert asked.url.startswith(reverse("account_reauthenticate"))
    assert not DeletionRequest.objects.exists()
    client.post(asked.url, {"password": "wrong"})
    assert not DeletionRequest.objects.exists()


def test_a_link_asks_for_nothing_and_takes_nothing_back(signed_in, area):
    signed_in.get(area.url + ASK)
    assert not DeletionRequest.objects.exists()

    signed_in.post(area.url + ASK)
    signed_in.get(area.url + WITHDRAW)
    assert DeletionRequest.objects.exists()


def test_nobody_takes_back_the_request_of_somebody_else(signed_in, ada, area):
    signed_in.post(area.url + ASK)
    other = Client()
    other.force_login(ClubUserFactory())

    other.post(area.url + WITHDRAW)

    assert DeletionRequest.objects.filter(user=ada).exists()


def test_a_shared_demo_account_cannot_ask(client, area, settings):
    settings.DEMO_SITE = True
    client.force_login(ClubUserFactory(username="demo_marco"))

    client.post(area.url + ASK)

    assert not DeletionRequest.objects.exists()


@pytest.mark.parametrize("role", ["staff", "superuser", "group"])
def test_who_works_in_the_admin_cannot_ask(signed_in, ada, area, role):
    give_role(ada, role)

    page = signed_in.get(area.url + "data/")
    signed_in.post(area.url + ASK)

    assert "Your account opens the admin" in page.text
    assert "Ask the club to delete my account" not in page.text
    assert not DeletionRequest.objects.exists()


def give_role(member, role):
    if role == "group":
        group = Group.objects.create(name="Editors of the site")
        group.permissions.add(Permission.objects.get(codename="access_admin"))
        member.groups.add(group)
    else:
        setattr(member, f"is_{role}", True)
        member.save()


# ── The staff ──────────────────────────────────────────────────────────────


def test_the_staff_see_who_asked_and_confirm(ada, panel, boss, mailoutbox):
    deletion.ask(ada)
    mailoutbox.clear()
    page = reverse("members_deletion", args=[ada.pk])
    assert f'href="{page}"' in panel.get(reverse("wagtailadmin_home")).text
    shown = panel.get(page)
    assert "username ada" in shown.text and "Delete the account" in shown.text
    assert is_there(ada)

    answer = confirm(panel, ada)

    assert "The account was deleted. The person gets an email." in answer.text
    assert f'href="{page}"' not in answer.text
    assert not is_there(ada) and not DeletionRequest.objects.exists()
    [message] = mailoutbox
    assert message.to == ["ada@example.org"]
    assert message.reply_to == ["club@example.org"]
    assert "was deleted" in message.subject
    assert "ada" in message.body and "without your name" in message.body


def test_a_double_click_says_that_it_is_done(ada, panel, mailoutbox):
    deletion.ask(ada)
    mailoutbox.clear()
    confirm(panel, ada)

    assert "There is nothing to delete" in confirm(panel, ada).text
    assert len(mailoutbox) == 1


def test_who_did_not_ask_is_not_deleted(ada, panel):
    assert "There is nothing to delete" in confirm(panel, ada).text
    assert is_there(ada)


@pytest.mark.parametrize("role", ["staff", "superuser", "group"])
def test_a_role_given_after_the_request_stops_the_deletion(ada, panel, role):
    deletion.ask(ada)
    give_role(ada, role)

    shown = panel.get(reverse("members_deletion", args=[ada.pk]))
    answer = confirm(panel, ada)

    assert "Delete the account</button>" not in shown.text
    assert "First take its role away" in answer.text
    assert is_there(ada)


def test_only_who_can_delete_a_member_sees_and_confirms(ada, settings):
    settings.STAFF_TWO_STEP = "optional"
    deletion.ask(ada)
    helper = ClubUserFactory(is_staff=True)
    helper.user_permissions.add(
        Permission.objects.get(codename="access_admin"),
        Permission.objects.get(codename="change_clubuser"),
    )
    browser = Client()
    browser.force_login(helper)
    page = reverse("members_deletion", args=[ada.pk])

    assert page not in browser.get(reverse("wagtailadmin_home")).text
    assert browser.get(page).status_code in (302, 403)
    browser.post(page)

    assert is_there(ada)


def test_an_email_that_does_not_leave_does_not_stop_the_deletion(ada, panel, monkeypatch):
    deletion.ask(ada)

    def broken(self, messages):
        raise OSError("no mail server for ada@example.org")

    monkeypatch.setattr("django.core.mail.backends.locmem.EmailBackend.send_messages", broken)

    assert "the email to the person did not leave" in confirm(panel, ada).text
    assert not is_there(ada)


def test_an_error_halfway_deletes_nothing(ada, panel, monkeypatch, mailoutbox):
    registration = EventRegistrationFactory(event=event_in(5), user=ada, status="registered")
    deletion.ask(ada)
    mailoutbox.clear()

    def broken(member, by):
        raise RuntimeError

    monkeypatch.setattr(deletion, "erase", broken)
    with pytest.raises(RuntimeError):
        confirm(panel, ada)

    registration.refresh_from_db()
    assert is_there(ada) and registration.status == "registered" and not mailoutbox


def test_nobody_to_tell_today_means_another_try(ada, monkeypatch):
    request = deletion.ask(ada)
    assert not NotificationQueue.objects.exists()
    boss = ClubUserFactory(is_superuser=True, email="boss@example.org")

    job = JOBS["deletion-requests"]
    assert job.func == "apps.members.deletion.tell_about_waiting" and job.minutes == 60
    deletion.tell_about_waiting()
    deletion.tell_about_waiting()

    [notice] = NotificationQueue.objects.all()
    assert notice.recipient == boss and notice.object_id == str(request.pk)


# ── What goes and what stays ───────────────────────────────────────────────


def test_the_places_at_the_events_to_come_go_to_the_waiting_list(ada, panel):
    event = event_in(5, title="Lake tour", max_attendees=1)
    mine = EventRegistrationFactory(event=event, user=ada, status="registered")
    waiting = EventRegistrationFactory(event=event, user=ClubUserFactory(), status="waitlist")
    deletion.ask(ada)
    assert "The registration for Lake tour" in panel.get(reverse("members_deletion", args=[ada.pk])).text

    confirm(panel, ada)

    waiting.refresh_from_db()
    assert waiting.status in ("registered", "confirmed")
    assert not EventRegistration.objects.filter(pk=mine.pk).exists()


def test_a_price_not_paid_yet_frees_the_place_and_stays_for_the_accounts(ada, panel):
    event = event_in(5, max_attendees=1)
    mine = EventRegistrationFactory(
        event=event, user=ada, status="registered", payment_amount=20, payment_status="pending"
    )
    waiting = EventRegistrationFactory(event=event, user=ClubUserFactory(), status="waitlist")
    deletion.ask(ada)

    confirm(panel, ada)

    mine.refresh_from_db()
    waiting.refresh_from_db()
    assert (mine.user, mine.status, mine.payment_amount) == (None, "cancelled", 20)
    assert waiting.holds_seats


def test_money_for_an_event_to_come_stops_the_deletion(ada, panel):
    """Without the account nobody knows whom to give it back."""
    mine = EventRegistrationFactory(
        event=event_in(5, title="Lake tour"), user=ada, status="confirmed", payment_amount=20, payment_status="paid"
    )
    deletion.ask(ada)

    shown = panel.get(reverse("members_deletion", args=[ada.pk])).text
    assert reverse("eventregistrations:edit", args=[mine.pk]) in shown
    assert "Delete the account</button>" not in shown
    assert "First decide about the refund" in confirm(panel, ada).text
    assert is_there(ada)

    EventRegistration.objects.filter(pk=mine.pk).update(status="cancelled")
    confirm(panel, ada)

    mine.refresh_from_db()
    assert not is_there(ada)
    assert (mine.user, mine.payment_amount, mine.payment_status) == (None, 20, "paid")


def test_money_for_an_event_that_is_over_stays_without_the_name(ada, panel):
    mine = EventRegistrationFactory(
        event=event_in(-20), user=ada, status="confirmed", payment_amount=20, payment_status="paid", notes="No garlic"
    )
    deletion.ask(ada)

    confirm(panel, ada)

    mine.refresh_from_db()
    assert (mine.user, mine.notes, mine.payment_amount, mine.status) == (None, "", 20, "confirmed")


def test_the_staff_read_about_other_people_who_wait(ada, panel):
    other = ClubUserFactory()
    of_other = EventRegistrationFactory(event=event_in(5), user=other, has_passenger=True, passenger_member=ada)
    sent = AidRequestFactory(requester_user=ada, helper=other, status="open")
    received = AidRequestFactory(requester_user=other, helper=ada, status="accepted")
    MembershipRequest.objects.create(user=ada, product=ProductFactory())
    deletion.ask(ada)

    shown = panel.get(reverse("members_deletion", args=[ada.pk])).text
    for text in ("is the passenger in 1 registration", "If helpers are on their way", "tell who asked", "waits for your answer"):
        assert text in shown
    confirm(panel, ada)

    of_other.refresh_from_db()
    assert of_other.user == other and of_other.has_passenger and of_other.passenger_member is None
    assert not AidRequest.objects.filter(pk__in=[sent.pk, received.pk]).exists()
    assert not MembershipRequest.objects.exists()


def rows_with_the_address(address):
    NewsletterSubscriptionFactory(email=address)
    ContactMessageFactory(email=address)
    AidRequestFactory(requester_user=None, requester_email=address)
    EventRegistrationFactory(event=event_in(-20), user=None, email=address, first_name="Ada")


def count_rows():
    return [
        model.objects.count()
        for model in (NewsletterSubscription, ContactMessage, AidRequest, EventRegistration)
    ]


def test_what_has_only_the_address_goes_too(ada, panel):
    rows_with_the_address("ADA@example.org")
    rows_with_the_address("other@example.org")
    deletion.ask(ada)

    confirm(panel, ada)

    assert count_rows() == [1, 1, 1, 1]
    assert not ContactMessage.objects.filter(email__iexact=ada.email).exists()


def test_an_address_never_confirmed_can_be_of_somebody_else(ada, panel):
    EmailAddress.objects.filter(user=ada).update(verified=False)
    rows_with_the_address(ada.email)
    deletion.ask(ada)

    confirm(panel, ada)

    assert not is_there(ada)
    assert count_rows() == [1, 1, 1, 1]


def test_the_earlier_addresses_of_the_account_count_too(ada, panel):
    EmailAddress.objects.create(user=ada, email="old@example.org", verified=True)
    EmailAddress.objects.create(user=ada, email="maybe@example.org", verified=False)
    rows_with_the_address("Old@example.org")
    rows_with_the_address("maybe@example.org")
    deletion.ask(ada)

    confirm(panel, ada)

    assert count_rows() == [1, 1, 1, 1]
    assert NewsletterSubscription.objects.get().email == "maybe@example.org"


@pytest.mark.parametrize("address", ["ADA@example.org", "old@example.org"])
def test_a_passenger_known_only_by_the_address_is_forgotten_too(ada, panel, address):
    EmailAddress.objects.create(user=ada, email="old@example.org", verified=True)
    person = {
        "passenger_first_name": "Ada",
        "passenger_last_name": "Rossi",
        "passenger_email": address,
        "passenger_phone": "+39 051 123",
        "passenger_emergency_contact": "Bo, +39 051 456",
    }
    driver = ClubUserFactory()
    of_other = EventRegistrationFactory(event=event_in(5), user=driver, has_passenger=True, **person)
    somebody_else = EventRegistrationFactory(
        event=event_in(5), user=driver, has_passenger=True, **(person | {"passenger_email": "bo@example.org"})
    )
    deletion.ask(ada)
    shown = panel.get(reverse("members_deletion", args=[ada.pk])).text

    confirm(panel, ada)

    assert "passenger in 1 registration of somebody else" in shown
    of_other.refresh_from_db()
    assert (of_other.user, of_other.has_passenger, of_other.status) == (driver, True, "registered")
    assert {getattr(of_other, field) for field in person} == {""}
    somebody_else.refresh_from_db()
    assert somebody_else.passenger_last_name == "Rossi"


def test_the_search_forgets_who_wrote_an_article(ada, boss, django_capture_on_commit_callbacks):
    ada.display_name = "Nebbiolina"
    ada.save()
    index = Page.objects.get(depth=2).add_child(instance=NewsIndexPage(title="News", slug="news"))
    article = index.add_child(instance=NewsPage(title="A ride", slug="a-ride", author=ada))
    assert list(NewsPage.objects.search("Nebbiolina")) == [article]
    deletion.ask(ada)

    with django_capture_on_commit_callbacks(execute=True):
        deletion.confirm(ada.pk, by=boss)

    assert not NewsPage.objects.search("Nebbiolina")
    assert list(NewsPage.objects.search("ride")) == [article]


def test_the_search_finds_people_only_as_authors_of_the_news():
    """Another page with the name of a person in the index needs a place in retention.py."""
    with_a_person = {
        model
        for model in get_indexed_models()
        for field in model.search_fields
        if isinstance(field, RelatedFields)
        and model._meta.get_field(field.field_name).related_model is ClubUser
    }

    assert with_a_person == {NewsPage}


def test_a_partner_page_stays_without_the_address_of_the_owner(ada, boss):
    home = Page.objects.get(depth=2)
    page = home.add_child(
        instance=PartnerPage(
            title="Garage", slug="garage", email="info@garage.example", partner_owner=ada, owner_email="ada@private.example"
        )
    )
    page.save_revision()
    TranslationSource.update_or_create_from_instance(page)
    deletion.ask(ada)

    deletion.confirm(ada.pk, by=boss)

    page.refresh_from_db()
    assert (page.partner_owner, page.owner_email, page.email) == (None, "", "info@garage.example")
    # What the editor opens next, and what a translation copies.
    assert page.get_latest_revision_as_object().owner_email == ""
    assert "ada@private.example" not in page.latest_revision.content["owner_email"]
    assert "ada@private.example" not in TranslationSource.objects.get(object_id=page.translation_key).content_json


def test_the_profile_picture_leaves_the_disk(ada, boss, django_capture_on_commit_callbacks):
    profile = UserProfile.get_for_user(ada)
    profile.avatar.save("me.jpg", ContentFile(b"a picture"))
    storage, name = profile.avatar.storage, profile.avatar.name
    assert storage.exists(name)
    deletion.ask(ada)

    with django_capture_on_commit_callbacks(execute=True):
        deletion.confirm(ada.pk, by=boss)

    assert not storage.exists(name)


def test_the_staff_read_about_money_that_can_still_come(ada, panel):
    transfer = EventRegistrationFactory(
        event=event_in(5, title="Alps"),
        user=ada,
        status="registered",
        payment_amount=20,
        payment_provider="bank_transfer",
        payment_status="pending",
    )
    page = reverse("members_deletion", args=[ada.pk])
    deletion.ask(ada)
    assert "The site waits for a bank transfer for Alps" in panel.get(page).text
    assert "arrived late" not in panel.get(page).text

    EventRegistration.objects.filter(pk=transfer.pk).update(status="cancelled")
    late = LatePayment.objects.create(amount=20, registration=transfer, provider="stripe", session_id="s-1")

    shown = panel.get(page).text
    assert "The site waits for a bank transfer" not in shown
    assert "arrived late and waits for your decision" in shown
    assert reverse("events_late_payments") in shown

    late.decision = "refunded"
    late.save()

    assert "arrived late" not in panel.get(page).text


@pytest.mark.parametrize("is_demo", [True, False])
def test_a_demo_site_promises_no_email_to_the_person(ada, panel, settings, is_demo):
    settings.DEMO_SITE = is_demo
    deletion.ask(ada)

    answer = confirm(panel, ada)

    message = "The account was deleted. The person gets an email."
    assert (f"{message} (This is a demo: it sends no emails.)" in answer.text) == is_demo
    assert message in answer.text


# ── Nothing leaves before the end ──────────────────────────────────────────


@pytest.fixture
def full_event(ada):
    """Ada has the last place, and a guest waits for it."""
    event = event_in(5, max_attendees=1)
    mine = EventRegistrationFactory(event=event, user=ada, status="confirmed")
    waiting = EventRegistrationFactory(
        event=event, user=None, email="guest@example.org", first_name="Bo", last_name="Lund", status="waitlist"
    )
    return mine, waiting


def test_a_deletion_that_fails_tells_nobody(ada, boss, full_event, monkeypatch, mailoutbox):
    mine, waiting = full_event
    deletion.ask(ada)
    mailoutbox.clear()

    def broken(member, by):
        raise RuntimeError

    monkeypatch.setattr(deletion, "erase", broken)

    with pytest.raises(RuntimeError):
        deletion.confirm(ada.pk, by=boss)

    for registration, status in ((mine, "confirmed"), (waiting, "waitlist")):
        registration.refresh_from_db()
        assert registration.status == status
    assert mailoutbox == []
    assert is_there(ada)


def test_the_places_go_to_the_waiting_list_after_the_deletion(ada, boss, full_event, monkeypatch, mailoutbox):
    _mine, waiting = full_event
    deletion.ask(ada)
    mailoutbox.clear()
    give_places = cancellations.promote_from_waitlist

    def watched(event):
        assert not is_there(ada)
        return give_places(event)

    monkeypatch.setattr(cancellations, "promote_from_waitlist", watched)

    deletion.confirm(ada.pk, by=boss)

    waiting.refresh_from_db()
    assert waiting.status == "registered"
    assert {address for message in mailoutbox for address in message.to} == {
        "guest@example.org",
        "ada@example.org",
    }


def test_a_waiting_list_that_fails_does_not_stop_the_last_email(ada, boss, full_event, monkeypatch, mailoutbox):
    deletion.ask(ada)
    mailoutbox.clear()

    def broken(event):
        raise RuntimeError

    monkeypatch.setattr(cancellations, "promote_from_waitlist", broken)

    assert deletion.confirm(ada.pk, by=boss)

    assert not is_there(ada)
    assert [message.to for message in mailoutbox] == [["ada@example.org"]]


def test_the_account_is_locked_first_like_in_the_job_of_the_night(ada, boss):
    """Two transactions that lock the same rows in another order can stop each other."""
    deletion.ask(ada)

    with CaptureQueriesContext(connection) as queries:
        deletion.confirm(ada.pk, by=boss)

    locks = [query["sql"] for query in queries if "FOR UPDATE" in query["sql"]]
    assert 'FROM "members_clubuser"' in locks[0]
    assert 'FROM "members_deletionrequest"' in locks[1]
