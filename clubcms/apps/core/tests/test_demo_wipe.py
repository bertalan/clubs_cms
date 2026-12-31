"""A reload of the demo leaves nothing of what visitors wrote, neither rows nor files."""

import datetime
import os
import time
import uuid
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from django.apps import apps
from django.conf import settings as django_settings
from django.contrib.auth.models import Group
from django.contrib.postgres.search import SearchVectorField
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.management.color import no_style
from django.db import connection, models
from django.test import Client
from django.utils import timezone
from django_q.models import OrmQ, Schedule
from django_q.tasks import async_task
from wagtail.images.models import Image, Rendition
from wagtail.models import Collection, GroupPagePermission, ModelLogEntry, Page, Site

from apps.core.backups.models import BackupRun, BackupSettings
from apps.core.demo import reload, wipe
from apps.core.models import LibraryVulnerability
from apps.core.storage import PrivateMediaStorage
from apps.core.tests.test_demo_photos import image as demo_photo
from apps.core.theming.models import Theme
from apps.factories import ClubUserFactory, ImageFactory, PhotoUploadFactory
from apps.members.models import ClubUser
from apps.website.models import HomePage, PaymentSettings

pytestmark = pytest.mark.django_db

MARK = "visitor-mark"


@pytest.fixture(autouse=True)
def folders(settings, tmp_path):
    settings.DEMO_SITE = True
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT.mkdir()
    settings.PRIVATE_MEDIA_ROOT.mkdir()


@pytest.fixture()
def superuser():
    user = ClubUserFactory(username="owner", is_superuser=True, is_staff=True)
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def tables():
    """The tables of the database, without the two that no model describes."""
    without_model = {"django_migrations", django_settings.CACHES["default"]["LOCATION"]}
    return set(connection.introspection.table_names()) - without_model


def count(table, where=""):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT count(*) FROM {connection.ops.quote_name(table)} AS t {where}")
        return cursor.fetchone()[0]


def traces():
    """The tables with a row that says MARK in any column."""
    return [table for table in tables() if count(table, f"WHERE t::text ILIKE '%{MARK}%'")]


def files():
    roots = (django_settings.MEDIA_ROOT, django_settings.PRIVATE_MEDIA_ROOT)
    return {path for root in roots for path in Path(root).rglob("*") if path.is_file()}


# ── The list ───────────────────────────────────────────────────────────────


def test_every_table_is_wiped_or_in_the_list():
    kept = {apps.get_model(label)._meta.db_table for label in wipe.KEPT}

    assert {model._meta.db_table for model in wipe.tables()} == tables()
    assert kept <= tables()


def test_what_the_site_keeps_of_its_own():
    """Think twice before you add one: a visitor must not be able to write there."""
    ours = {label for label in wipe.KEPT if apps.get_model(label).__module__.startswith("apps.")}

    assert ours == {
        "core.BackupRun",
        "core.BackupSettings",
        "core.LibraryVulnerability",
        "core.Theme",
        "members.ClubUser",
        "members.ClubUser_groups",
        "members.ClubUser_user_permissions",
        "website.PaymentSettings",
    }


def value_for(field, number):
    """Something that the column accepts."""
    if field.is_relation:
        return value_for(field.target_field, number)
    if isinstance(field, models.UUIDField):
        return uuid.uuid4()
    if isinstance(field, models.DateTimeField):
        return timezone.now()
    if isinstance(field, models.DateField):
        return datetime.date(2026, 1, 1)
    if isinstance(field, models.DurationField):
        return datetime.timedelta(1)
    if isinstance(field, models.BooleanField):
        return False
    if field.get_internal_type() == "JSONField":  # and the StreamField of Wagtail
        return "{}"
    if isinstance(field, models.GenericIPAddressField):
        return "203.0.113.9"
    if isinstance(field, (models.DecimalField, models.FloatField)):
        return Decimal(1)
    if isinstance(field, (models.CharField, models.TextField, models.FileField)):
        return f"{number}{MARK}"[: field.max_length]
    if isinstance(field, (models.IntegerField, models.AutoField)):
        return number
    return "" if isinstance(field, SearchVectorField) else None


def fill(model, number=31234):  # also for the smallest column
    """A row in the table of the model. The links are checked only at a commit, not here."""
    fields = model._meta.local_concrete_fields
    columns = ", ".join(connection.ops.quote_name(field.column) for field in fields)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {connection.ops.quote_name(model._meta.db_table)} ({columns}) "
            f"VALUES ({', '.join(['%s'] * len(fields))})",
            [value_for(field, number) for field in fields],
        )


def test_a_row_in_every_table_goes():
    """Also in the tables of tomorrow: this test knows no name."""
    for model in wipe.tables():
        fill(model)

    wipe.wipe_database()

    of_the_list = {apps.get_model(label)._meta.db_table for label in wipe.KEPT}
    assert [table for table in tables() - of_the_list if count(table)] == []
    connection.check_constraints()


