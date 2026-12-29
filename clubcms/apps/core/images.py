"""
Photos uploaded by members: checks, removal of the metadata, small previews.
"""

import io
import secrets
from functools import partial
from tempfile import NamedTemporaryFile

from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction
from django.utils.translation import gettext_lazy as _
from PIL import ExifTags, Image, ImageOps

# 10 MB limit
MAX_UPLOAD_SIZE = 10 * 1024 * 1024

# Accepted Pillow formats: MIME type and file extension.
_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}
PHOTO_MIME_TYPES = [mime_type for mime_type, _ext in _FORMATS.values()]


def _detect_image_mime(uploaded_file):
    """Return the MIME type detected by Pillow, or None if not accepted."""
    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            img.verify()
            return _FORMATS[img.format][0]
    except Exception:  # not an image, truncated, decompression bomb, ...
        return None
    finally:
        uploaded_file.seek(0)


def _format_error(uploaded_file):
    return ValidationError(
        _(
            "File '%(name)s' is not an allowed format. "
            "Only JPG, PNG, and WebP are accepted."
        ),
        params={"name": uploaded_file.name},
    )


def validate_photo(uploaded_file):
    """Raise ValidationError unless the file is a JPEG, PNG or WebP up to 10 MB."""
    if uploaded_file.size > MAX_UPLOAD_SIZE:
        raise ValidationError(
            _("File '%(name)s' exceeds the maximum size of 10 MB."),
            params={"name": uploaded_file.name},
        )
    # Format from the file content only: never trust the declared
    # content type or the extension.
    if _detect_image_mime(uploaded_file) is None:
        raise _format_error(uploaded_file)


def clean_photo(uploaded_file):
    """
    Return a copy of the photo with a random name and without metadata.

    Only the pixels, turned the right way up, and the ICC profile are written
    again: EXIF, GPS position, XMP, comments and any other data stay behind.
    Raises ValidationError if the file is not a readable JPEG, PNG or WebP.
    """
    if _detect_image_mime(uploaded_file) is None:
        raise _format_error(uploaded_file)
    try:
        with Image.open(uploaded_file) as img:
            # Pillow itself refuses only images twice as large.
            if img.width * img.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("Too many pixels")
            img_format = img.format
            extension = _FORMATS[img_format][1]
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
    """Return the content and the MIME type of a small copy of a clean photo."""
    with Image.open(photo) as img:
        # The profile of a grey or CMYK image is wrong after the conversion.
        icc_profile = (
            img.info.get("icc_profile") if img.mode in ("RGB", "RGBA") else None
        )
        img.thumbnail((600, 600))
        preview = img.convert("RGBA" if img.has_transparency_data else "RGB")
    buf = io.BytesIO()
    preview.save(buf, format="WEBP", icc_profile=icc_profile)
    return buf.getvalue(), "image/webp"


def has_gps(photo):
    """Tell whether the photo carries a position, in its EXIF data or in XMP."""
    with Image.open(photo) as img:
        gps = img.getexif().get_ifd(ExifTags.IFD.GPSInfo)
        xmp = img.info.get("xmp") or img.info.get("XML:com.adobe.xmp")
    return ExifTags.GPS.GPSLatitude in gps or "GPSLatitude" in str(xmp)
