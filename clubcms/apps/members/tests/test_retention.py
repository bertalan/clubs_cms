"""The data of who left the club are deleted, but never before the admin shows it."""

import re
from datetime import date, timedelta

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.models import ProtectedError
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.module_loading import import_string
from wagtail.images import get_image_model
from wagtail.log_actions import log
from wagtail.models import Collection, Locale, ModelLogEntry, Page, Site

from apps.core.schedules import JOBS
from apps.events.models import EventRegistration
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ImageFactory,
    ProductFactory,
)
from apps.members import retention
from apps.members.models import ClubUser, MembershipRequest
from apps.mutual_aid.models import AidRequest
from apps.website.models import LastRun, PartnerPage, SiteSettings

pytestmark = pytest.mark.django_db

today = timezone.localdate
TITLE = "Accounts that the site will delete"


def run():
    return import_string(JOBS["delete-former-members"].func)()


def ran(days):
    """The daily job ran some days ago."""
    LastRun.objects.update_or_create(
        job="former-members", defaults={"at": timezone.now() - timedelta(days=days)}
    )


@pytest.fixture(autouse=True)
def job_ran_yesterday():
    ran(1)


def former(expired=400, notice=0, **fields):
    """Left the club some days ago, and the notice ends in ``notice`` days."""
    return ClubUserFactory(
        **{
            "membership_expiry": today() - timedelta(days=expired),
            "delete_on": today() + timedelta(days=notice),
            "delete_email_sent_on": today() + timedelta(days=notice - 30),
            **fields,
        }
    )


def closed(days, status="terminated", **fields):
    """Staff closed the card some days ago, with 100 days still to go."""
    return former(
        **{
            "expired": -100,
            "card_number": f"C-{days}",
            "card_status": status,
            "card_status_changed": timezone.now() - timedelta(days=days),
            **fields,
        }
    )


def never(seen=400, joined=800, notice=0, **fields):
    """Signed up and never became a member. ``seen=None``: never logged in."""
    now = timezone.now()
    return ClubUserFactory(
        **{
            "date_joined": now - timedelta(days=joined),
            "last_login": None if seen is None else now - timedelta(days=seen),
            "delete_on": today() + timedelta(days=notice),
            "delete_email_sent_on": today() + timedelta(days=notice - 30),
            **fields,
        }
    )


def is_there(member):
    return ClubUser.objects.filter(pk=member.pk).exists()


def local_date_on(today):
    """``timezone.localdate`` on another day. The dates already saved do not move."""
    localdate = timezone.localdate
    return lambda value=None: localdate(value) if value else today


@pytest.fixture
def months():
    def _months(number):
        settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        settings.former_member_months = number
        settings.full_clean(exclude=["site"])
        settings.save()

    return _months


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


def test_the_job_first_says_the_day_and_deletes_only_then(monkeypatch):
    """Also who left many years ago stays for the days of the notice."""
    member = ClubUserFactory(membership_expiry=today() - timedelta(days=2000))

    assert run() == {"planned": 1, "deleted": 0}
    member.refresh_from_db()
    assert member.delete_on == today() + timedelta(days=30)

    for days, there in ((29, True), (30, False)):
        day = today() + timedelta(days=days)
        monkeypatch.setattr(retention.timezone, "localdate", local_date_on(day))
        run()
        assert is_there(member) is there


@pytest.mark.parametrize(
    "expiry, months, day",
    [
        (date(2025, 1, 15), 12, date(2026, 1, 15)),
        (date(2024, 2, 29), 12, date(2025, 2, 28)),
        (date(2025, 8, 31), 6, date(2026, 2, 28)),
        (date(2025, 12, 1), 1, date(2026, 1, 1)),
    ],
)
def test_the_months_count_from_the_end_of_the_membership(expiry, months, day):
    assert retention.add_months(expiry, months) == day


