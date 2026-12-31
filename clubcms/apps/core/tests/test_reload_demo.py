"""The button that replaces the demo site with new demo data, and its command."""

import gzip
import re
import stat
from datetime import timedelta
from io import StringIO
from pathlib import Path

import psycopg
import pytest
from django.apps import apps
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ
from wagtail.images.models import Image
from wagtail.models import Collection, ModelLogEntry, Page, ReferenceIndex, Site
from wagtail.search.models import IndexEntry

from apps.core import locks
from apps.core.demo import loader, reload, wipe
from apps.core.demo.reload import Problem, State
from apps.core.tests.test_demo_photos import image as demo_photo
from apps.factories import ClubUserFactory
from apps.website.models import FAQ, GalleryPage, HomePage, SiteSettings

pytestmark = pytest.mark.django_db

NAME = "Moto Club Test"


@pytest.fixture()
def url():
    return reverse("reload_demo")


@pytest.fixture()
def demo_site(settings):
    """A demo site with content of its own."""
    settings.DEMO_SITE = True
    settings.ALLOWED_HOSTS = ["demo.example.com", "testserver"]
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Old home", slug="old-home"))
    site = Site.objects.get(is_default_site=True)
    site.root_page = home
    site.save()
    SiteSettings.objects.update_or_create(site=site, defaults={"site_name": NAME})
    FAQ.objects.create(question="Old question", answer="Old answer")
    return site


@pytest.fixture()
def superuser():
    return ClubUserFactory(username="demo_owner", is_superuser=True, is_staff=True)


@pytest.fixture()
def admin(client, superuser):
    client.force_login(superuser)
    return client


@pytest.fixture()
def staff(client):
    """Enters the admin, but is not a superuser."""
    from django.contrib.auth.models import Permission

    user = ClubUserFactory(is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="access_admin"))
    client.force_login(user)
    return client


@pytest.fixture()
def no_backup(monkeypatch, tmp_path):
    """Skip pg_dump, which has its own tests."""
    monkeypatch.setattr(reload, "backup_database", lambda: tmp_path / "copy.sql.gz")


@pytest.fixture()
def other_connection():
    """Another process: a connection of its own to the test database."""
    options = connection.get_connection_params()
    names = ("host", "port", "user", "password", "dbname")
    with psycopg.connect(**{name: options[name] for name in names}, autocommit=True) as other:
        yield other


def rows():
    """The number of rows of every table, without the notes about the reload."""
    return {
        model._meta.label: model._base_manager.count()
        for model in apps.get_models()
        if model is not ModelLogEntry
    }


def queue(superuser):
    """Press the button. Returns the arguments that the worker gets."""
    reload.start(superuser)
    (job,) = OrmQ.objects.all()
    assert job.task["func"] == "apps.core.demo.reload.run"
    return job.task["args"]


def states():
    return [entry.data["state"] for entry in ModelLogEntry.objects.filter(action=reload.ACTION)][::-1]


# ── Who can use it ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("method", ["get", "post"])
def test_without_the_setting_the_page_does_not_exist(admin, demo_site, settings, url, method):
    settings.DEMO_SITE = False

    # Django looks for the address with a language before it answers 404
    response = getattr(admin, method)(url, {"site_name": NAME}, follow=True)

    assert response.status_code == 404
    assert not OrmQ.objects.exists()


def test_the_setting_is_off_by_default():
    from clubcms.settings import base

    assert base.DEMO_SITE is False


@pytest.mark.parametrize("method", ["get", "post"])
def test_staff_who_are_not_superusers_are_refused(staff, demo_site, url, method):
    response = getattr(staff, method)(url, {"site_name": NAME})

    assert response.status_code == 302
    assert response.url == reverse("wagtailadmin_home")
    assert not OrmQ.objects.exists()


def test_visitors_get_the_login_page(client, demo_site, url):
    response = client.post(url, {"site_name": NAME})

    assert response.status_code == 302
    assert reverse("wagtailadmin_login") in response.url
    assert not OrmQ.objects.exists()


@pytest.mark.parametrize("on", [True, False])
def test_the_menu_shows_it_to_superusers_of_a_demo(admin, demo_site, settings, url, on):
    settings.DEMO_SITE = on

    assert (url in admin.get(reverse("wagtailadmin_home")).content.decode()) is on


def test_the_menu_hides_it_from_staff(staff, demo_site, url):
    assert url not in staff.get(reverse("wagtailadmin_home")).content.decode()


# ── The confirmation page ──────────────────────────────────────────────────


