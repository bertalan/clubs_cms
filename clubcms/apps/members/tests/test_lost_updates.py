"""Who saves a page does not undo what somebody else changed in the meantime."""

from datetime import timedelta
from threading import Event
from time import monotonic, sleep

import pytest
from bs4 import BeautifulSoup
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db import connection, transaction
from django.db.models.signals import pre_save
from django.urls import resolve, reverse
from django.utils import timezone
from wagtail.models import Page

from apps.factories import ClubUserFactory, ImageFactory, ProductFactory
from apps.members.models import ClubUser, MembersAreaPage, MembershipRequest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

# What the member sends from each page, and what must be saved.
PAGES = {
    "profile/": (
        {"first_name": "Ada", "last_name": "Rossi", "city": "Lecco", "country": "IT"},
        {"first_name": "Ada", "city": "Lecco"},
    ),
    "privacy/": ({"public_profile": "on"}, {"public_profile": True, "show_in_directory": False}),
    "aid/": (
        {
            "aid_available": "on",
            "aid_radius_km": 40,
            "aid_location_city": "Lecco",
            "aid_from_everybody": "on",
        },
        {"aid_available": True, "aid_radius_km": 40},
    ),
    "notifications/preferences/": (
        {"email_notifications": "on", "digest_frequency": "weekly"},
        {"email_notifications": True, "digest_frequency": "weekly", "news_updates": False},
    ),
}


@pytest.fixture
def meanwhile():
    """Do something after a page has read a row and before it writes it."""
    handlers = []

    def connect(model, change):
        def handler(**kwargs):
            pre_save.disconnect(handler, sender=model)
            change()

        pre_save.connect(handler, sender=model, weak=False)
        handlers.append((handler, model))

    yield connect
    for handler, model in handlers:
        pre_save.disconnect(handler, sender=model)


@pytest.fixture
def asked():
    member = ClubUserFactory(
        card_number="C-1",
        membership_expiry=timezone.localdate() + timedelta(days=10),
        show_in_directory=True,
        aid_question_due=True,
    )
    return MembershipRequest.objects.create(user=member, product=ProductFactory())


@pytest.mark.parametrize("address", PAGES)
def test_a_renewal_stays_when_the_member_saves_a_page(client, meanwhile, asked, address):
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members-x")
    )
    data, saved = PAGES[address]
    client.force_login(asked.user)
    meanwhile(ClubUser, asked.approve)

    answer = client.post(area.url + address, data)

    assert answer.status_code == 302
    member = ClubUser.objects.get(pk=asked.user_id)
    assert member.membership_expiry > timezone.localdate() + timedelta(days=300)
    assert {name: getattr(member, name) for name in saved} == saved


def test_the_answer_of_the_member_about_the_open_form_is_saved_too(client, meanwhile, asked):
    area = Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members-x")
    )
    client.force_login(asked.user)

    client.post(f"{area.url}aid/", PAGES["aid/"][0])

    member = ClubUser.objects.get(pk=asked.user_id)
    assert not member.aid_question_due
    assert member.aid_open_since == timezone.localdate()


# ---------------------------------------------------------------------------
# The form of a member in the admin
# ---------------------------------------------------------------------------


def _what_a_browser_sends(form):
    data = {}
    for field in form.select("input[name], select[name], textarea[name]"):
        name, value = field["name"], field.get("value", "")
        if field.name == "textarea":
            # A browser sends the line breaks like this.
            data[name] = field.text.removeprefix("\n").replace("\n", "\r\n")
        elif field.name == "select":
            data[name] = [option["value"] for option in field.select("option[selected]")]
        elif field.get("type") not in ("checkbox", "radio"):
            data[name] = value
        elif field.has_attr("checked"):
            data.setdefault(name, []).append(value or "on")
    return data