def test_the_day_appears_a_month_before():
    soon = ClubUserFactory(membership_expiry=today() - timedelta(days=340))
    later = ClubUserFactory(membership_expiry=today() - timedelta(days=300))

    run()

    soon.refresh_from_db()
    later.refresh_from_db()
    assert soon.delete_on == max(
        retention.add_months(soon.membership_expiry, 12), today() + timedelta(days=30)
    )
    assert later.delete_on is None


def test_the_club_chooses_the_months(months):
    member = ClubUserFactory(membership_expiry=today() - timedelta(days=100))
    planned = former()

    months(2)
    run()
    member.refresh_from_db()
    assert member.delete_on == today() + timedelta(days=30)

    # More months: who was about to disappear stays.
    member = former()
    months(24)
    assert run() == {"planned": 0, "deleted": 0}
    member.refresh_from_db()
    assert member.delete_on is None
    assert not is_there(planned)  # by the first run, with 2 months


@pytest.mark.parametrize("number", [0, None])
def test_the_months_cannot_be_zero(months, number):
    with pytest.raises(Exception, match="former_member_months"):
        months(number)


def test_the_months_count_from_the_day_the_club_closes_the_card():
    long_ago = closed(400, delete_on=None)
    recently = closed(300, delete_on=None)
    due = closed(401)

    assert run() == {"planned": 1, "deleted": 1}

    long_ago.refresh_from_db()
    recently.refresh_from_db()
    assert long_ago.delete_on == today() + timedelta(days=30)
    assert recently.delete_on is None
    assert not is_there(due)


def test_a_card_closed_after_the_expiry_does_not_give_more_time():
    member = closed(100, expired=400)

    run()

    assert not is_there(member)


@pytest.mark.parametrize(
    "seen, joined, planned",
    [(400, 800, True), (300, 800, False), (None, 400, True), (None, 300, False)],
    ids=["long ago", "this year", "never, old account", "never, new account"],
)
def test_who_never_became_a_member_goes_after_the_same_months(seen, joined, planned):
    account = never(seen=seen, joined=joined, delete_on=None)

    assert run() == {"planned": int(planned), "deleted": 0}

    account.refresh_from_db()
    assert account.delete_on == (today() + timedelta(days=30) if planned else None)


def test_who_never_became_a_member_also_has_the_days_of_the_notice(monkeypatch):
    account = never(seen=2000, joined=2000, delete_on=None)
    run()

    for days, there in ((29, True), (30, False)):
        day = today() + timedelta(days=days)
        monkeypatch.setattr(retention.timezone, "localdate", local_date_on(day))
        run()
        assert is_there(account) is there


def test_the_months_of_the_club_also_hold_for_who_never_became_a_member(months):
    account = never(seen=100, delete_on=None)

    months(2)
    assert run() == {"planned": 1, "deleted": 0}
    months(24)
    assert run() == {"planned": 0, "deleted": 0}

    account.refresh_from_db()
    assert account.delete_on is None


@pytest.mark.parametrize("leaver", [former, never])
@pytest.mark.parametrize("off, days", [(40, 30), (10, 8), (None, 27)])
def test_the_days_while_the_site_is_off_do_not_count(off, days, leaver):
    """Also after an old copy of the database is restored. None: no run is known."""
    member = leaver(notice=-3)
    LastRun.objects.all().delete()
    if off:
        ran(off)

    for _twice in range(2):
        assert run() == {"planned": 1, "deleted": 0}
        member.refresh_from_db()
        assert member.delete_on == today() + timedelta(days=days)


# ---------------------------------------------------------------------------
# Who never
# ---------------------------------------------------------------------------


def test_who_renews_stays():
    member = former(expired=-10)

    assert run() == {"planned": 0, "deleted": 0}

    member.refresh_from_db()
    assert member.delete_on is None


def a_new_card(member):
    assert member.issue_card(force_new=True)


def an_approved_request(member):
    """The card still says that it is closed, but the club took the person back."""
    request = MembershipRequest.objects.create(user=member, product=ProductFactory())
    assert request.approve()


