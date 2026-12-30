"""
The limits of the files that visitors send to a demo site, so that they cannot fill it.

Whatever page takes a file, it passes here twice. ``DemoUploadHandler`` receives it in
memory, and a file over a limit becomes an error of its field. ``room_for`` is the last
check, when the storage writes the file.

The limits exist only during a request, see ``visit``: a reload, a command and the
background worker do the work of the site itself, and nothing stops them.

``apps.core.images`` and the storages import this module, so it cannot import models.
"""

import math
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from io import BytesIO
from pathlib import Path

import filetype
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import InMemoryUploadedFile, UploadedFile
from django.core.files.uploadhandler import FileUploadHandler
from django.db import connection
from django.utils import timezone
from django.utils.functional import lazy
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

MB = 1024 * 1024
MIN_FREE_BYTES, MIN_FREE_PART = 1024 * MB, 0.1  # of the disk: the larger one counts
SMALLER_COPIES = MB // 4  # for the preview that the site makes of a photo
RENDITIONS = "images/"  # the folder of the smaller copies that Wagtail makes
LOCK = 7204103  # see the other PostgreSQL locks in reload.py

_visit = ContextVar("demo_visit", default=None)


class UploadRefused(ValidationError):
    """A file over a limit of the demo, with a text for the person who sent it."""


# ── One request ────────────────────────────────────────────────────────────


class Visit:
    def __init__(self, request):
        self.request = request
        self.saved = []  # the storage and the name of each file
        self.has_smaller_photo = False

    def add(self, storage, name):
        self.saved.append((storage, name))
        if self.has_smaller_photo:
            self.has_smaller_photo = False
            text = _("This demo site made your photo smaller: it keeps at most %(size)s pixels.")
            messages.info(self.request, text % {"size": _photo_size()}, fail_silently=True)

    def take_back(self):
        """After a rollback no row names these files."""
        for storage, name in self.saved:
            storage.delete(name)
        self.saved = []
        list(messages.get_messages(self.request))  # they speak of what is gone


@contextmanager
def visit(request):
    token = _visit.set(Visit(request))
    try:
        yield _visit.get()
    finally:
        _visit.reset(token)


def current_visit():
    return _visit.get()


# ── Photos: used by clean_photo ────────────────────────────────────────────


def photo_box(width, height):
    """The largest size of a photo of this shape."""
    box = (settings.DEMO_PHOTO_WIDTH, settings.DEMO_PHOTO_HEIGHT)
    return box if width >= height else box[::-1]


def is_small_enough(file, size):
    """Whether a demo keeps a photo as it is. ``size`` is its width and height."""
    box = photo_box(*size)
    return file.size <= _max_bytes() and size[0] <= box[0] and size[1] <= box[1]


# ── What the site says ─────────────────────────────────────────────────────


def _photo_size():
    return f"{settings.DEMO_PHOTO_WIDTH} x {settings.DEMO_PHOTO_HEIGHT}"


def _shown(name):
    """The admin page that takes several files shows the errors as HTML."""
    return "".join(character for character in name if character not in "<>&\"'")


def _when():
    from apps.core.demo import automatic

    next_run = automatic.next_run()
    if next_run is None:
        return _("Try again after the next reload of the demo.")
    minutes = max(1, math.ceil((next_run - timezone.now()).total_seconds() / 60))
    return ngettext(
        "Everything is deleted in %(minutes)d minute: try again then.",
        "Everything is deleted in %(minutes)d minutes: try again then.",
        minutes,
    ) % {"minutes": minutes}


def too_large(name, is_photo=False):
    if is_photo:
        text = _("'%(name)s' is too large: on this demo site a photo can be up to %(max)d MB.")
        limit = settings.DEMO_PHOTO_MAX_MB
    else:
        text = _(
            "'%(name)s' is too large: on this demo site a file that is not a photo can be "
            "up to %(max)d MB."
        )
        limit = settings.DEMO_UPLOAD_MAX_MB
    return UploadRefused(text, code="too_large", params={"name": _shown(name), "max": limit})


def photo_still_too_large(name):
    return UploadRefused(
        _("'%(name)s' is too large, also after this site made it smaller. Choose another photo."),
        code="too_large",
        params={"name": _shown(name)},
    )


def animation_too_large(name):
    return UploadRefused(
        _(
            "The animation '%(name)s' is too large: on this demo site it can be up to "
            "%(max)d MB and %(size)s pixels."
        ),
        code="too_large",
        params={
            "name": _shown(name),
            "max": settings.DEMO_UPLOAD_MAX_MB,
            "size": _photo_size(),
        },
    )


def _help_for_photos(text):
    if not settings.DEMO_SITE:
        return str(text)
    note = _(
        "On this demo site photos can be up to %(max)d MB. For safety we keep only a "
        "smaller copy, at most %(size)s pixels."
    )
    note %= {"max": settings.DEMO_PHOTO_MAX_MB, "size": _photo_size()}
    return f"{text} {note}".strip()