@pytest.fixture
def open_the_member(admin_client):
    """Open the form of a member. What comes back saves it later, as a browser does."""

    def open_page(member):
        address = reverse("clubusers:edit", args=[member.pk])
        page = BeautifulSoup(admin_client.get(address).content, "html.parser")
        shown = _what_a_browser_sends(page.find(id="id_username").find_parent("form"))

        def save(**written):
            answer = admin_client.post(address, shown | written)
            assert answer.status_code == 302, answer.context["form"].errors
            return ClubUser.objects.get(pk=member.pk)

        return save

    return open_page


@pytest.fixture
def member():
    """Every kind of field has something in it."""
    member = ClubUserFactory(
        bio="Two\nlines",
        phone="+39 0341 123456",
        public_profile=True,
        aid_radius_km=40,
        photo=ImageFactory(),
        email_language="de",
    )
    member.products.add(ProductFactory(), ProductFactory())
    return member


def test_what_the_member_changes_stays_when_staff_save_an_older_page(open_the_member, member):
    save = open_the_member(member)
    product = ProductFactory()
    photo = ImageFactory()
    ClubUser.objects.filter(pk=member.pk).update(
        public_profile=False, bio="", aid_radius_km=10, email_language="fr", photo=photo
    )
    member.products.set([product])

    saved = save(city="Lecco")

    assert saved.city == "Lecco"
    assert (saved.public_profile, saved.bio, saved.aid_radius_km) == (False, "", 10)
    assert (saved.email_language, saved.photo) == ("fr", photo)
    assert list(saved.products.all()) == [product]


def test_a_renewal_stays_when_staff_save_the_member_in_that_moment(
    open_the_member, meanwhile, asked
):
    save = open_the_member(asked.user)
    other = MembershipRequest.objects.get(pk=asked.pk)
    meanwhile(ClubUser, other.approve)

    saved = save(city="Lecco")

    assert saved.city == "Lecco"
    assert saved.membership_expiry > timezone.localdate() + timedelta(days=300)
    assert list(saved.products.all()) == [asked.product]


@pytest.mark.parametrize("during_the_save", [False, True])
@pytest.mark.parametrize("kept", [True, False])
def test_an_approved_plan_stays_when_staff_choose_another_one(
    open_the_member, meanwhile, asked, kept, during_the_save
):
    old, new = ProductFactory.create_batch(2)
    asked.user.products.add(old)
    save = open_the_member(asked.user)
    approve = MembershipRequest.objects.get(pk=asked.pk).approve
    if during_the_save:
        meanwhile(ClubUser, approve)
    else:
        approve()

    # With the city the form also writes the row, and the approval comes in that moment
    saved = save(products=[old.pk, new.pk] if kept else [new.pk], city="Lecco")

    expected = {asked.product, new, old} if kept else {asked.product, new}
    assert set(saved.products.all()) == expected


def test_what_staff_change_on_purpose_is_saved(open_the_member, member):
    save = open_the_member(member)
    ClubUser.objects.filter(pk=member.pk).update(bio="Of the member")

    saved = save(bio="", public_profile=[], products=[], photo="", digest_frequency="weekly")

    assert (saved.bio, saved.public_profile, saved.photo) == ("", False, None)
    assert saved.digest_frequency == "weekly"
    assert not saved.products.exists()


def test_an_error_in_the_form_keeps_what_the_page_showed(admin_client, open_the_member, member):
    """The second attempt compares with the first page, not with the data of now."""
    address = reverse("clubusers:edit", args=[member.pk])
    page = BeautifulSoup(admin_client.get(address).content, "html.parser")
    shown = _what_a_browser_sends(page.find(id="id_username").find_parent("form"))
    ClubUser.objects.filter(pk=member.pk).update(public_profile=False)

    again = admin_client.post(address, shown | {"email": "wrong"})
    page = BeautifulSoup(again.content, "html.parser")
    shown = _what_a_browser_sends(page.find(id="id_username").find_parent("form"))
    admin_client.post(address, shown | {"email": "new@example.com"})

    member = ClubUser.objects.get(pk=member.pk)
    assert (member.email, member.public_profile) == ("new@example.com", False)


# ---------------------------------------------------------------------------
# The status of the card
# ---------------------------------------------------------------------------


def _waits_for_a_lock():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        return cursor.fetchone()[0] > 0