@pytest.mark.parametrize("come_back", [a_new_card, an_approved_request])
def test_who_comes_back_after_the_card_was_closed_stays(come_back):
    member = closed(400)
    come_back(member)

    assert run() == {"planned": 0, "deleted": 0}

    member.refresh_from_db()
    assert member.delete_on is None


def test_a_request_approved_before_the_card_was_closed_does_not_count():
    member = closed(400)
    MembershipRequest.objects.create(
        user=member,
        product=ProductFactory(),
        status="approved",
        processed_at=timezone.now() - timedelta(days=500),
    )

    run()

    assert not is_there(member)


@pytest.mark.parametrize(
    "fields",
    [{"card_status_changed": None}, {"status": "suspended"}, {"status": "active"}],
    ids=["closed, but nobody knows when", "suspended", "active again"],
)
def test_without_a_day_of_the_closure_the_expiry_counts(fields):
    member = closed(400, **fields)

    assert run() == {"planned": 0, "deleted": 0}

    member.refresh_from_db()
    assert member.delete_on is None


def test_a_notice_of_an_earlier_time_does_not_count():
    """Renewed, and expired again a year ago, while the worker was off."""
    member = former(expired=400, notice=-800)

    run()

    member.refresh_from_db()
    assert member.delete_on == today() + timedelta(days=30)


def editor(member):
    group = Group.objects.create(name="Newsroom")
    group.permissions.add(Permission.objects.get(codename="access_admin"))
    member.groups.add(group)


def partner(member):
    Page.objects.get(depth=2).add_child(
        instance=PartnerPage(title="Garage", slug="garage", partner_owner=member)
    )


def booked(member):
    EventRegistrationFactory(user=member)


def booked_in_another_language(member):
    """The page they used still has the old date of an event that was postponed."""
    event = EventPageFactory(start_date=timezone.now() - timedelta(days=20))
    italian, _created = Locale.objects.get_or_create(language_code="it")
    postponed = event.copy_for_translation(italian, copy_parents=True)
    postponed.start_date = timezone.now() + timedelta(days=20)
    postponed.save()
    EventRegistrationFactory(user=member, event=event)


def rides_with_somebody(member):
    EventRegistrationFactory(passenger_member=member)


def waits_for_the_club(member):
    """Asked for a membership, and staff have not answered yet."""
    MembershipRequest.objects.create(user=member, product=ProductFactory())


@pytest.mark.parametrize(
    "role",
    [
        lambda member: ClubUser.objects.filter(pk=member.pk).update(is_staff=True),
        lambda member: ClubUser.objects.filter(pk=member.pk).update(is_superuser=True),
        editor,
        partner,
        booked,
        booked_in_another_language,
        rides_with_somebody,
        waits_for_the_club,
    ],
    ids=[
        "staff", "superuser", "editor", "partner", "event", "postponed event", "passenger",
        "waits for the club",
    ],
)
@pytest.mark.parametrize("leaver", [former, never])
def test_who_still_has_a_role_is_never_deleted(role, leaver):
    member = leaver()
    role(member)

    assert run() == {"planned": 0, "deleted": 0}

    member.refresh_from_db()
    assert member.delete_on is None


def test_who_logs_in_again_stays(client):
    account = never()
    client.force_login(account)

    assert run() == {"planned": 0, "deleted": 0}

    account.refresh_from_db()
    assert account.delete_on is None


def test_who_logs_in_while_the_job_runs_stays(client, monkeypatch):
    """The list is made, and then the person comes back before their turn."""
    account = never()
    delete = retention._delete

    def after_a_login(planned, today):
        client.force_login(account)
        return delete(planned, today)

    monkeypatch.setattr(retention, "_delete", after_a_login)

    assert run() == {"planned": 1, "deleted": 0}
    assert is_there(account)


