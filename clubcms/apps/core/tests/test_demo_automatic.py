"""The demo site that reloads itself, and the two locks that keep a real club out of it."""

import os
import tempfile
from datetime import timedelta
from io import StringIO

import pytest
from django.core import checks
from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ, Schedule
from wagtail.models import ModelLogEntry, Site

from apps.core.demo import automatic, loader, reload
from apps.core.demo.reload import Problem, State
from apps.core.locks import RELOAD_RUN, if_free
from apps.core.schedules import sync_schedules
from apps.factories import ClubUserFactory
from apps.website.models import FAQ, PaymentSettings

from .test_reload_demo import NAME, demo_site, queue, states  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def every_half_hour(settings, demo_site, tmp_path):  # noqa: F811
    settings.DEMO_RESET_MINUTES = 30
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"


@pytest.fixture()
def superuser():
    return ClubUserFactory(username="owner", is_superuser=True, is_staff=True)


@pytest.fixture()
def admin(client, superuser):
    client.force_login(superuser)
    return client


@pytest.fixture()
def copies(settings, monkeypatch):
    """The copies of the database on the disk. The real pg_dump has its own tests."""
    folder = settings.PRIVATE_MEDIA_ROOT / "backups"
    folder.mkdir(parents=True)
    (folder / "demo_reload_old.sql.gz").touch()
    (folder / "mine.sql.gz").touch()

    def backup():
        path = folder / "demo_reload_new.sql.gz"
        path.touch()
        return path

    monkeypatch.setattr(reload, "backup_database", backup)
    return lambda: {file.name for file in folder.iterdir()}


@pytest.fixture()
def quick_load(copies, monkeypatch):
    """The reload without the content of the demo, which other tests load."""
    monkeypatch.setattr(loader.DemoLoader, "load", lambda self, **options: True)
    monkeypatch.setattr(reload, "call_after_the_load", lambda stdout: None)


@pytest.fixture()
def armed(quick_load, superuser):
    """A site that a superuser reloaded by hand. No note about it is left in the queue."""
    assert reload.run(*queue(superuser)) == State.DONE
    return Schedule.objects.get(name=automatic.NAME)


def age(minutes):
    """Make the notes about the reloads older."""
    ModelLogEntry.objects.update(timestamp=timezone.now() - timedelta(minutes=minutes))


# ── The two locks ──────────────────────────────────────────────────────────


def test_it_is_off_by_default():
    from clubcms.settings import base

    assert base.DEMO_RESET_MINUTES == 0


def test_the_settings_alone_start_nothing():
    """The mistake to survive: both lines in the .env of a real club."""
    sync_schedules()

    assert not Schedule.objects.filter(name=automatic.NAME).exists()
    assert automatic.run() == "off"
    assert not OrmQ.objects.exists()
    assert automatic.next_run() is None


def test_a_reload_by_hand_turns_it_on(superuser, quick_load):
    now = timezone.now()

    assert reload.run(*queue(superuser)) == State.DONE

    schedule = Schedule.objects.get(name=automatic.NAME)
    assert (schedule.schedule_type, schedule.minutes, schedule.repeats) == ("I", 30, -1)
    assert now + timedelta(minutes=29) < schedule.next_run < now + timedelta(minutes=31)
    assert automatic.next_run() == schedule.next_run


@pytest.mark.parametrize("name, value", [("DEMO_SITE", False), ("DEMO_RESET_MINUTES", 0)])
def test_without_a_setting_a_reload_by_hand_turns_nothing_on(
    superuser, quick_load, settings, name, value
):
    run = queue(superuser)
    setattr(settings, name, value)

    reload.run(*run)

    assert not Schedule.objects.filter(name=automatic.NAME).exists()


def test_the_command_and_a_failed_reload_turn_nothing_on(superuser, quick_load, monkeypatch):
    call_command("reload_demo", "--apply", stdout=StringIO())
    assert reload.last_reload().state == State.DONE
    assert not automatic.is_armed()

    def fail(stdout):
        raise ValueError

    monkeypatch.setattr(reload, "call_after_the_load", fail)
    assert reload.run(*queue(superuser)) == State.FAILED
    assert not automatic.is_armed()


@pytest.mark.parametrize("name, value", [("DEMO_SITE", False), ("DEMO_RESET_MINUTES", 0)])
@pytest.mark.parametrize("step", [sync_schedules, automatic.run])
def test_without_a_setting_it_forgets_the_reload_by_hand(armed, settings, name, value, step):
    """A demo that becomes the site of a club, and years later gets the line back."""
    old = getattr(settings, name)
    setattr(settings, name, value)
    step()
    setattr(settings, name, old)

    assert not automatic.is_armed()
    assert automatic.run() == "off"


def test_the_update_of_the_site_keeps_the_schedule(armed, settings):
    sync_schedules()
    assert Schedule.objects.get(name=automatic.NAME).next_run == armed.next_run

    settings.DEMO_RESET_MINUTES = 60
    sync_schedules()

    schedule = Schedule.objects.get(name=automatic.NAME)
    assert schedule.minutes == 60
    assert schedule.next_run > armed.next_run