@pytest.mark.parametrize(
    "before, press",
    [("active", "members_suspend_card"), ("suspended", "members_reactivate_card")],
)
def test_a_closed_card_is_not_opened_again_by_a_colleague(in_threads, rf, before, press):
    """Somebody closes the card while the other button is at work."""

    def make():
        boss = ClubUser.objects.create_superuser(f"boss-{before}", "boss@example.com", "x")
        return boss, ClubUserFactory(card_number=f"C-{before}", card_status=before)

    [(boss, member)] = in_threads(make)
    closing = Event()

    def close():
        with transaction.atomic():
            ClubUser.objects.filter(pk=member.pk).update(
                card_status="terminated", card_status_reason="Left"
            )
            closing.set()
            limit = monotonic() + 10
            while not _waits_for_a_lock() and monotonic() < limit:
                sleep(0.05)

    def press_the_button():
        closing.wait(10)
        address = reverse(press, args=[member.pk])
        request = rf.post(address, {"reason": "Late"})
        request.user, request.session = boss, {}
        request._messages = FallbackStorage(request)
        view = resolve(address)
        view.func(request, *view.args, **view.kwargs)
        return [str(message) for message in request._messages]

    try:
        _, [message] = in_threads(close, press_the_button)
        member.refresh_from_db()
        assert (member.card_status, member.card_status_reason) == ("terminated", "Left")
        assert "terminated" in message
    finally:
        in_threads(boss.delete, member.delete)


# ---------------------------------------------------------------------------
# The answer to a request
# ---------------------------------------------------------------------------


def test_an_approval_stays_when_staff_write_to_the_member(admin_client, meanwhile, asked):
    meanwhile(MembershipRequest, MembershipRequest.objects.get(pk=asked.pk).approve)

    answer = admin_client.post(
        reverse("membership_requests:edit", args=[asked.pk]), {"admin_notes": "Welcome back"}
    )

    assert answer.status_code == 302
    before = asked.updated_at
    asked.refresh_from_db()
    assert (asked.status, asked.admin_notes) == ("approved", "Welcome back")
    assert asked.processed_at
    assert asked.updated_at > before


@pytest.fixture
def open_the_request(admin_client, asked):
    """Open its page. What comes back saves that page later, as a browser does."""

    def open_page():
        address = reverse("membership_requests:edit", args=[asked.pk])
        page = BeautifulSoup(admin_client.get(address).content, "html.parser")
        response = page.select_one("textarea[name=admin_notes]")
        inputs = response.find_parent("form").select("input[name]")
        shown = {field["name"]: field.get("value", "") for field in inputs}
        shown["admin_notes"] = response.text.strip()

        def save(**written):
            answer = admin_client.post(address, shown | written)
            assert answer.status_code == 302
            asked.refresh_from_db()
            return asked.status, asked.admin_notes

        return save

    return open_page


def test_the_reason_of_a_refusal_stays_when_a_colleague_saves_an_older_page(
    open_the_request, asked
):
    save = open_the_request()
    MembershipRequest.objects.get(pk=asked.pk).reject(reason="Payment missing")

    assert save() == ("rejected", "Payment missing")


def test_the_reason_of_a_refusal_stays_when_it_comes_during_the_save(
    open_the_request, meanwhile, asked
):
    save = open_the_request()
    other = MembershipRequest.objects.get(pk=asked.pk)
    meanwhile(MembershipRequest, lambda: other.reject(reason="Payment missing"))

    assert save() == ("rejected", "Payment missing")


def test_a_response_written_on_purpose_replaces_the_reason(open_the_request, asked):
    save = open_the_request()
    MembershipRequest.objects.get(pk=asked.pk).reject(reason="Payment missing")

    assert save(admin_notes="Call us") == ("rejected", "Call us")


def test_a_response_can_be_emptied(open_the_request, asked):
    MembershipRequest.objects.filter(pk=asked.pk).update(admin_notes="Two\nlines")
    save = open_the_request()

    assert save(admin_notes="") == ("pending", "")