def test_after_a_reload_nothing_of_a_visitor_is_left(superuser, monkeypatch, tmp_path):
    monkeypatch.setattr(reload, "backup_database", lambda: tmp_path / "copy.sql.gz")
    for model in wipe.tables():
        if wipe.KEPT.get(model._meta.label) != wipe.ALL_ROWS:
            fill(model)
    async_task("apps.website.services_newsletter.send", MARK)
    Client().force_login(ClubUserFactory(username=f"{MARK}-2"))
    superuser.photo = ImageFactory(title=MARK)
    superuser.save()
    superuser.photo.get_rendition("width-20")
    PhotoUploadFactory(title=MARK)
    ImageFactory(title=MARK, file__filename=f"{MARK}.jpg")
    cache.set("limit:203.0.113.9", MARK)
    visitor_files = files()
    assert len(visitor_files) >= 4 and len(traces()) > 100

    assert reload.run_now(StringIO(), no_style()) == reload.State.DONE

    assert traces() == []
    assert count(django_settings.CACHES["default"]["LOCATION"]) == 0
    assert not files() & visitor_files
    connection.check_constraints()
    # The same as on a new site
    assert ClubUser.objects.filter(username__startswith="demo_").count() == 10
    assert ClubUser.objects.count() == 11


# ── What stays ─────────────────────────────────────────────────────────────


def test_the_superusers_keep_their_login(client, superuser):
    visitor = ClubUserFactory(username=MARK)
    EmailAddress.objects.create(user=visitor, email=visitor.email)
    editors = Group.objects.get(name="Editors")
    for user in (superuser, visitor):
        user.groups.add(editors)
    superuser.photo = ImageFactory(title=MARK)
    superuser.save()
    client.force_login(superuser)
    Client().force_login(visitor)

    wipe.wipe_database()

    assert list(ClubUser.objects.all()) == [superuser]
    assert superuser.has_usable_password()
    assert list(EmailAddress.objects.values_list("user", flat=True)) == [superuser.pk]
    assert list(superuser.groups.all()) == [editors]
    assert list(Session.objects.values_list("pk", flat=True)) == [client.session.session_key]
    superuser.refresh_from_db()
    assert superuser.photo is None


def test_the_second_step_of_the_superusers_stays(superuser):
    visitor = ClubUserFactory(username=MARK)
    for user in (superuser, visitor):
        for type_ in Authenticator.Type:
            Authenticator.objects.create(user=user, type=type_, data={"secret": "encrypted"})

    wipe.wipe_database()

    left = Authenticator.objects.values_list("user", "type")
    assert sorted(left) == sorted((superuser.pk, type_) for type_ in Authenticator.Type)


def test_the_themes_and_the_settings_of_the_backups_stay(superuser):
    themes = list(Theme.objects.values())
    backups = BackupSettings.load()
    backups.s3_secret = "key-of-the-storage"
    backups.save()
    BackupRun.objects.create(user=superuser, state=BackupRun.State.DONE)

    wipe.wipe_database()

    assert themes and list(Theme.objects.values()) == themes
    assert BackupSettings.load().s3_secret == "key-of-the-storage"
    assert BackupRun.objects.get().user == superuser


def test_only_the_test_keys_of_the_payments_stay():
    site = Site.objects.get(is_default_site=True)
    PaymentSettings.objects.create(
        site=site,
        stripe_test_enabled=True,
        stripe_test_secret_key="sk_test_1",
        paypal_test_secret="paypal-test",
        paypal_live_secret="paypal-live",
        stripe_live_secret_key="sk_live_1",
        bank_transfer_enabled=True,
        bank_iban="IT60X0542811101000000123456",
        bank_transfer_expiry_days=9,
    )

    wipe.wipe_database()

    payments = PaymentSettings.objects.get(site=site)
    assert payments.stripe_test_enabled
    assert payments.stripe_test_secret_key == "sk_test_1"
    assert payments.paypal_test_secret == "paypal-test"
    assert (payments.paypal_live_secret, payments.stripe_live_secret_key) == ("", "")
    assert (payments.bank_transfer_enabled, payments.bank_iban) == (False, "")
    assert payments.bank_transfer_expiry_days == 5


def test_the_rest_of_the_list_stays():
    root = Page.objects.get(depth=1)
    permissions = GroupPagePermission.objects.filter(page=root).count()
    home = root.add_child(instance=HomePage(title="Home", slug="old-home"))
    GroupPagePermission.objects.create(
        group=Group.objects.get(name="Editors"),
        page=home,
        permission=GroupPagePermission.objects.first().permission,
    )
    Collection.objects.get(depth=1).add_child(name=MARK)
    schedules = Schedule.objects.count()
    LibraryVulnerability.objects.create(package="django", version="1", names=["X-1"])
    async_task("apps.notifications.tasks.process_notification_queue")
    async_task("apps.website.services_newsletter.send", MARK)
    for number in range(wipe.KEPT_NOTES + 5):
        reload._note(uuid.uuid4(), reload.State.DONE, number=number)

    wipe.wipe_database()

    assert schedules and Schedule.objects.count() == schedules
    assert LibraryVulnerability.objects.exists()
    assert [job.func() for job in OrmQ.objects.all()] == [
        "apps.notifications.tasks.process_notification_queue"
    ]
    notes = ModelLogEntry.objects.order_by("-timestamp")
    assert notes.count() == wipe.KEPT_NOTES
    assert notes.first().data["number"] == wipe.KEPT_NOTES + 4
    assert GroupPagePermission.objects.count() == permissions
    assert Site.objects.get().root_page == root
    assert Page.objects.get().numchild == 0
    assert Collection.objects.get().numchild == 0