@pytest.mark.parametrize(
    "minutes, demo, found",
    [(0, False, []), (30, True, []), (30, False, ["core.W004"]), (-5, True, ["core.E005"])],
)
def test_the_checks_of_the_setting(settings, minutes, demo, found):
    settings.DEMO_RESET_MINUTES, settings.DEMO_SITE = minutes, demo
    ids = ("core.W004", "core.E005")

    assert [message.id for message in checks.run_checks() if message.id in ids] == found


# ── Live payments ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "live",
    [
        {"payment_mode": "live"},
        {"stripe_live_enabled": True},
        {"paypal_live_enabled": True},
        # Typed, and not switched on: the reload would delete them
        {"stripe_live_secret_key": "sk_live_1"},
        {"stripe_live_webhook_secret": "whsec_1"},
        {"paypal_live_secret": "secret"},
    ],
)
def test_with_live_payments_nothing_is_deleted(admin, armed, live):
    PaymentSettings.objects.create(site=Site.objects.get(), **live)
    FAQ.objects.create(question="Written after the first reload", answer="-")
    assert automatic.next_run() is None

    assert automatic.run() == "queued"
    (job,) = OrmQ.objects.all()
    reload.run(*job.task["args"])

    assert reload.last_reload().problem == Problem.PAYMENTS
    assert FAQ.objects.exists()
    assert str(Problem.PAYMENTS.label) in admin.get(reverse("reload_demo")).content.decode()


def test_a_live_key_that_cannot_be_read_stops_it_too(armed, settings):
    """It is empty for the code, but in the database it is still there."""
    PaymentSettings.objects.create(site=Site.objects.get(), stripe_live_secret_key="sk_live_1")
    settings.SECRET_KEY = "a-new-secret-key"

    assert PaymentSettings.objects.get().stripe_live_secret_key == ""
    assert automatic.live_payments()


def test_the_test_keys_do_not_stop_it(armed):
    PaymentSettings.objects.create(
        site=Site.objects.get(), stripe_test_enabled=True, stripe_test_secret_key="sk_test_1"
    )

    assert not automatic.live_payments()


def test_the_command_refuses_live_payments_too(quick_load):
    PaymentSettings.objects.create(site=Site.objects.get(), payment_mode="live")

    with pytest.raises(CommandError, match="live payments"):
        call_command("reload_demo", "--apply", stdout=StringIO())

    assert FAQ.objects.exists()


# ── The work ───────────────────────────────────────────────────────────────


def test_the_schedule_queues_a_reload_without_a_copy(armed, copies):
    assert "demo_reload_new.sql.gz" in copies()
    FAQ.objects.create(question="From a visitor", answer="-")

    assert automatic.run() == "queued"
    (job,) = OrmQ.objects.all()
    assert job.task["timeout"] == reload.JOB_SECONDS
    assert reload.run(*job.task["args"]) == State.DONE

    assert not FAQ.objects.exists()
    assert states()[-3:] == [State.QUEUED, State.LOADING, State.DONE]
    assert copies() == {"mine.sql.gz"}
    # The next turn has not moved
    assert Schedule.objects.get(name=automatic.NAME).next_run == armed.next_run


def test_the_first_reload_by_hand_makes_a_copy_and_the_second_none(superuser, armed, copies):
    assert copies() == {"mine.sql.gz", "demo_reload_old.sql.gz", "demo_reload_new.sql.gz"}

    assert reload.run(*queue(superuser)) == State.DONE

    assert copies() == {"mine.sql.gz"}


