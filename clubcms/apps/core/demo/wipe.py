"""
Empty the whole site before a reload of the demo: every row and every file goes.

A new model needs nothing here, because its rows go. ``KEPT`` is the short list of what
stays, whole or in part. The tables are emptied one by one, without signals and without
cascades, in the transaction of the reload: PostgreSQL checks the links at its end.
"""

import os
import re
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.db import DEFAULT_DB_ALIAS, connection, models
from django.db.models import Q
from django_q.models import OrmQ, Task
from wagtail.images.models import Filter, Image, Rendition
from wagtail.models import Collection, ModelLogEntry, Page, Site
from wagtail.users.models import UserProfile

from apps.core.demo import uploads
from apps.core.demo.data_en import DATA
from apps.core.demo.loader import DemoLoader
from apps.core.demo.photos import photo_path
from apps.core.schedules import JOBS
from apps.members.models import ClubUser
from apps.website.models import PaymentSettings

NOTES = "demo.reload"  # the action of the notes about the reloads, in the audit log
KEPT_NOTES = 20
BACKUPS = "backups"  # in PRIVATE_MEDIA_ROOT: reload.py decides about these copies

# Of the photos of the demo, in the main language
DESCRIPTIONS = {row["key"]: row["description"] for row in DATA["images"]}

ALL_ROWS = "all"


def _of_superusers(path=""):
    return lambda: Q(**{f"{path}is_superuser": True})


def _sessions_of_superusers():
    superusers = ClubUser.objects.filter(is_superuser=True).values_list("pk", flat=True)
    people = {str(pk) for pk in superusers}
    sessions = Session.objects.iterator()
    return Q(pk__in=[s.pk for s in sessions if s.get_decoded().get(SESSION_KEY) in people])


def _periodic_jobs():
    """Already in the queue, and the next turn can be a week away. They hold no data."""
    functions = {job.func for job in JOBS.values()}
    waiting = OrmQ.objects.iterator()
    return Q(pk__in=[job.pk for job in waiting if job.task.get("func") in functions])


def _last_notes():
    notes = ModelLogEntry.objects.filter(action=NOTES).order_by("-timestamp", "-pk")
    return Q(pk__in=list(notes.values_list("pk", flat=True)[:KEPT_NOTES]))


def _demo_photos(is_right=None):
    """The photos that the load would add again, byte for byte."""
    is_right, photos = is_right or DemoLoader.is_right, {}
    for image in DemoLoader.loaded_photos().order_by("pk"):
        key = image.title.removeprefix("Demo: ")
        if key in DESCRIPTIONS and key not in photos and is_right(image, key):
            photos[key] = image.pk
    return list(photos.values())


def _has_right_size(image, key):
    """A quick answer, for what happens many times between two reloads."""
    try:
        return image.file.size == photo_path(key).stat().st_size
    except FileNotFoundError:
        return False


def _key_without_focus():
    """What Wagtail writes in the cropped copies of a photo without a focal point."""
    return Filter("fill-1x1").get_cache_key(Image(collection_id=0))


def _copies_of(photos):
    return Q(image__in=photos, focal_point_key__in=["", _key_without_focus()])


