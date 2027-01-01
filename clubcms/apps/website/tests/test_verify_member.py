"""Card verification: who can use it and what it tells them."""

from datetime import date, timedelta

import pytest
from bs4 import BeautifulSoup
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import import_string
from wagtail.models import Page

from apps.core.schedules import JOBS
from apps.factories import ClubUserFactory
from apps.website.models import PartnerPage, VerificationLog

pytestmark = pytest.mark.django_db

EXPIRY = date(2090, 3, 14)
JOINED = date(2011, 7, 23)


@pytest.fixture()
def url():
    return reverse("website:verify_member")


@pytest.fixture()
def owner():
    return ClubUserFactory(username="partner_owner")


@pytest.fixture()
def partner(owner):
    home = Page.objects.filter(depth=2).first()
    return home.add_child(
        instance=PartnerPage(title="Garage", slug="garage", partner_owner=owner)
    )


@pytest.fixture()
def member():
    return ClubUserFactory(
        username="secret_username",
        email="secret@example.com",
        first_name="Secretfirst",
        last_name="Secretlast",
        display_name="Bikerone",
        city="Alessandria",
        phone="+39 0131 555-777",
        card_number="CARD-777",
        membership_date=JOINED,
        membership_expiry=EXPIRY,
    )


@pytest.fixture()
def verify(client, url, owner, partner):
    client.force_login(owner)

    def post(card="CARD-777", kind="city", value="Alessandria"):
        return client.post(
            url,
            {
                "card_number": card,
                "verification_type": kind,
                "verification_value": value,
            },
        )

    return post


def test_the_fields_have_the_look_of_the_other_forms(client, url, owner, partner):
    """Without our class a field is as narrow as the browser likes: the hint was cut."""
    client.force_login(owner)
    form = BeautifulSoup(client.get(url).content, "html.parser").select_one("main form")

    looks = {field["name"]: field.get("class") for field in form.select("input[type=text], select")}
    assert looks == {
        "card_number": ["form-input"],
        "verification_type": ["form-select"],
        "verification_value": ["form-input"],
    }


def result_html(response):
    """The part of the page that holds the answer."""
    html = response.content.decode()
    start = html.index('<div class="page-verification-result">')
    return html[start:html.index("page-verification-result__actions", start)]


# --- Access ---


def test_anonymous_user_goes_to_login(client, url):
    response = client.get(url)

    assert response.status_code == 302
    assert response.url.startswith(reverse("account_login"))


def test_partner_owner_and_staff_can_open_the_form(client, url, owner, partner, staff_user):
    for user in (owner, staff_user):
        client.force_login(user)
        assert client.get(url).status_code == 200


def test_member_without_a_partner_page_gets_403(client, url, partner, active_member):
    client.force_login(active_member)

    assert client.get(url).status_code == 403


def test_author_of_the_partner_page_gets_403(client, url, partner, active_member):
    """Page.owner is who created the page in the admin, not the partner."""
    partner.owner = active_member
    partner.save()
    client.force_login(active_member)

    assert client.get(url).status_code == 403


@pytest.mark.parametrize(
    "start, end, status",
    [
        (None, 0, 200),
        (0, None, 200),
        (-30, 30, 200),
        (None, -1, 403),
        (1, None, 403),
    ],
)
def test_partnership_must_be_valid_today(client, url, owner, partner, start, end, status):
    today = timezone.localdate()
    partner.partnership_start = None if start is None else today + timedelta(days=start)
    partner.partnership_end = None if end is None else today + timedelta(days=end)
    partner.save()
    client.force_login(owner)

    assert client.get(url).status_code == status


def test_owner_of_an_unpublished_page_gets_403(client, url, owner, partner):
    partner.unpublish()
    client.force_login(owner)

    assert client.get(url).status_code == 403


# --- Answer ---