def test_the_page_lists_the_rows_of_the_dry_run(admin, demo_site, url):
    response = admin.get(url)

    listed = dict(response.context["rows"])
    out = StringIO()
    call_command("reload_demo", stdout=out)
    dry_run = [line.split() for line in out.getvalue().split("would load")[0].splitlines()]
    counts = sorted(int(words[0]) for words in dry_run if len(words) == 2 and words[0].isdigit())
    assert sorted(listed.values()) == counts
    assert listed["FAQs"] == 1
    assert "Old answer" not in response.content.decode()


def test_opening_the_page_changes_nothing(admin, demo_site, url):
    before = rows()

    assert admin.get(url).status_code == 200

    assert rows() == before
    assert states() == []


@pytest.mark.parametrize("name", ["", "Another club"])
def test_a_wrong_site_name_starts_nothing(admin, demo_site, url, name):
    response = admin.post(url, {"site_name": name})

    assert response.status_code == 200
    assert response.context["form"].errors
    assert not OrmQ.objects.exists()
    html = response.content.decode()
    # The summary comes first and leads to the field, which has the focus
    assert html.index('href="#id_site_name"') < html.index('id="id_site_name"')
    field = html[html.index('id="id_site_name"') - 400 : html.index('id="id_site_name"') + 200]
    assert "autofocus" in field
    assert 'aria-invalid="true"' in field
    (described_by,) = re.findall(r'aria-describedby="([^"]+)"', field)
    for name in described_by.split():
        assert f'id="{name}"' in html


def test_the_right_name_queues_one_job(admin, superuser, demo_site, url):
    before = FAQ.objects.count()

    response = admin.post(url, {"site_name": f" {NAME.lower()} "}, follow=True)

    (job,) = OrmQ.objects.all()
    assert job.task["timeout"] == reload.JOB_SECONDS
    assert FAQ.objects.count() == before
    assert states() == [State.QUEUED]
    assert ModelLogEntry.objects.get(action=reload.ACTION).user == superuser
    html = response.content.decode()
    assert str(State.QUEUED.label) in html
    assert 'id="id_site_name"' not in html


# ── One at a time ──────────────────────────────────────────────────────────


def test_a_second_start_is_refused(admin, superuser, demo_site, url):
    reload.start(superuser)

    with pytest.raises(reload.AlreadyRunning):
        reload.start(superuser)
    admin.post(url, {"site_name": NAME})

    assert OrmQ.objects.count() == 1
    assert states() == [State.QUEUED]


def test_two_starts_at_the_same_time_queue_one_job(in_threads):
    def start():
        try:
            reload.start(None)
        except reload.AlreadyRunning:
            return "refused"
        return "queued"

    def clean():
        jobs, notes = OrmQ.objects.all(), ModelLogEntry.objects.filter(action=reload.ACTION)
        found = jobs.count(), notes.count()
        jobs.delete(), notes.delete()
        return found

    results = in_threads(start, start, start)
    (found,) = in_threads(clean)

    assert sorted(results) == ["queued", "refused", "refused"]
    assert found == (1, 1)


def test_nothing_starts_while_another_process_works(superuser, demo_site, other_connection):
    run = queue(superuser)
    other_connection.execute("SELECT pg_advisory_lock(%s)", [locks.RELOAD_RUN])

    with pytest.raises(reload.AlreadyRunning):
        reload.start(superuser)
    reload.run(*run)
    with pytest.raises(CommandError):
        call_command("reload_demo", "--apply")

    assert states() == [State.QUEUED]
    assert FAQ.objects.filter(question="Old question").exists()


@pytest.mark.parametrize("state", [State.BACKUP, State.DONE, State.FAILED])
def test_a_job_delivered_twice_runs_once(superuser, demo_site, state):
    """The queue does it with slow jobs, and a restored backup has the job in the queue."""
    run = queue(superuser)
    reload._note(run[0], state)

    reload.run(*run)

    assert states() == [State.QUEUED, state]
    assert FAQ.objects.filter(question="Old question").exists()


def test_after_a_dead_worker_it_can_start_again(superuser, demo_site):
    run = queue(superuser)
    reload._note(run[0], State.LOADING)

    status = reload.last_reload()
    assert (status.state, status.problem) == (State.FAILED, Problem.STOPPED)

    OrmQ.objects.all().delete()
    reload.start(superuser)
    assert reload.last_reload().state == State.QUEUED


def test_a_job_deleted_from_the_queue_does_not_block(superuser, demo_site):
    queue(superuser)
    OrmQ.objects.all().delete()

    assert not reload.last_reload().is_active


