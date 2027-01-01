"""The page of the backups in the admin."""

import re
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ, Schedule
from wagtail.models import ModelLogEntry

from apps.core.backups import installation, jobs, recovery_key
from apps.core.backups.models import BackupRun, BackupSettings, Destination
from apps.core.backups.problems import Problem
from apps.core.tests.backup_fixtures import (  # noqa: F401
    RECOVERY_KEY, out_of_reach, quick_dump, service, site,
)
from apps.core.tests.fake_s3 import BUCKET, KEY_ID, REGION, SECRET
from apps.factories import ClubUserFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("site", "quick_dump")]

ADDRESSES = [
    "backups", "backups_start", "backups_end_pause", "backups_new_key", "backups_confirm_key",
]
KEY = re.compile(r"(?:[A-Z2-7]{4}-){8}[A-Z2-7]{4}")


@pytest.fixture()
def owner():
    return ClubUserFactory(username="owner", is_superuser=True, is_staff=True)


@pytest.fixture()
def admin(client, owner):
    client.force_login(owner)
    return client


def change(**values):
    BackupSettings.load()
    BackupSettings.objects.update(**values)


def values(service=None, **changes):  # noqa: F811
    """What the form sends."""
    cloud = {}
    if service:
        cloud = {
            "s3_endpoint": service.endpoint, "s3_region": REGION, "s3_bucket": BUCKET,
            "s3_folder": "club", "s3_key_id": KEY_ID, "s3_secret": SECRET,
        }
    return {"destination": "local", "frequency": "weekly", "keep": 4, **cloud, **changes}


def page(admin):
    response = admin.get(reverse("backups"))
    assert response.status_code == 200
    return response.content.decode()