def test_the_folder_of_a_killed_reload_goes(armed, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old, new = tmp_path / f"{reload.FOLDER}old", tmp_path / f"{reload.FOLDER}new"
    other = tmp_path / "other"
    for folder in (old, new, other):
        folder.mkdir()
        (folder / "demo_en.sqlite3").touch()
    for folder in (old, other):
        os.utime(folder, (0, 0))

    assert reload.run(*queue(None)) == State.DONE

    assert not old.exists()
    assert new.exists() and other.exists()  # another site can be using them


def test_two_reloads_never_wait_together(armed):
    assert automatic.run() == "queued"
    assert automatic.run() == "already running"
    assert OrmQ.objects.count() == 1


def test_after_a_failure_the_site_stays_and_the_next_turn_tries_again(admin, armed, monkeypatch):
    def fail(stdout):
        raise ValueError

    monkeypatch.setattr(reload, "call_after_the_load", fail)
    FAQ.objects.create(question="From a visitor", answer="-")
    automatic.run()
    (job,) = OrmQ.objects.all()

    assert reload.run(*job.task["args"]) == State.FAILED

    assert FAQ.objects.exists()
    html = admin.get(reverse("reload_demo")).content.decode()
    assert str(Problem.LOAD.label) in html
    OrmQ.objects.all().delete()
    assert automatic.run() == "queued"


def test_after_two_missed_turns_nobody_promises_a_time(armed):
    age(minutes=59)
    assert not automatic.is_late()
    assert automatic.next_run() == armed.next_run

    age(minutes=61)
    assert automatic.is_late()
    assert automatic.next_run() is None


@pytest.mark.parametrize("seconds, is_known", [(-60, True), (100, True), (150, False)])
def test_after_a_missed_turn_nobody_promises_the_next_one(armed, seconds, is_known):
    """The worker that moves the time is late by half a minute at most, or it is dead."""
    moment = timezone.now() - timedelta(seconds=seconds)
    Schedule.objects.filter(name=automatic.NAME).update(next_run=moment)

    assert automatic.next_run() == (moment if is_known else None)


# ── What a superuser sees ──────────────────────────────────────────────────


def test_the_page_says_what_is_missing(admin, settings):
    url = reverse("reload_demo")
    assert "waits for a first reload by hand" in admin.get(url).content.decode()

    settings.DEMO_RESET_MINUTES = 0
    assert "DEMO_RESET_MINUTES" in admin.get(url).content.decode()


@pytest.mark.parametrize("page", ["reload_demo", "wagtailadmin_home"])
def test_a_late_reload_is_easy_to_see(admin, armed, page):
    assert "does not work" not in admin.get(reverse(page)).content.decode()

    age(minutes=61)

    assert "does not work" in admin.get(reverse(page)).content.decode()


def test_the_home_page_says_that_the_last_reload_failed(admin, armed):
    reload._note("6f1e6f0e-6f0e-4f0e-8f0e-6f0e6f0e6f0e", State.FAILED, problem="load")

    assert str(Problem.LOAD.label) in admin.get(reverse("wagtailadmin_home")).content.decode()


def test_the_last_state_is_the_one_written_last(armed):
    """Also when the clock of the server goes back in between."""
    run = "6f1e6f0e-6f0e-4f0e-8f0e-6f0e6f0e6f0e"
    reload._note(run, State.LOADING)
    ahead = timezone.now() + timedelta(seconds=1)
    ModelLogEntry.objects.filter(uuid=run).update(timestamp=ahead)
    reload._note(run, State.DONE)

    assert reload.last_reload().state == State.DONE


def test_the_home_page_of_a_real_club_says_nothing(admin, settings):
    settings.DEMO_SITE = False

    assert "demo" not in admin.get(reverse("wagtailadmin_home")).content.decode().lower()


def test_the_page_says_what_happens_to_the_copy(admin, superuser, quick_load, settings):
    url = reverse("reload_demo")
    first = admin.get(url).content.decode()
    assert "A copy of the database is saved first" in first
    assert "The first automatic reload deletes this copy" in first

    reload.run(*queue(superuser))

    later = admin.get(url).content.decode()
    assert "A copy of the database is saved first" not in later
    assert "No copy of the database is saved" in later


# ── The visitors during a reload ───────────────────────────────────────────


def test_a_form_gets_an_answer_at_once(client, monkeypatch):
    monkeypatch.setattr(reload, "is_running", lambda: True)

    response = client.post(reverse("account_login"), {"login": "x", "password": "y"})

    assert response.status_code == 503
    assert response["Retry-After"] == "60"
    assert "was not saved" in response.text
    # The session ends with the reload: to send it again is not enough.
    assert "copy your text" in response.text and "enter again" in response.text
    assert client.get(reverse("account_login")).status_code == 200


def test_after_the_reload_the_forms_work(client):
    response = client.post(reverse("account_login"), {"login": "x", "password": "y"})

    assert response.status_code == 200


def test_a_real_club_does_not_ask(client, settings, monkeypatch):
    settings.DEMO_SITE = False
    monkeypatch.setattr(reload, "is_running", lambda: True)

    response = client.post(reverse("account_login"), {"login": "x", "password": "y"})

    assert response.status_code == 200


def test_the_lock_of_a_reload_is_seen_from_outside(in_threads):
    def work():
        with if_free(RELOAD_RUN):
            (seen,) = in_threads(reload.is_running)
            return seen

    assert in_threads(work) == [True]
    assert not reload.is_running()


# ── Files that stay on the disk ────────────────────────────────────────────


def _reload_and_read(admin, superuser, mailoutbox):
    """What the home page of the admin says, and how many emails left."""
    mailoutbox.clear()
    assert reload.run(*queue(superuser)) == State.DONE
    page = admin.get(reverse("wagtailadmin_home")).text
    return "Some files that visitors sent are still on the disk" in page, len(mailoutbox)


def _one_file(before):
    return 1


def _nothing_works(before):
    raise OSError("/secret/path")


@pytest.mark.parametrize("wipe_files", [_one_file, _nothing_works])
def test_files_that_stay_are_told_once_by_email(
    admin, superuser, quick_load, mailoutbox, monkeypatch, wipe_files
):
    read = lambda: _reload_and_read(admin, superuser, mailoutbox)  # noqa: E731

    assert read() == (False, 0)
    with monkeypatch.context() as patch:
        patch.setattr(reload.wipe, "wipe_files", wipe_files)
        assert read() == (True, 1)
        assert mailoutbox[0].to == [superuser.email]
        assert "could not delete" in mailoutbox[0].subject
        assert "/secret/path" not in mailoutbox[0].body
        assert read() == (True, 0)  # every half hour would be too often
    # The next reload tries again, and the problem is over.
    assert read() == (False, 0)