# What stays, by model, with a function that says which rows. What is not here goes.
KEPT = {
    # Made by the migrations of Django
    "contenttypes.ContentType": ALL_ROWS,
    "auth.Permission": ALL_ROWS,
    "sites.Site": ALL_ROWS,
    # Made by the migrations of Wagtail: the roots of the two trees, the default site,
    # the languages and the workflows
    "wagtailcore.Page": lambda: Q(depth=1),
    "wagtailcore.Collection": lambda: Q(depth=1),
    "wagtailcore.Site": lambda: Q(is_default_site=True),
    "wagtailcore.Locale": ALL_ROWS,
    "wagtailcore.Workflow": ALL_ROWS,
    "wagtailcore.WorkflowTask": ALL_ROWS,
    "wagtailcore.WorkflowPage": ALL_ROWS,
    "wagtailcore.WorkflowContentType": ALL_ROWS,
    "wagtailcore.Task": ALL_ROWS,
    "wagtailcore.GroupApprovalTask": ALL_ROWS,
    "wagtailcore.GroupApprovalTask_groups": ALL_ROWS,
    # The groups of the admin and what they can do
    "auth.Group": ALL_ROWS,
    "auth.Group_permissions": ALL_ROWS,
    "wagtailcore.GroupPagePermission": ALL_ROWS,
    "wagtailcore.GroupCollectionPermission": ALL_ROWS,
    "wagtailcore.GroupSitePermission": ALL_ROWS,
    # The superusers and their login, with the second step
    "members.ClubUser": _of_superusers(),
    "members.ClubUser_groups": _of_superusers("clubuser__"),
    "members.ClubUser_user_permissions": _of_superusers("clubuser__"),
    "account.EmailAddress": _of_superusers("user__"),
    "mfa.Authenticator": _of_superusers("user__"),
    "wagtailusers.UserProfile": _of_superusers("user__"),
    "sessions.Session": _sessions_of_superusers,
    # Only the test keys: wipe_database() empties the other fields
    "website.PaymentSettings": ALL_ROWS,
    # The work of the site itself: the background jobs, the notes about the reloads, and
    # the warnings about the libraries, which otherwise leave by email again every week
    "django_q.Schedule": ALL_ROWS,
    "django_q.OrmQ": _periodic_jobs,
    "wagtailcore.ModelLogEntry": _last_notes,
    "core.LibraryVulnerability": ALL_ROWS,
    # What only a superuser can change. The themes come from the folders of the server
    "core.Theme": ALL_ROWS,
    "core.BackupSettings": ALL_ROWS,
    "core.BackupRun": ALL_ROWS,
    # The photos of the demo and their smaller copies: to make them again takes time
    "wagtailimages.Image": lambda: Q(pk__in=_demo_photos()),
    "wagtailimages.Rendition": lambda: _copies_of(_demo_photos()),
}


# ── Database ───────────────────────────────────────────────────────────────


def tables():
    """Every model with a table of its own, also the ones that only link two others."""
    return [
        model
        for model in apps.get_models(include_auto_created=True)
        if model._meta.managed and not model._meta.proxy
    ]


def _going(model):
    rows, kept = model._base_manager.all(), KEPT.get(model._meta.label)
    if kept is None:
        return rows
    return rows.none() if kept == ALL_ROWS else rows.exclude(kept())


def rows_to_wipe():
    """How many rows of each model go. It only reads."""
    counts = {model: _going(model).count() for model in tables() if not model._meta.auto_created}
    return {model: count for model, count in counts.items() if count}


def wipe_database():
    """Call it at the start of a transaction, and load the demo in the same one."""
    # A job that ends locks the results newest first, and the delete in another order: each
    # would wait for the other, and PostgreSQL stops one of them, which can be the reload. So
    # the queue waits to save its results until the end. Who only reads them does not wait.
    with connection.cursor() as cursor:
        table = connection.ops.quote_name(Task._meta.db_table)
        cursor.execute(f"LOCK TABLE {table} IN EXCLUSIVE MODE")
    # First all the questions: some answers need the rows of other tables.
    going = [_going(model) for model in tables()]
    Site.objects.update(root_page=Page.objects.get(depth=1))
    for rows in going:
        rows._raw_delete(DEFAULT_DB_ALIAS)

    _reset(PaymentSettings, keep=lambda name: name == "site" or "_test_" in name)
    _reset(Site, keep={"hostname", "port", "root_page", "is_default_site"}.__contains__)
    of_the_file = {"title", "file", "width", "height", "file_size", "file_hash", "created_at"}
    _reset(Image, keep=of_the_file.__contains__)
    for key, description in DESCRIPTIONS.items():
        Image.objects.filter(title=f"Demo: {key}").update(description=description)
    _cut_the_links()
    # The two roots have no children any more.
    Page.objects.update(numchild=0)
    Collection.objects.update(numchild=0)