def test_a_demo_photo_stays_without_the_changes_of_an_editor(monkeypatch):
    monkeypatch.setattr(
        wipe.DemoLoader, "is_right", staticmethod(lambda image, key: "good" in image.file.name)
    )
    right = demo_photo("Demo: hero_homepage", "demo_1a2b3c4d_good.jpg")
    demo_photo("Demo: hero_homepage", "demo_1a2b3c4e_good.jpg")
    demo_photo("Demo: hero_about", "demo_1a2b3c4f.jpg")
    demo_photo(MARK, "demo_1a2b3c40_good.jpg")
    right.description = MARK
    right.focal_point_x = right.focal_point_y = 3
    right.focal_point_width = right.focal_point_height = 2
    right.uploaded_by_user = ClubUserFactory(username=MARK)
    right.collection = Collection.objects.get(depth=1).add_child(name=MARK)
    around_the_point = right.get_rendition("fill-30x30")
    right.set_focal_point(None)
    kept = right.get_rendition("fill-30x30"), right.get_rendition("width-30")
    assert kept[0] != around_the_point
    right.save()
    right.tags.add(MARK)

    wipe.wipe_database()

    photo = Image.objects.get()
    assert photo.pk == right.pk
    assert photo.description == wipe.DESCRIPTIONS["hero_homepage"]
    assert not photo.has_focal_point()
    assert photo.uploaded_by_user is None
    assert photo.collection.depth == 1
    assert not photo.tags.exists()
    assert (photo.width, photo.file.name) == (right.width, right.file.name)
    # To make them again takes time.
    assert set(photo.renditions.all()) == set(kept)


# ── Files ──────────────────────────────────────────────────────────────────


def test_the_files_without_a_row_go(settings, tmp_path):
    upload = PhotoUploadFactory()
    image = ImageFactory(title=MARK)
    image.get_rendition("width-20")
    PrivateMediaStorage().save("held_photos/x.jpg", ContentFile(b"x"))
    (settings.MEDIA_ROOT / "exports").mkdir()
    (settings.MEDIA_ROOT / "exports" / ".hidden").touch()
    (settings.MEDIA_ROOT / ".gitkeep").touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").touch()
    (settings.MEDIA_ROOT / "link").symlink_to(outside)
    (settings.MEDIA_ROOT / "link.txt").symlink_to(outside / "precious.txt")
    copies = settings.PRIVATE_MEDIA_ROOT / "backups"
    copies.mkdir()
    (copies / "mine.sql.gz").touch()
    kept = {settings.MEDIA_ROOT / ".gitkeep", copies / "mine.sql.gz"}
    assert len(files() - kept) >= 5 and upload.file

    in_use = Path(image.file.path), Path(Rendition.objects.get().file.path)
    assert wipe.wipe_files(time.time()) == 0
    assert files() >= {*in_use, *kept}

    wipe.wipe_database()
    assert wipe.wipe_files(time.time()) == 0

    assert files() == kept
    assert (outside / "precious.txt").exists()


def test_a_file_that_arrives_during_the_reload_stays(settings):
    old, new = settings.MEDIA_ROOT / "old.jpg", settings.MEDIA_ROOT / "new.jpg"
    old.touch()
    new.touch()
    os.utime(old, (1, 1))

    wipe.wipe_files(before=time.time() - 60)

    assert files() == {new}


@pytest.mark.parametrize("name", ["MEDIA_ROOT", "PRIVATE_MEDIA_ROOT"])
def test_a_folder_with_the_program_is_never_emptied(settings, name):
    settings.BASE_DIR = getattr(settings, name) / "program"
    settings.BASE_DIR.mkdir()
    (settings.BASE_DIR / "manage.py").touch()

    wipe.wipe_files(time.time())

    assert files() == {settings.BASE_DIR / "manage.py"}


def test_a_file_that_cannot_go_is_counted(settings, monkeypatch):
    (settings.MEDIA_ROOT / "one.jpg").touch()
    (settings.MEDIA_ROOT / "two.jpg").touch()
    unlink = os.unlink

    def refuse(path):
        if path.endswith("one.jpg"):
            raise PermissionError
        unlink(path)

    monkeypatch.setattr(os, "unlink", refuse)

    assert wipe.wipe_files(time.time()) == 1
    assert files() == {settings.MEDIA_ROOT / "one.jpg"}