@pytest.mark.parametrize(
    "fields",
    [{"card_number": "C-1"}, {"membership_date": date(2015, 1, 1)}, {"product": True}],
    ids=["card", "member since", "product"],
)
def test_who_was_a_member_without_an_expiry_date_is_never_deleted(fields):
    """Added by staff. No date says when the membership ended, so nobody guesses it."""
    fields = dict(fields)
    has_product = fields.pop("product", False)
    member = never(**fields)
    if has_product:
        member.products.add(ProductFactory())

    assert run() == {"planned": 0, "deleted": 0}

    member.refresh_from_db()
    assert member.delete_on is None


# ---------------------------------------------------------------------------
# What
# ---------------------------------------------------------------------------

PRIVATE = ("Ada", "Rossi", "ada@example.org", "Bea", "333 111", "peanuts")


@pytest.fixture
def past_event():
    return EventPageFactory(start_date=timezone.now() - timedelta(days=500))


def test_payments_stay_without_the_person(past_event):
    member = former(first_name="Ada", last_name="Rossi", username="adarossi")
    paid = EventRegistrationFactory(
        event=past_event,
        user=member,
        status="confirmed",
        payment_status="paid",
        payment_provider="stripe",
        payment_id="pi_123",
        payment_amount=25,
        payment_reference="REF-1",
        guests=1,
        guest_names="Bea",
        notes="peanuts",
        email="ada@example.org",
        first_name="Ada",
        last_name="Rossi",
        has_passenger=True,
        passenger_first_name="Bea",
        passenger_phone="333 111",
        passenger_emergency_contact="Ada 333 111",
    )
    free = EventRegistrationFactory(event=past_event, user=member)
    log(paid, "wagtail.edit")

    assert run() == {"planned": 0, "deleted": 1}

    row = EventRegistration.objects.filter(pk=paid.pk).values().get()
    assert (row["payment_id"], row["payment_amount"], row["payment_reference"]) == (
        "pi_123", 25, "REF-1",
    )  # fmt: skip
    assert (row["payment_status"], row["guests"], row["has_passenger"]) == ("paid", 1, True)
    assert row["user_id"] is None
    for private in (*PRIVATE, "adarossi"):
        assert private not in str(row)
        assert private not in str(list(ModelLogEntry.objects.values()))
    assert not EventRegistration.objects.filter(pk=free.pk).exists()
    str(EventRegistration.objects.get(pk=paid.pk))


def test_the_approved_requests_stay_without_the_person(admin_client):
    """They say that somebody bought a membership, and when."""
    member = former(username="adarossi")
    approved, rejected = (
        MembershipRequest.objects.create(
            user=member, product=ProductFactory(), status=status, notes="I am Ada"
        )
        for status in ("approved", "rejected")
    )

    run()

    kept = MembershipRequest.objects.get()
    assert kept == approved
    assert (kept.user, kept.notes, kept.product) == (None, "", approved.product)
    assert "adarossi" not in str(kept)
    # The admin still opens it.
    for name, args in (("edit", [kept.pk]), ("index", [])):
        url = reverse(f"membership_requests:{name}", args=args)
        assert admin_client.get(url).status_code == 200


def test_the_update_can_go_back():
    former()
    member = ClubUserFactory()
    for user in (member, None):
        MembershipRequest.objects.create(user=user, product=ProductFactory())
    loader = MigrationLoader(connection)
    migration = loader.get_migration("members", "0016_delete_former_members")
    before = loader.project_state(migration.dependencies)
    connection.check_constraints()

    with connection.schema_editor() as editor:
        migration.unapply(before.clone(), editor)
    with connection.schema_editor() as editor:
        migration.apply(before.clone(), editor)

    assert MembershipRequest.objects.get().user == member
    assert not ClubUser.objects.exclude(delete_on=None).exists()