def _cut_the_links():
    """What stays cannot name a row that is gone."""
    for model in map(apps.get_model, KEPT):
        for field in model._meta.concrete_fields:
            if not field.is_relation:
                continue
            there = field.related_model._base_manager.values("pk")
            broken = model._base_manager.filter(**{f"{field.attname}__isnull": False}).exclude(
                **{f"{field.attname}__in": there}
            )
            if field.null:
                broken.update(**{field.attname: None})
            else:
                broken._raw_delete(DEFAULT_DB_ALIAS)


def _reset(model, keep):
    """Put the first value back in the other fields."""
    model._base_manager.update(
        **{
            field.attname: field.get_default()
            for field in model._meta.concrete_fields
            if not field.primary_key and not keep(field.name)
        }
    )


# ── Files ──────────────────────────────────────────────────────────────────


def _named_by(rows):
    """The path of every file that these rows name."""
    paths = set()
    for field in rows.model._meta.concrete_fields:
        if isinstance(field, models.FileField):
            names = rows.values_list(field.name, flat=True).iterator()
            paths.update(field.storage.path(name) for name in names if name)
    return paths


def kept_files():
    """The files that the next reload does not delete."""
    photos = _demo_photos(_has_right_size)
    return set().union(
        _named_by(Image.objects.filter(pk__in=photos)),
        _named_by(Rendition.objects.filter(_copies_of(photos))),
        _named_by(UserProfile.objects.filter(user__is_superuser=True)),
    )


def is_copy_of_demo_photo(name):
    """
    Whether a new rendition comes from a photo of the demo. Its name says it:
    ``images/demo_1a2b3c4d.fill-80x80.jpg``, with a key before ``fill`` if it is cropped.
    """
    photo, key = [*Path(name).name.split("."), ""][:2]
    if re.fullmatch("[0-9a-f]{8}", key) and key != _key_without_focus():
        return False
    photos = Image.objects.filter(pk__in=_demo_photos(_has_right_size))
    return photo in {Path(path).stem for path in _named_by(photos)}


def _media_folders():
    """
    The public and the private folder of the uploads.

    Not a folder that also holds the program: that is a mistake in the settings.
    """
    program = Path(settings.BASE_DIR).resolve()
    for folder in (settings.MEDIA_ROOT, settings.PRIVATE_MEDIA_ROOT):
        if folder and not program.is_relative_to(Path(folder).resolve()):
            yield os.path.abspath(folder)


def files():
    """The path of every file that people sent, or that the site made of one."""
    for root in _media_folders():
        kept = {os.path.join(root, BACKUPS), os.path.join(root, ".gitkeep")}
        for folder, subfolders, names in os.walk(root):
            subfolders[:] = [name for name in subfolders if os.path.join(folder, name) not in kept]
            paths = (os.path.join(folder, name) for name in names)
            yield from (path for path in paths if path not in kept)


def wipe_files(before):
    """
    Delete the files that no row names, and return how many could not be deleted.

    Newer files than ``before`` stay: a visitor may be sending one right now. The next
    reload finds them. The links to other folders are not followed.
    """
    used = set().union(*(_named_by(model._base_manager.all()) for model in tables()))
    failed = 0
    for path in files():
        if path in used:
            continue
        try:
            if os.lstat(path).st_mtime <= before:
                os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            failed += 1
    # Not while a file arrives: it finds its folder, or makes it again.
    with uploads.one_at_a_time():
        _remove_empty_folders()
    return failed


def _remove_empty_folders():
    for root in _media_folders():
        for folder, _subfolders, _names in os.walk(root, topdown=False):
            if folder not in (root, os.path.join(root, BACKUPS)):
                try:
                    os.rmdir(folder)
                except OSError:  # there are files in it
                    pass
