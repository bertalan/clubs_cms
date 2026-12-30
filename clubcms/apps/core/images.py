"""
Uploaded photos: checks, removal of the metadata, small previews.
"""

import io
import re
import secrets
from decimal import Decimal
from functools import partial
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction
from django.utils.translation import gettext_lazy as _
from filetype.types import Type
from filetype.types.image import Apng
from PIL import ExifTags, Image, ImageOps

from apps.core import image_metadata
from apps.core.demo import uploads

# 10 MB limit
MAX_UPLOAD_SIZE = 10 * 1024 * 1024

# Larger photos are scaled down to fit in a square of this side. The second one is
# for AVIF, which needs twice the memory of the others to be written.
MAX_SIDE = 4096
MAX_SIDE_AVIF = 2048

# Accepted Pillow formats: MIME type, file extension, and what part of
# PHOTO_MAX_PIXELS is allowed. A JPEG is decoded directly at a smaller size. The
# other formats need memory for all the pixels, and WebP for several copies.
_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg", 1),
    "PNG": ("image/png", ".png", 3),
    "WEBP": ("image/webp", ".webp", 4),
    "AVIF": ("image/avif", ".avif", 2),
    "GIF": ("image/gif", ".gif", 3),
}
# Never written again by Pillow, not even with one picture: it lowers the quality of
# an AVIF, and may change the colours of a GIF.
_COPIED_FORMATS = {"AVIF", "GIF"}
_PROGRESSIVE_JPEG_PART = 2  # keeps the data of the whole image in memory
PHOTO_MIME_TYPES = [mime_type for mime_type, _ext, _part in _FORMATS.values()]
# A JPEG file with several pictures, made by some phones: only the first is kept.
_FORMATS["MPO"] = _FORMATS["JPEG"]


# Two kinds of files that Willow, the image library of Wagtail, does not recognise
# by itself, although Pillow reads them. Registered in ``CoreConfig``.
class AnimatedPng(Type):
    def __init__(self):
        super().__init__(mime="image/png", extension="png")

    def match(self, buf):
        return Apng().match(buf)


class AnimatedAvif(Type):
    def __init__(self):
        super().__init__(mime="image/avif", extension="avif")

    def match(self, buf):
        return buf[4:8] == b"ftyp" and b"avis" in buf[8:64]


# What the site would lose, or change, to publish a file without its metadata.
LOSSES = {
    "animation_too_large": _(
        "The animation '%(name)s' is too large for the site: it has too many "
        "pictures, or they are too big. If you go on, only its first picture is "
        "used, without movement."
    ),
    "animation_damaged": _(
        "The hidden data of the animation '%(name)s', such as the place where it was "
        "made, cannot be removed without breaking it. If you go on, only its first "
        "picture is used, without movement."
    ),
    "saved_again": _(
        "The hidden data of '%(name)s', such as the place where it was made, cannot "
        "be removed without saving the picture again. If you go on, the picture "
        "loses a little quality, and it may become smaller."
    ),
}


class PictureLoss(ValidationError):
    """
    The photo can be used, but not whole: the person who sends it decides.

    ``code`` is a key of LOSSES. ``clean_photo`` with ``first_picture_only`` makes
    what is left.
    """

    def __init__(self, code, name):
        super().__init__(LOSSES[code], code=code, params={"name": name})