def test_what_the_member_wrote_elsewhere_goes_too(past_event):
    member = former(first_name="Ada", last_name="Rossi")
    friend = EventRegistrationFactory(
        event=past_event,
        has_passenger=True,
        passenger_is_member=True,
        passenger_member=member,
        passenger_phone="333 111",
    )
    asked = AidRequest.objects.create(
        helper=ClubUserFactory(),
        requester_user=member,
        requester_name="Ada Rossi",
        requester_phone="333 111",
    )
    log(asked, "wagtail.edit")
    log(member, "wagtail.edit")

    run()

    friend.refresh_from_db()
    assert friend.user and friend.has_passenger
    assert (friend.passenger_member, friend.passenger_phone) == (None, "")
    assert not AidRequest.objects.exists()
    edits = ModelLogEntry.objects.filter(action="wagtail.edit")
    assert [entry.label for entry in edits] == [""]
    # Nobody did it: the job of the night.
    note = ModelLogEntry.objects.get(action="members.delete")
    assert (note.user_id, note.data) == (None, {"account": member.pk})


def test_the_portrait_goes_unless_the_site_uses_it():
    album = Collection.get_first_root_node().add_child(name="Album")
    alone, shared, filed = ImageFactory(), ImageFactory(), ImageFactory(collection=album)
    for photo in (alone, shared, filed):
        former(photo=photo)
    ClubUserFactory(photo=shared)

    run()

    assert set(get_image_model().objects.all()) == {shared, filed}


def test_an_error_stops_only_one_deletion(monkeypatch, caplog):
    first, second = former(email="ada@example.org"), former()
    delete = ClubUser.delete

    def fail_for_the_first(self, *args, **kwargs):
        if self.pk == first.pk:
            raise ProtectedError("ada@example.org is protected", set())
        return delete(self, *args, **kwargs)

    monkeypatch.setattr(ClubUser, "delete", fail_for_the_first)

    assert run() == {"planned": 1, "deleted": 1}

    assert is_there(first) and not is_there(second)
    assert "ProtectedError" in caplog.text
    assert "ada@example.org" not in caplog.text


def test_the_log_has_no_personal_data(caplog):
    former(username="adarossi", email="ada@example.org")

    with caplog.at_level("INFO"):
        run()

    assert "adarossi" not in caplog.text and "ada@example.org" not in caplog.text
    job = JOBS["delete-former-members"]
    assert job.at and job.weekday is None


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------


def home_page(*permissions):
    user = ClubUserFactory(is_staff=True)
    user.user_permissions.set(
        Permission.objects.filter(codename__in=["access_admin", *permissions])
    )
    client = Client()
    client.force_login(user)
    return client.get(reverse("wagtailadmin_home")).content.decode()


def test_the_panel_says_who_and_when():
    later = former(notice=20, first_name="Bea", last_name="Neri")
    sooner = former(
        notice=5, first_name="Ada", last_name="Rossi", email="", delete_email_sent_on=None
    )
    never_joined = never(notice=9, first_name="Dan", last_name="Blu")
    ClubUserFactory(first_name="Carla", last_name="Verdi")

    html = home_page("change_clubuser")

    notice = html[html.index(TITLE) :].split("</ul>")[0]
    lines = [
        " ".join(re.sub(r"<[^>]+>", "", line).split())
        for line in re.findall(r"<li>(.*?)</li>", notice, re.S)
    ]
    day = {
        days: date_format(today() + timedelta(days=days), "DATE_FORMAT") for days in (5, 9, 20)
    }
    assert lines == [
        f"{day[5]}: Ada Rossi (no email sent)",
        f"{day[9]}: Dan Blu (never a member)",
        f"{day[20]}: Bea Neri",
    ]
    for member in (sooner, never_joined, later):
        assert reverse("clubusers:edit", args=[member.pk]) in notice


def test_the_panel_is_only_for_who_manages_the_members():
    assert TITLE not in home_page("change_clubuser")
    former(first_name="Ada", last_name="Rossi")

    assert TITLE in home_page("view_clubuser")
    html = home_page("change_sitesettings")
    assert TITLE not in html and "Ada Rossi" not in html