def test_an_old_request_is_dropped(superuser, demo_site):
    """The worker was off: nobody expects the reload any more."""
    run = queue(superuser)
    ModelLogEntry.objects.update(timestamp=timezone.now() - timedelta(hours=2))

    reload.run(*run)

    assert reload.last_reload().problem == Problem.LATE
    assert FAQ.objects.filter(question="Old question").exists()


def test_the_worker_checks_the_setting_too(superuser, demo_site, settings):
    run = queue(superuser)
    settings.DEMO_SITE = False

    reload.run(*run)

    assert reload.last_reload().problem == Problem.OFF
    assert FAQ.objects.filter(question="Old question").exists()


# ── The backup ─────────────────────────────────────────────────────────────


def test_the_backup_is_a_complete_private_copy(settings):
    path = reload.backup_database()

    assert path.is_relative_to(settings.PRIVATE_MEDIA_ROOT)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    text = gzip.decompress(path.read_bytes()).decode()
    assert "COPY public.wagtailcore_page " in text
    assert "PostgreSQL database dump complete" in text[-500:]
    assert "transaction_timeout" not in text  # PostgreSQL 16 stops there


def test_the_last_three_backups_stay(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in range(1, 6):
        (folder / f"demo_reload_2026010{day}_000000.sql.gz").touch()
    (folder / "mine.sql.gz").touch()

    path = reload.backup_database()

    assert sorted(file.name for file in folder.iterdir()) == [
        "demo_reload_20260104_000000.sql.gz",
        "demo_reload_20260105_000000.sql.gz",
        path.name,
        "mine.sql.gz",
    ]


@pytest.mark.parametrize(
    "script",
    [None, "echo half; exit 1", "echo half; exit 0"],
    ids=["no pg_dump", "error", "incomplete"],
)
def test_nothing_starts_without_a_backup(
    superuser, demo_site, settings, monkeypatch, tmp_path, script
):
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    programs = tmp_path / "bin"
    programs.mkdir()
    if script:
        (programs / "pg_dump").write_text(f"#!/bin/sh\n{script}\n")
        (programs / "pg_dump").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:/bin" if script else str(programs))
    run = queue(superuser)
    before = rows()

    reload.run(*run)

    assert rows() == before
    assert states() == [State.QUEUED, State.BACKUP, State.FAILED]
    assert reload.last_reload().problem == Problem.BACKUP
    assert list((tmp_path / "private/backups").iterdir()) == []


# ── The load ───────────────────────────────────────────────────────────────


def test_the_site_is_replaced(
    admin, superuser, demo_site, url, no_backup, django_capture_on_commit_callbacks
):
    run = queue(superuser)
    cache.set("old", "value")

    with django_capture_on_commit_callbacks(execute=True):
        reload.run(*run)

    status = reload.last_reload()
    assert status.state == State.DONE, status
    assert states() == [State.QUEUED, State.BACKUP, State.LOADING, State.DONE]
    assert not FAQ.objects.filter(question="Old question").exists()
    assert set(HomePage.objects.values_list("locale__language_code", flat=True)) == {"en", "it"}
    # The two galleries show the albums of the demo, without a choice in the admin
    roots = GalleryPage.objects.values_list("root_collection", flat=True)
    assert len(roots) == 2 and len(set(roots)) == 1
    assert Image.objects.filter(collection__in=Collection.objects.get(pk=roots[0]).get_children())
    # configure_sites ran after the flush, which makes the site again
    site = Site.objects.get(is_default_site=True)
    assert (site.hostname, site.port) == ("demo.example.com", 443)
    # Both indexes know the new pages
    page = HomePage.objects.first()
    assert IndexEntry.objects.filter(object_id=str(page.pk)).exists()
    assert ReferenceIndex.objects.filter(base_content_type__model="page").exists()
    assert cache.get("old") is None
    # No translation is more public than its original page
    out = StringIO()
    call_command("restrict_translations", stdout=out)
    assert "Translations to restrict: 0" in out.getvalue()
    assert "by hand" not in out.getvalue()
    # Nothing left to send, and the same superuser is still inside
    assert not OrmQ.objects.exists()
    html = admin.get(url).content.decode()
    assert "copy.sql.gz" in html
    assert status.data["photos"] == len(wipe.DESCRIPTIONS)
    assert superuser.email not in html


def test_every_reload_makes_the_same_albums(superuser, demo_site, no_backup):
    def albums():
        [root] = {page.root_collection for page in GalleryPage.objects.all()}
        photos = Image.objects.filter(collection__in=root.get_children())
        assert Collection.objects.count() == 2 + root.get_children().count()
        return {photo.title: photo.collection.name for photo in photos}

    call_command("reload_demo", "--apply", stdout=StringIO())
    first = albums()
    # What a visitor who can enter the admin may do
    GalleryPage.objects.update(root_collection=Collection.objects.last())
    Image.objects.update(collection=Collection.get_first_root_node())

    call_command("reload_demo", "--apply", stdout=StringIO())

    assert first and albums() == first


def test_card_images_of_earlier_versions_go_away(superuser, demo_site, no_backup, monkeypatch, settings, tmp_path):
    """They have names and numbers of members. Only after the load, because a file does not come back."""
    settings.MEDIA_ROOT = tmp_path
    card = tmp_path / "members/qr/AQR-2026-0001.png"
    card.parent.mkdir(parents=True)
    card.touch()

    def load(self, **options):
        assert card.exists()
        return True

    monkeypatch.setattr(loader.DemoLoader, "load", load)
    monkeypatch.setattr(reload, "call_after_the_load", lambda stdout: None)

    assert reload.run(*queue(superuser)) == State.DONE

    assert not card.exists()


@pytest.mark.parametrize("step", ["flush", "language", "command"])
def test_after_a_failed_load_the_site_is_the_same(
    admin, superuser, demo_site, url, no_backup, monkeypatch, step
):
    def fail(*args, **kwargs):
        raise ValueError("Key (email)=(member@example.com) already exists")

    # The load replaces it, but only the end of the transaction may delete the old file
    demo_photo("Demo: hero_homepage", "demo_4e5f6a7b.jpg")
    target = {
        "flush": (loader.DemoLoader, "_load_categories"),
        "language": (loader.DemoLoader, "_load_route_stops"),
        "command": (reload, "call_after_the_load"),
    }[step]
    monkeypatch.setattr(*target, fail)
    run = queue(superuser)
    before, files = rows(), default_storage.listdir("")
    photos = set(Path(default_storage.path("")).rglob("demo_*"))

    reload.run(*run)

    assert rows() == before
    assert default_storage.listdir("")[1] == files[1]
    assert set(Path(default_storage.path("")).rglob("demo_*")) == photos
    assert Site.objects.get().hostname == demo_site.hostname
    assert reload.last_reload().problem == Problem.LOAD
    # What went wrong, without the data in the error of the database
    html = admin.get(url).content.decode()
    assert str(Problem.LOAD.label) in html
    assert "ValueError" in html
    assert "member@example.com" not in html
    # Ready for another try
    assert 'id="id_site_name"' in html


def test_the_page_says_that_some_files_are_left(admin, superuser, demo_site, url, no_backup, monkeypatch):
    monkeypatch.setattr(loader.DemoLoader, "load", lambda self, **options: True)
    monkeypatch.setattr(reload, "call_after_the_load", lambda stdout: None)
    monkeypatch.setattr(wipe, "wipe_files", lambda before: 3)

    assert reload.run(*queue(superuser)) == State.DONE

    assert "Some files that visitors sent are still on the disk" in admin.get(url).text


def test_the_timeout_of_the_worker_is_a_failed_load(superuser, demo_site, no_backup, monkeypatch):
    from django_q.exceptions import TimeoutException

    def slow(*args, **kwargs):
        raise TimeoutException("too slow")

    monkeypatch.setattr(reload, "call_after_the_load", slow)
    run = queue(superuser)

    with pytest.raises(TimeoutException):
        reload.run(*run)

    assert reload.last_reload().problem == Problem.LOAD
    assert FAQ.objects.filter(question="Old question").exists()


# ── The command ────────────────────────────────────────────────────────────


def test_the_command_only_lists_without_apply(demo_site):
    before, out = rows(), StringIO()

    call_command("reload_demo", stdout=out)

    assert rows() == before
    assert states() == []
    assert "website.FAQ" in out.getvalue()
    assert "--apply" in out.getvalue()


def test_the_command_needs_the_setting(demo_site, settings):
    settings.DEMO_SITE = False

    with pytest.raises(CommandError, match="DEMO_SITE"):
        call_command("reload_demo", "--apply")

    assert FAQ.objects.filter(question="Old question").exists()


def test_the_command_reloads_at_once(superuser, demo_site, no_backup):
    call_command("reload_demo", "--apply", stdout=StringIO())

    assert states() == [State.BACKUP, State.LOADING, State.DONE]
    assert not OrmQ.objects.exists()
    assert not FAQ.objects.filter(question="Old question").exists()


def test_the_command_fails_when_the_reload_fails(demo_site, monkeypatch):
    def fail():
        raise reload.BackupError("disk full")

    monkeypatch.setattr(reload, "backup_database", fail)

    with pytest.raises(CommandError):
        call_command("reload_demo", "--apply", stdout=StringIO())

    assert FAQ.objects.filter(question="Old question").exists()