def _check_header(uploaded_file):
    """
    Raise ValidationError for another format, or for too many pixels.

    Reads the header only: a small file can hold an image that needs gigabytes.
    Return the Pillow format, and whether the file is an animation.
    """
    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            part = _FORMATS[img.format][2]
            if img.info.get("progressive"):
                part = _PROGRESSIVE_JPEG_PART
            max_pixels = settings.PHOTO_MAX_PIXELS // part
            too_large = img.width * img.height > max_pixels
            fmt = "JPEG" if img.format == "MPO" else img.format
            animated = fmt != "JPEG" and getattr(img, "is_animated", False)
            img.verify()
    except Image.DecompressionBombError:  # Pillow has its own, higher limit
        max_pixels, too_large = settings.PHOTO_MAX_PIXELS, True
    except Exception as exc:  # not an image, truncated, ...
        raise _format_error(uploaded_file) from exc
    finally:
        uploaded_file.seek(0)
    if too_large:
        raise ValidationError(
            _(
                "File '%(name)s' has too many pixels. "
                "The maximum for this format is %(max)d megapixels."
            ),
            code="too_many_pixels",
            params={"name": uploaded_file.name, "max": max_pixels // 1_000_000},
        )
    return fmt, animated


def _format_error(uploaded_file):
    return ValidationError(
        _(
            "File '%(name)s' is not an allowed format. "
            "Only JPG, PNG, WebP, AVIF and GIF are accepted."
        ),
        params={"name": uploaded_file.name},
    )


def validate_photo(uploaded_file):
    """
    Raise ValidationError for a format that is not accepted, or outside the limits.

    The limits are 10 MB and PHOTO_MAX_PIXELS.
    """
    if uploaded_file.size > MAX_UPLOAD_SIZE:
        raise ValidationError(
            _("File '%(name)s' exceeds the maximum size of 10 MB."),
            params={"name": uploaded_file.name},
        )
    # Format from the file content only: never trust the declared
    # content type or the extension.
    _check_header(uploaded_file)


def clean_photo(uploaded_file, first_picture_only=False):
    """
    Return a copy of the photo with a random name and without metadata.

    EXIF, GPS position, XMP, comments and any other data stay behind. An animation,
    an AVIF and a GIF keep the rest of the file as it is. Of the other photos only
    the pixels, turned the right way up and within MAX_SIDE, and the ICC profile
    are written again.

    On a demo site a visitor can only leave a small photo: see ``uploads``. Then an
    AVIF or a GIF without movement is written again too, if it is large.

    Raises ValidationError if the file cannot be read or has too many pixels, and
    PictureLoss if it cannot be kept whole. In that case ``first_picture_only``
    returns its first picture, written again: only with the consent of the person
    who sent the file.
    """
    img_format, animated = _check_header(uploaded_file)
    extension = _FORMATS[img_format][1]
    visit = uploads.current_visit()
    copied = animated or img_format in _COPIED_FORMATS
    if copied and not first_picture_only:
        photo = _copy_without_metadata(uploaded_file, img_format, animated)
        if not visit or _is_small_enough(photo):
            return photo
        if animated:
            raise uploads.animation_too_large(uploaded_file.name)
    try:
        with Image.open(uploaded_file) as img:
            size = img.size
            max_side = MAX_SIDE_AVIF if img_format == "AVIF" else MAX_SIDE
            # First of all, because every other step needs memory for the pixels.
            _shrink(img, uploads.photo_box(*size) if visit else (max_side, max_side))
            is_smaller = img.size != size
            if copied:
                img = img.copy()  # Pillow would write an animation again
            ImageOps.exif_transpose(img, in_place=True)
            icc_profile = img.info.get("icc_profile")
            # Pillow writes some of these values again, such as the JPEG comment.
            img.info = {k: v for k, v in img.info.items() if k == "transparency"}
            for number, (picture, quality) in enumerate(_attempts(img, img_format)):
                photo = _new_file(extension)
                picture.save(
                    photo.file, format=img_format, quality=quality, icc_profile=icc_profile
                )
                if not visit or _is_small_enough(photo):
                    break
            else:
                raise uploads.photo_still_too_large(uploaded_file.name)
    except uploads.UploadRefused:
        raise
    except Exception as exc:  # damaged files raise many different errors
        raise _format_error(uploaded_file) from exc
    if visit and (is_smaller or number):
        visit.has_smaller_photo = True
    photo.seek(0)
    return photo


def _new_file(extension):
    """
    On disk, because a member can send 20 photos at a time. Not on a demo site, where
    nothing of a visitor may stay on the disk when the process is killed.
    """
    file = io.BytesIO() if uploads.current_visit() else NamedTemporaryFile(suffix=extension)
    return File(file, name=f"{secrets.token_hex(16)}{extension}")


def _attempts(img, img_format):
    """The picture as it is, then lighter and lighter: only a demo site goes on."""
    yield img, 90
    if img_format == "PNG":
        colours = "RGBA" if img.has_transparency_data else "RGB"
        yield img.convert(colours).quantize(), 90
    elif img_format != "GIF":
        yield from ((img, quality) for quality in (75, 55, 35))


def _is_small_enough(photo):
    with Image.open(photo) as img:
        size = img.size
    photo.seek(0)
    return uploads.is_small_enough(photo, size)


def make_smaller(file):
    """For a demo site: return any other file than a large photo as it is."""
    try:
        with Image.open(file) as img:
            if img.format not in _FORMATS or uploads.is_small_enough(file, img.size):
                return file
    except Exception:  # not a picture
        return file
    finally:
        file.seek(0)
    try:
        return clean_photo(file)
    except uploads.UploadRefused:
        raise
    except ValidationError as error:
        raise uploads.photo_still_too_large(file.name) from error


def _copy_without_metadata(uploaded_file, img_format, animated):
    """Return the same pictures, with the same bytes, in a file without the rest."""
    loss = "animation_damaged" if animated else "saved_again"
    try:
        uploaded_file.seek(0)
        content = image_metadata.strip_metadata(uploaded_file.read(), img_format)
        # Read all of it, one picture at a time: a browser must be able to do the same.
        with Image.open(uploaded_file) as old, Image.open(io.BytesIO(content)) as img:
            pictures = getattr(img, "n_frames", 1)
            if pictures > image_metadata.MAX_PICTURES or (
                img.width * img.height * pictures > settings.PHOTO_MAX_PIXELS
            ):
                raise image_metadata.TooManyPictures
            if (img.size, pictures) != (old.size, getattr(old, "n_frames", 1)):
                raise ValueError("The pictures are not the same")
            for number in range(pictures):
                img.seek(number)
                img.load()
    except image_metadata.TooManyPictures as exc:
        raise PictureLoss("animation_too_large", uploaded_file.name) from exc
    except Exception as exc:  # damaged files raise many different errors
        raise PictureLoss(loss, uploaded_file.name) from exc
    finally:
        uploaded_file.seek(0)
    photo = _new_file(_FORMATS[img_format][1])
    photo.write(content)
    photo.seek(0)
    return photo


def _shrink(img, box):
    scale = max(img.width / box[0], img.height / box[1])
    if scale > 1:
        # For a JPEG: decode it at 1/2, 1/4 or 1/8, if that leaves at least 90% of
        # the wanted size. A photo 8160 pixels wide becomes 4080.
        img.draft(None, tuple(max(1, int(side / scale * 0.9)) for side in img.size))
        img.thumbnail(box)


def clean_public_image(image):
    """
    Replace the file of a Wagtail image with a copy without metadata.

    The image keeps its id and its uses. The old file and the renditions are
    deleted. Same errors as ``clean_photo``, before anything changes.
    """
    old_file, old_size = image.file.name, max(image.width, image.height)
    with image.file.open("rb") as original:
        photo = clean_photo(original)
    # The same steps as the Wagtail form when the staff choose a new file.
    image.file = photo
    image._set_image_file_metadata()
    if max(image.width, image.height) != old_size:
        image.set_focal_point(None)
    image.save()
    image.renditions.all().delete()
    transaction.on_commit(partial(image.file.storage.delete, old_file))


def photo_preview(photo):
    """Return a small copy of a photo, as the content of a WebP file."""
    with Image.open(photo) as img:
        ImageOps.exif_transpose(img, in_place=True)  # an AVIF keeps its orientation
        # The profile of a grey or CMYK image is wrong after the conversion.
        icc_profile = (
            img.info.get("icc_profile") if img.mode in ("RGB", "RGBA") else None
        )
        img.thumbnail((600, 600))
        preview = img.convert("RGBA" if img.has_transparency_data else "RGB")
    buf = io.BytesIO()
    preview.save(buf, format="WEBP", icc_profile=icc_profile)
    return buf.getvalue()


def _gps_data(img):
    """Return the GPS part of the EXIF data, and XMP as text."""
    xmp = img.info.get("xmp") or img.info.get("XML:com.adobe.xmp") or ""
    if isinstance(xmp, bytes):
        xmp = xmp.decode("utf-8", "replace")
    return img.getexif().get_ifd(ExifTags.IFD.GPSInfo), xmp


def has_gps(photo):
    """Tell whether the photo carries a position, in its EXIF data or in XMP."""
    with Image.open(photo) as img:
        if img.format == "GIF":  # has no EXIF data, and Pillow does not read its XMP
            photo.seek(0)
            return b"GPSLatitude" in photo.read()
        gps, xmp = _gps_data(img)
    return ExifTags.GPS.GPSLatitude in gps or "GPSLatitude" in xmp


def read_position(photo):
    """
    Return where the photo was taken, as latitude and longitude, or None.

    A missing, damaged or impossible position is None, never an error: 0/0 is
    what cameras write when they do not know. Do not log the result.
    """
    try:
        photo.seek(0)
        with Image.open(photo) as img:
            gps, xmp = _gps_data(img)
    except Exception:  # damaged files raise many different errors
        return None
    finally:
        photo.seek(0)
    tags = ExifTags.GPS
    position = _position(
        _degrees(gps.get(tags.GPSLatitude), gps.get(tags.GPSLatitudeRef), "NS", 90),
        _degrees(gps.get(tags.GPSLongitude), gps.get(tags.GPSLongitudeRef), "EW", 180),
    )
    return position or _position(
        _degrees(*_xmp_position(xmp, "GPSLatitude"), "NS", 90),
        _degrees(*_xmp_position(xmp, "GPSLongitude"), "EW", 180),
    )


def _position(latitude, longitude):
    if latitude is None or longitude is None or not (latitude or longitude):
        return None
    return latitude, longitude


def _xmp_position(xmp, name):
    """Split a value such as ``45,30.5N`` or ``45,30,15N``."""
    match = re.search(rf"\b{name}(?:>|=[\"'])\s*([\d.,]+)([NSEW])", xmp)
    return (match[1].split(","), match[2]) if match else (None, None)


def _degrees(values, hemisphere, hemispheres, limit):
    """Turn degrees, minutes and maybe seconds into a Decimal, or None."""
    try:
        degrees, minutes, seconds = [*(float(value) for value in values), 0.0][:3]
        # Only these comparisons are false for "not a number" too.
        if not (degrees >= 0 and 0 <= minutes <= 60 and 0 <= seconds <= 60):
            return None
        value = round(Decimal(degrees + minutes / 60 + seconds / 3600), 6)
        sign = (1, -1)[hemispheres.index(hemisphere)] if hemisphere else None
    except (TypeError, ValueError, ArithmeticError):
        return None
    return sign * value if sign and value <= limit else None