def words(html):
    """The text of a page, without tags and double spaces."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


# ── Who can use it ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("address", ADDRESSES)
@pytest.mark.parametrize("method", ["get", "post"])
def test_only_superusers_enter(client, address, method):
    installation.pause()
    change(new_recovery_key=recovery_key.show(RECOVERY_KEY))
    before = vars(BackupSettings.load())
    staff = ClubUserFactory(username="staff", is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(codename="access_admin"))
    staff.user_permissions.add(*Permission.objects.filter(content_type__app_label="core"))

    visitor = getattr(client, method)(reverse(address), values(keep=9))
    client.force_login(staff)
    member = getattr(client, method)(reverse(address), values(keep=9))

    assert reverse("wagtailadmin_login") in visitor.url
    assert member.url == reverse("wagtailadmin_home")
    after = vars(BackupSettings.load())
    assert {k: v for k, v in after.items() if k != "_state"} == {
        k: v for k, v in before.items() if k != "_state"
    }
    assert not OrmQ.objects.exists() and installation.is_paused()


def test_the_menu_shows_it_to_superusers_only(client, owner):
    staff = ClubUserFactory(username="staff", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="access_admin"))

    for user, shown in ((owner, True), (staff, False)):
        client.force_login(user)
        html = client.get(reverse("wagtailadmin_home")).content.decode()
        assert (reverse("backups") in html) is shown


def test_opening_the_page_starts_nothing(admin):
    assert "There is no good copy" in page(admin)
    assert not OrmQ.objects.exists() and not BackupRun.objects.exists()
    assert admin.get(reverse("backups_start")).status_code == 405


def test_the_script_waits_for_the_page(admin):
    """Wagtail puts it before the content, so without ``defer`` it finds nothing."""
    for html in (page(admin), admin.post(reverse("backups_new_key")).content.decode()):
        (tag,) = re.findall(r"<script[^>]*admin_backups[^>]*>", html)
        assert " defer" in tag


# ── The settings ───────────────────────────────────────────────────────────


def test_the_settings_are_saved_and_the_secret_is_never_shown(admin, service):  # noqa: F811
    response = admin.post(reverse("backups"), values(service, frequency="daily", keep=7), follow=True)

    saved = BackupSettings.load()
    assert (saved.frequency, saved.keep, saved.s3_bucket) == ("daily", 7, BUCKET)
    assert saved.s3_secret == SECRET
    html = response.content.decode() + page(admin)
    assert SECRET not in html and SECRET[-4:] in html
    entry = ModelLogEntry.objects.get(action="wagtail.edit")
    assert entry.object_id == "1" and SECRET not in str(vars(entry))

    # An empty field keeps the key.
    admin.post(reverse("backups"), values(service, s3_secret=""))
    assert BackupSettings.load().s3_secret == SECRET


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("s3_endpoint", "http://storage.example.com"),
        ("s3_endpoint", "storage.example.com"),
        ("s3_endpoint", "https://user:password@storage.example.com"),
        ("s3_endpoint", "https://storage.example.com/bucket"),
        ("s3_endpoint", "https://storage.example.com:port"),
        ("s3_endpoint", "https://1.2.3.999"),
        ("s3_endpoint", f"https://{'a' * 64}.example.com"),
        ("s3_endpoint", "https://storage..example.com"),
        ("s3_region", "EU South"),
        ("s3_bucket", "../bucket"),
        ("s3_folder", "a/../../b"),
        ("s3_key_id", "two words"),
        ("keep", 1),
        ("keep", 61),
        ("frequency", "hourly"),
    ],
)
def test_a_wrong_value_is_explained_next_to_its_field(admin, field, value):
    response = admin.post(reverse("backups"), values(**{field: value}))

    assert list(response.context["form"].errors) == [field]
    html = response.content.decode()
    tag = re.search(rf'<(?:input|select)[^>]*id="id_{field}"[^>]*>', html)[0]
    assert f'href="#id_{field}"' in html
    assert 'aria-invalid="true"' in tag and "autofocus" in tag
    described_by = re.search(r'aria-describedby="([^"]+)"', tag)[1].split()
    assert f"id_{field}-errors" in described_by
    for name in described_by:
        assert f'id="{name}"' in html
    assert BackupSettings.load().keep == 4


def test_the_cloud_needs_all_its_fields_and_the_recovery_key(admin, service):  # noqa: F811
    response = admin.post(reverse("backups"), values(destination="s3"))
    assert set(response.context["form"].errors) == {
        "destination", "s3_region", "s3_bucket", "s3_key_id", "s3_secret"
    }

    response = admin.post(reverse("backups"), values(service, destination="s3"))
    assert set(response.context["form"].errors) == {"destination"}
    assert BackupSettings.load().destination == Destination.LOCAL

    change(new_recovery_key=recovery_key.show(RECOVERY_KEY))  # not confirmed yet
    response = admin.post(reverse("backups"), values(service, destination="s3"))
    assert set(response.context["form"].errors) == {"destination"}

    change(recovery_key=recovery_key.show(RECOVERY_KEY))
    admin.post(reverse("backups"), values(service, destination="s3"))
    assert BackupSettings.load().destination == Destination.S3


def test_a_change_of_place_says_what_happens_to_the_old_copies(admin, service):  # noqa: F811
    change(recovery_key=recovery_key.show(RECOVERY_KEY))
    BackupRun.objects.create(state="done", destination="local", copy_id="x", size=1, sent=1)

    response = admin.post(
        reverse("backups"), values(service, destination="s3"), follow=True
    )

    assert "The copies already made stay where they are" in response.content.decode()
    assert "1 copy is in another place" in words(response.content.decode())


# ── The test of the connection ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "The test worked"),
        ({"s3_secret": "wrong"}, str(Problem.REFUSED.label)),
        ({"s3_bucket": "another-bucket"}, str(Problem.NO_BUCKET.label)),
        ({"s3_endpoint": "http://127.0.0.1:1"}, str(Problem.UNREACHABLE.label)),
    ],
)
def test_the_connection_is_tried_with_the_saved_values(admin, service, changes, expected):  # noqa: F811
    response = admin.post(reverse("backups"), values(service, test="1", **changes), follow=True)

    html = response.content.decode()
    assert expected in html
    # The text of the service has the secret, in the fake one.
    assert SECRET not in html and "private text" not in html
    assert service.files == {}


def test_the_folder_of_the_server_can_be_tried_too(admin):
    response = admin.post(reverse("backups"), values(test="1"), follow=True)

    assert "The test worked" in response.content.decode()


def test_a_test_needs_the_whole_address(admin, service):  # noqa: F811
    response = admin.post(reverse("backups"), values(service, test="1", s3_secret=""))

    assert set(response.context["form"].errors) == {"s3_secret"}


# ── The recovery key ───────────────────────────────────────────────────────


def create_key(admin):
    response = admin.post(reverse("backups_new_key"))
    assert "no-store" in response["Cache-Control"]
    (key,) = set(KEY.findall(response.content.decode()))
    return key


def test_the_key_is_shown_once_and_works_only_when_confirmed(admin):
    key = create_key(admin)

    assert BackupSettings.load().recovery_key == ""
    for address in ("backups", "backups_confirm_key"):
        html = admin.get(reverse(address)).content.decode()
        assert key not in html and key[-9:] not in html and key[-4:] not in html
    assert admin.get(reverse("backups_new_key")).url == reverse("backups")

    admin.post(reverse("backups_confirm_key"), {"ending": key[-9:].lower()})

    saved = BackupSettings.load()
    assert (saved.recovery_key, saved.new_recovery_key) == (key, "")
    assert saved.recovery_key_since
    html = page(admin)
    assert recovery_key.name_of(recovery_key.read(key)) in html
    assert key[-4:] not in html
    entry = ModelLogEntry.objects.get(action="backups.recovery_key")
    assert key not in str(vars(entry))


@pytest.mark.parametrize("ending", ["", "ABCD", "WRONG-KEY1"])
def test_a_wrong_ending_does_not_confirm(admin, ending):
    key = create_key(admin)

    for text in (ending, key[-4:]):
        response = admin.post(reverse("backups_confirm_key"), {"ending": text})
        html = response.content.decode()
        assert response.context["form"].errors
        assert 'href="#id_ending"' in html and "autofocus" in html
        assert key not in html
    assert BackupSettings.load().recovery_key == ""


def test_a_new_key_leaves_the_old_one_in_use_until_the_proof(admin):
    old = recovery_key.show(RECOVERY_KEY)
    change(recovery_key=old, recovery_key_since=timezone.now())

    key = create_key(admin)
    assert BackupSettings.load().recovery_key == old

    response = admin.post(reverse("backups_confirm_key"), {"ending": key}, follow=True)
    assert BackupSettings.load().recovery_key == key
    assert "Keep the earlier one too" in response.content.decode()


def test_the_keys_of_another_secret_key_are_told(client, owner, settings):
    change(recovery_key=recovery_key.show(RECOVERY_KEY), s3_secret=SECRET)
    settings.SECRET_KEY = "another key of the server" * 3
    client.force_login(owner)

    assert "the SECRET_KEY of the server has changed" in page(client)


def test_a_save_encrypts_the_keys_with_the_new_secret_key(client, owner, settings):
    key = recovery_key.show(RECOVERY_KEY)
    change(recovery_key=key, s3_secret=SECRET)
    settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
    settings.SECRET_KEY = "another key of the server" * 3
    client.force_login(owner)

    assert client.post(reverse("backups"), values()).status_code == 302

    settings.SECRET_KEY_FALLBACKS = []
    saved = BackupSettings.load()
    assert (saved.recovery_key, saved.s3_secret) == (key, SECRET)


# ── What the page says ─────────────────────────────────────────────────────


def test_a_copy_from_the_button_to_the_list(admin, owner):
    response = admin.post(reverse("backups_start"), follow=True)
    html = response.content.decode()
    assert "data-active" in html and "Waiting for the background worker" in html
    assert "Make a copy now" not in html
    response = admin.post(reverse("backups_start"), follow=True)
    assert "A copy is already waiting or at work" in response.content.decode()

    (job,) = OrmQ.objects.all()
    jobs.run(*job.task["args"])

    text = words(page(admin))
    assert "Last good copy:" in text
    assert "by hand, owner" in text
    assert "data-active" not in page(admin)
    assert "The copies are on this same server" in text


def test_a_failure_is_explained(admin):
    BackupRun.objects.create(
        state="failed", destination="local", problem=Problem.DISK, finished_at=timezone.now()
    )

    text = words(page(admin))

    assert "The last copy did not work." in text
    assert text.count(str(Problem.DISK.label)) == 2  # above and in the list


def test_the_page_warns_when_the_worker_is_not_there(admin):
    Schedule.objects.update(next_run=timezone.now() + timedelta(minutes=5))
    assert "The background worker is not running" not in page(admin)

    Schedule.objects.update(next_run=timezone.now() - timedelta(hours=2))
    assert "The background worker is not running" in page(admin)


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"frequency": "off"}, "The automatic copies are off"),
        ({"active_since": timezone.now() - timedelta(days=60)}, "have missed their time"),
    ],
)
def test_the_page_warns_when_no_copy_is_coming(admin, changes, text):
    assert text not in words(page(admin))

    change(**changes)

    assert text in words(page(admin))


# ── The pause after a restore ──────────────────────────────────────────────


@pytest.fixture()
def paused(admin):
    installation.pause()
    return admin


def test_a_restored_site_makes_no_copy_until_somebody_answers(paused):
    BackupRun.objects.create(state="done", destination="local", copy_id="x", size=1, sent=1)
    html = page(paused)
    assert "This site comes from a copy" in html
    assert reverse("backups_end_pause") in html and reverse("backups_start") not in html
    assert "Another server" in html

    response = paused.post(reverse("backups_start"), follow=True)

    assert "it makes no copies until" in words(response.content.decode())
    # A new choice of the place or of the days is not an answer.
    paused.post(reverse("backups"), values(frequency="daily"))
    assert BackupSettings.load().frequency == "daily"
    assert installation.is_paused()
    assert not OrmQ.objects.exists()


def test_the_question_says_who_should_answer_yes(paused):
    made = {"state": "done", "copy_id": "x", "size": 1, "sent": 1}
    here, there = installation.name(), "site-0123456789ab"
    text = words(paused.get(reverse("backups_end_pause")).content.decode())
    assert "Only the real site should make copies" in text
    assert "This server never deletes them" in text and "Every week" in text
    assert "Nothing changes for the copies" not in text

    # A restore on the same server.
    BackupRun.objects.create(**made, destination="local", installation=here)
    text = words(paused.get(reverse("backups_end_pause")).content.decode())
    assert "Nothing changes for the copies" in text and "never deletes them" not in text

    # After a move the person finds here what to delete.
    BackupRun.objects.create(
        **made, destination="s3", place="s3.example.com/bucket", key_name="ab12", installation=there
    )
    change(frequency="off")
    text = words(paused.get(reverse("backups_end_pause")).content.decode())
    assert f"s3.example.com/bucket/ab12/{there}" in text
    assert "The automatic copies stay off" in text and "Every week" not in text


def test_only_the_answer_ends_the_pause(paused):
    change(active_since=timezone.now() - timedelta(days=90))
    response = paused.post(reverse("backups_end_pause"), {})
    assert response.context["form"].errors and installation.is_paused()
    assert 'href="#id_is_real"' in response.content.decode()

    response = paused.post(reverse("backups_end_pause"), {"is_real": "on"}, follow=True)

    assert not installation.is_paused()
    html = response.content.decode()
    assert reverse("backups_start") in html and "have missed their time" not in words(html)
    assert ModelLogEntry.objects.filter(action="backups.end_pause").count() == 1
    jobs.nightly()
    assert BackupRun.objects.count() == 1


def test_the_pages_open_when_the_folder_is_of_another_user(admin, out_of_reach):  # noqa: F811
    reason = "a command typed as root"
    BackupRun.objects.create(
        state="done", destination="local", installation="site-00112233aabb", copy_id="x",
        size=1, sent=1,
    )
    assert admin.get(reverse("wagtailadmin_home")).status_code == 200
    html = page(admin)
    question = admin.get(reverse("backups_end_pause"))
    assert question.status_code in (200, 302)
    # The site does not know its name now, so it does not say that a copy is of somebody else.
    assert "delete those yourself" not in words(html) and "Another server" not in words(html)

    if installation.is_out_of_reach():
        assert question.url == reverse("backups")
        assert reason in words(html) and "This site comes from a copy" not in words(html)
        assert reason in words(admin.get(reverse("wagtailadmin_home")).content.decode())
        assert reverse("backups_start") not in html
        response = admin.post(reverse("backups_start"), follow=True)
        assert reason in words(response.content.decode())
        assert BackupRun.objects.count() == 1
    response = admin.post(reverse("backups_end_pause"), {"is_real": "on"})
    assert response.url == reverse("backups")
    response = admin.post(reverse("backups"), {**values(), "test": "1"}, follow=True)
    assert "The settings are saved" in words(response.content.decode())


def test_there_is_no_question_without_a_restore(admin):
    response = admin.get(reverse("backups_end_pause"))
    assert response.url == reverse("backups")


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"failing_since": timezone.now()}, "The copies do not work. First failure:"),
        ({"active_since": timezone.now() - timedelta(days=60)}, "older than it should be"),
    ],
)
def test_the_home_page_tells_superusers_only(client, owner, changes, text):
    staff = ClubUserFactory(username="staff", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="access_admin"))

    def home(user):
        client.force_login(user)
        return client.get(reverse("wagtailadmin_home")).content.decode()

    assert "The backups of the site need you" not in home(owner)
    change(**changes)
    assert text in home(owner)
    installation.pause()
    assert "This site comes from a copy" in home(owner)
    assert "The backups of the site need you" not in home(staff)