def _help_for_files(text):
    if not settings.DEMO_SITE:
        return str(text)
    note = _("On this demo site a file can be up to %(max)d MB.")
    return f"{text} {note % {'max': settings.DEMO_UPLOAD_MAX_MB}}".strip()


# The help text of a field, with the limit when the site is a demo.
help_for_photos, help_for_files = lazy(_help_for_photos, str), lazy(_help_for_files, str)


# ── Room ───────────────────────────────────────────────────────────────────


def _max_bytes():
    return settings.DEMO_UPLOAD_MAX_MB * MB


def used():
    """Bytes of the files that the next reload deletes."""
    from apps.core.demo import wipe

    kept, total = wipe.kept_files(), 0
    for path in wipe.files():
        if path not in kept:
            try:
                total += Path(path).lstat().st_size
            except FileNotFoundError:
                pass
    return total


def _is_disk_low():
    folder = Path(settings.MEDIA_ROOT).resolve()
    while not folder.exists():
        folder = folder.parent
    disk = shutil.disk_usage(folder)
    return disk.free < max(MIN_FREE_BYTES, disk.total * MIN_FREE_PART)


def check_room(size):
    """Raise UploadRefused when the visitors cannot add this many bytes."""
    if _is_disk_low():
        text = _("The disk of this demo site is almost full, so it takes no files now.")
        code = "disk_low"
    elif used() + size > settings.DEMO_UPLOAD_TOTAL_MB * MB:
        text = _("The visitors of this demo site can keep %(max)d MB of files in all, and "
                 "there is no more room for this one.")
        code = "no_room"
    else:
        return
    params = {"max": settings.DEMO_UPLOAD_TOTAL_MB}
    raise UploadRefused(f"{text % params} {_when()}", code=code)


@contextmanager
def one_at_a_time():
    """Two files that arrive together cannot both take the last free place."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", [LOCK])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCK])


@contextmanager
def room_for(name, content):
    """
    Around the storage that writes a file. Gives the content to write.

    A picture that no form made smaller, such as the photo of an account in the admin,
    becomes smaller here.
    """
    from apps.core.demo import wipe
    from apps.core.images import make_smaller

    if name.startswith(RENDITIONS):
        with one_at_a_time():
            if not wipe.is_copy_of_demo_photo(name):
                _check_room_for_copy(content.size)
            yield content
        return
    content = make_smaller(content)
    if content.size > _max_bytes():
        raise too_large(Path(name).name)
    with one_at_a_time():
        check_room(content.size)
        yield content


def _check_room_for_copy(size):
    """The tags of Wagtail know this error, and show the page without the picture."""
    from wagtail.images.models import SourceImageIOError

    try:
        check_room(size)
    except UploadRefused as refused:
        raise SourceImageIOError("No room for a smaller copy") from refused


# ── Receiving ──────────────────────────────────────────────────────────────


class RefusedFile(UploadedFile):
    """Stands for a file over a limit: the field that reads it shows the reason."""

    def __init__(self, name, refusal):
        self.name, self.refusal = name, refusal

    def _refuse(self):
        raise self.refusal

    file = size = property(_refuse)

    def close(self):
        pass


class DemoUploadHandler(FileUploadHandler):
    """
    The only handler of a demo site.

    It keeps the files in memory: on the disk, a request that breaks could leave there a
    piece of what a visitor sent. The limits are low enough for that.
    """

    def __init__(self, request=None):
        super().__init__(request)
        self.files = self.needed = 0

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.files += 1
        self.content, self.refusal = BytesIO(), None
        if self.files > settings.DEMO_UPLOAD_MAX_FILES:
            self.refusal = UploadRefused(
                ngettext(
                    "On this demo site you can send %(max)d file at a time.",
                    "On this demo site you can send %(max)d files at a time.",
                    settings.DEMO_UPLOAD_MAX_FILES,
                ),
                code="too_many",
                params={"max": settings.DEMO_UPLOAD_MAX_FILES},
            )

    def receive_data_chunk(self, raw_data, start):
        if self.refusal:
            return
        self.content.write(raw_data)
        size = self.content.tell()
        if size <= _max_bytes():
            return
        is_photo = filetype.is_image(self.content.getbuffer()[:4096].tobytes())
        if not is_photo or size > settings.DEMO_PHOTO_MAX_MB * MB:
            self.refusal, self.content = too_large(self.file_name, is_photo), None

    def file_complete(self, file_size):
        if not self.refusal:
            # What the site keeps of a large photo is not larger than any other file.
            self.needed += min(file_size, _max_bytes()) + SMALLER_COPIES
            try:
                check_room(self.needed)
            except UploadRefused as refusal:
                self.refusal = refusal
        if self.refusal:
            return RefusedFile(self.file_name, self.refusal)
        self.content.seek(0)
        return InMemoryUploadedFile(
            self.content,
            self.field_name,
            self.file_name,
            self.content_type,
            file_size,
            self.charset,
            self.content_type_extra,
        )