@pytest.mark.parametrize(
    "kind, value",
    [
        ("display_name", "bikerone"),
        ("display_name", " secretfirst  Secretlast "),  # as the card says it
        ("city", " alessandria "),
        ("phone", "+390131555777"),
    ],
)
def test_success_shows_only_display_name_and_expiry(verify, member, kind, value):
    response = verify(kind=kind, value=value)
    html = result_html(response)

    assert "Bikerone" in html
    assert str(EXPIRY.year) in html
    hidden = [
        str(JOINED.year), "Secretfirst", "Secretlast", "secret_username",
        "secret@example.com", "Alessandria", "555",
    ]
    assert [text for text in hidden if text.lower() in html.lower()] == []
    assert "member_since" not in response.context


@pytest.mark.parametrize("value", ["Secretfirst", "Secretlast", "secret_username", "CARD-777"])
def test_a_part_of_the_name_is_not_enough(verify, member, value):
    assert verify(kind="display_name", value=value).context["result"] == "failed"


def test_a_member_without_names_has_no_name_to_match(verify, member):
    member.first_name = member.last_name = member.display_name = ""
    member.save()

    for value in ("-", "CARD-777", "secret_username"):
        assert verify(kind="display_name", value=value).context["result"] == "failed"


def test_unknown_card_and_wrong_data_give_the_same_answer(verify, member):
    unknown = verify(card="CARD-000")
    wrong = verify(value="Torino")

    assert result_html(unknown) == result_html(wrong)
    assert unknown.context["result"] == wrong.context["result"]


def test_expired_card_is_told_only_with_the_right_second_factor(verify, member):
    member.membership_expiry = timezone.localdate() - timedelta(days=1)
    member.save()

    assert result_html(verify(value="Torino")) == result_html(verify(card="CARD-000"))
    assert verify().context["result"] == "expired"


@pytest.mark.parametrize("value", ["-", "()", ". ."])
def test_punctuation_does_not_match_a_member_without_phone(verify, member, value):
    member.phone = ""
    member.save()

    assert verify(kind="phone", value=value).context["result"] == "failed"


# --- Rate limit and log ---


def test_five_failures_lock_that_user_only(client, url, verify, member, staff_user):
    for _attempt in range(5):
        verify(value="Torino")

    assert verify().context["result"] == "rate_limited"

    client.force_login(staff_user)
    assert verify().context["result"] == "success"


def test_twenty_attempts_per_hour(verify, member):
    for _attempt in range(20):
        assert verify().context["result"] == "success"

    assert verify().context["result"] == "rate_limited"


def test_parallel_attempts_wait_for_each_other(verify, member):
    """The user's row is locked before the count and until the attempt is logged."""
    with CaptureQueriesContext(connection) as queries:
        verify(value="Torino")

    sql = [query["sql"] for query in queries]
    lock = next(i for i, q in enumerate(sql) if "members_clubuser" in q and "FOR UPDATE" in q)
    count = next(i for i, q in enumerate(sql) if "COUNT" in q and "verificationlog" in q)
    log = next(i for i, q in enumerate(sql) if "INSERT" in q and "verificationlog" in q)
    assert lock < count < log
    assert not [q for q in sql[lock:log] if q.startswith("RELEASE")]


def test_log_does_not_store_the_second_factor(verify, member):
    verify(value="Torino")
    verify(kind="phone", value="+39 0131 555-777")

    # Only the texts: the microseconds of a date can hold any digits.
    logs = VerificationLog.objects.values()
    rows = str([[v for v in log.values() if isinstance(v, str)] for log in logs])
    assert "CARD-777" in rows
    assert "Torino" not in rows
    assert "555" not in rows


def test_the_daily_job_deletes_the_checks_after_90_days(verify, member, owner):
    verify()
    verify(value="Torino")
    old, kept = VerificationLog.objects.order_by("pk")
    now = timezone.now()
    for log, age in ((old, timedelta(days=90, minutes=1)), (kept, timedelta(days=89))):
        VerificationLog.objects.filter(pk=log.pk).update(created_at=now - age)
    job = JOBS["cleanup-card-checks"]

    assert import_string(job.func)() == {"deleted": 1}

    assert job.at and job.weekday is None
    assert list(VerificationLog.objects.all()) == [kept]
