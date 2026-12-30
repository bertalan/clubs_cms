"""
Photos uploaded by members: checks, removal of the metadata, small previews.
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
from PIL import ExifTags, Image, ImageOps

# 10 MB limit
MAX_UPLOAD_SIZE = 10 * 1024 * 1024

# Larger photos are scaled down to fit in a square of this side.
MAX_SIDE = 4096

# Accepted Pillow formats: MIME type, file extension, and what part of
# PHOTO_MAX_PIXELS is allowed. A JPEG is decoded directly at a smaller size. The
# other formats need memory for all the pixels, and WebP for several copies.
_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg", 1),
    "PNG": ("image/png", ".png", 3),
    "WEBP": ("image/webp", ".webp", 4),
}
_PROGRESSIVE_JPEG_PART = 2  # keeps the data of the whole image in memory
PHOTO_MIME_TYPES = [mime_type for mime_type, _ext, _part in _FORMATS.values()]
# A JPEG file with several pictures, made by some phones: only the first is kept.
_FORMATS["MPO"] = _FORMATS["JPEG"]


def _check_header(uploaded_file):
    """
    Raise ValidationError for another format, or for too many pixels.

    Reads the header only: a small file can hold an image that needs gigabytes.
    """
    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            part = _FORMATS[img.format][2]
            if img.info.get("progressive"):
                part = _PROGRESSIVE_JPEG_PART
            max_pixels = settings.PHOTO_MAX_PIXELS // part
            too_large = img.width * img.height > max_pixels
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


def _format_error(uploaded_file):
    return ValidationError(
        _(
            "File '%(name)s' is not an allowed format. "
            "Only JPG, PNG, and WebP are accepted."
        ),
        params={"name": uploaded_file.name},
    )


def validate_photo(uploaded_file):
    """
    Raise ValidationError unless the file is a JPEG, PNG or WebP within the limits.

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


def clean_photo(uploaded_file):
    """
    Return a copy of the photo with a random name and without metadata.

    Only the pixels, turned the right way up and within MAX_SIDE, and the ICC
    profile are written again: EXIF, GPS position, XMP, comments and any other
    data stay behind. Raises ValidationError if the file is not a readable JPEG,
    PNG or WebP, or has too many pixels.
    """
    _check_header(uploaded_file)
    try:
        with Image.open(uploaded_file) as img:
            img_format = "JPEG" if img.format == "MPO" else img.format
            extension = _FORMATS[img_format][1]
            # First of all, because every other step needs memory for the pixels.
            _shrink(img)
            ImageOps.exif_transpose(img, in_place=True)
            icc_profile = img.info.get("icc_profile")
            # Pillow writes some of these values again, such as the JPEG comment.
            img.info = {k: v for k, v in img.info.items() if k == "transparency"}
            # On disk, because a member can send 20 photos at a time.
            photo = NamedTemporaryFile(suffix=extension)
            img.save(photo, format=img_format, quality=90, icc_profile=icc_profile)
    except Exception as exc:  # damaged files raise many different errors
        raise _format_error(uploaded_file) from exc
    photo.seek(0)
    return File(photo, name=f"{secrets.token_hex(16)}{extension}")


def _shrink(img):
    scale = max(img.size) / MAX_SIDE
    if scale > 1:
        # For a JPEG: decode it at 1/2, 1/4 or 1/8, if that leaves at least 90% of
        # the wanted size. A photo 8160 pixels wide becomes 4080.
        img.draft(None, tuple(max(1, int(side / scale * 0.9)) for side in img.size))
        img.thumbnail((MAX_SIDE, MAX_SIDE))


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
