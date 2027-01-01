"""
Animated pictures in the pages.

The versions that Wagtail makes of an animation have only its first picture. The pages
show that one, and ``static/js/animation.js`` puts the moving version in its place, with a
button to stop it. Covers, cards, portraits and logos stay still: the first picture is
enough there, and a page with many of them would be heavy.
"""

import io
from math import sqrt

from PIL import Image, ImageOps
from django.conf import settings
from django.db import transaction
from wagtail.images.image_operations import FilterOperation
from wagtail.images.models import Filter
from wagtail.images.views.serve import generate_image_url
from willow.image import WebPImageFile

from apps.core.images import AnimatedAvif

# The moving version: its larger side, and the operation registered in ``wagtail_hooks``.
LARGEST = 800
ANIMATION = f"max-{LARGEST}x{LARGEST}|animation"

# The pixels of all the pictures of the moving version: with more, they get smaller. A
# visitor waits while it is made, and the worst files take about a second and a half.
MAX_PIXELS = 12_000_000
# Heavier than this, a page shows only the first picture: 3 MB.
MAX_SIZE = 3 * 1024 * 1024
# The button and its margin: a picture with a shorter side stays still.
SMALLEST = 44
# Browsers do the same with the times that are too short to be true.
_SHORTEST, _USUAL = 11, 100  # milliseconds


def is_animated(file):
    """
    Tell whether the file of a picture has more than one, from its first bytes.

    It runs for every picture of a page that could move, so it reads as little as it can.
    """
    try:
        with file.storage.open(file.name) as content:
            head = content.read(64)
            if head[8:12] == b"WEBP":
                return head[12:16] == b"VP8X" and bool(head[20] & 0x02)
            if head[4:8] == b"ftyp":
                return AnimatedAvif().match(head)
            if not head.startswith((b"GIF8", b"\x89PNG")):
                return False
            content.seek(0)
            with Image.open(content) as img:
                return img.is_animated
    except Exception:  # missing, or damaged, which raises many different errors
        return False


def animation_url(image):
    """
    The address of the moving version of a picture, or "" if it does not move.

    It is made when a browser asks for it: see ``photo_urls`` in ``photo_tags``.
    A draft can have a block whose picture nobody has chosen yet.
    """
    if image is None:
        return ""
    shorter, longer = sorted((image.width, image.height))
    if shorter * min(1, LARGEST / longer) < SMALLEST or not is_animated(image.file):
        return ""
    version = Filter(ANIMATION)
    ready = image.find_existing_renditions(version).get(version)
    if ready is None:
        return generate_image_url(image, ANIMATION, "photo_version")
    # It was too heavy, and has only the first picture.
    return ready.url if is_animated(ready.file) else ""


def moving_version(image):
    """Make the moving version, or find it: two visitors together do the work once."""
    with transaction.atomic():
        # The second waits here. The other versions of the picture do not wait.
        type(image).objects.select_for_update(no_key=True).get(pk=image.pk)
        return image.get_rendition(ANIMATION)


class AnimationOperation(FilterOperation):
    """
    ``animation``: all the pictures, in the size that the other operations ask for.

    Always WebP, lighter than a GIF. If it is still too heavy, or cannot be read, the
    version has the first picture only: with no version the site would try at every visit.
    It does not know how to crop.
    """

    def construct(self):
        pass

    def run(self, willow, image, env):
        env["output-format"] = "webp"
        try:
            with image.file.storage.open(image.file.name) as file:
                content = _write(file, willow.get_size())
        except Exception:  # damaged files raise many different errors
            content = None
        return _Written(content) if content else willow


class _Written:
    """What ``Filter.run`` needs of an image that is already written."""

    def __init__(self, content):
        self.content = content

    def has_animation(self):
        return True

    def save_as_webp(self, output, **options):
        output.write(self.content)
        return WebPImageFile(output)


def _write(file, size):
    """Return the animation as WebP in ``size``, or None if there is no light one."""
    with Image.open(file) as img:
        number = getattr(img, "n_frames", 1)
        if number == 1 or img.width * img.height * number > settings.PHOTO_MAX_PIXELS:
            return None  # the second is for the files from before this limit
        part = min(1, sqrt(MAX_PIXELS / (size[0] * size[1] * number)))
        size = tuple(round(side * part) for side in size)
        if min(size) < SMALLEST:
            return None
        loop = _loop(img)
        # The profile of a grey or CMYK image is wrong after the conversion.
        icc_profile = img.info.get("icc_profile") if img.mode in ("RGB", "RGBA") else None
        pictures, times = [], []
        for position in range(number):
            img.seek(position)
            picture = ImageOps.exif_transpose(img)
            mode = "RGBA" if picture.has_transparency_data else "RGB"
            pictures.append(picture.convert(mode).resize(size, Image.Resampling.LANCZOS))
            # Read after the picture: some formats do not know it before.
            time = img.info.get("duration") or 0
            times.append(round(time) if time >= _SHORTEST else _USUAL)
    buf = io.BytesIO()
    pictures[0].save(
        buf,
        format="WEBP",
        save_all=True,
        append_images=pictures[1:],
        duration=times,
        loop=loop,
        quality=70,
        method=2,  # almost as light as the usual 4, in half the time
        icc_profile=icc_profile,
    )
    return buf.getvalue() if buf.tell() <= MAX_SIZE else None


def _loop(img):
    """How many times WebP shows the animation: 0 is for ever."""
    if img.format == "AVIF":  # Pillow does not read it, and browsers start again
        return 0
    loop = img.info.get("loop")
    if img.format != "GIF":
        return loop or 0
    # A GIF says how many times to start again, and nothing if it must not.
    return 1 if loop is None else loop and loop + 1
