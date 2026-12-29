"""Uploaded photos are re-encoded without metadata; private files have no URL."""

import io
import stat
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.core.images import clean_photo, has_gps, photo_preview
from apps.core.storage import PrivateMediaStorage
from apps.factories import tagged_photo


def _upload(content, name="IMG_Rossi_home.jpg"):
    return SimpleUploadedFile(name, content)


def _bytes(img, fmt, **options):
    buf = io.BytesIO()
    img.save(buf, format=fmt, **options)
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_the_test_photo_is_tagged(fmt):
    content = tagged_photo(fmt)

    assert b"Tagged Camera" in content
    assert b"GPSLatitude" in content
    assert has_gps(io.BytesIO(content))
    if fmt != "WEBP":  # WebP has no comments
        assert b"tagged comment" in content


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_clean_photo_keeps_pixels_and_colour_profile_only(fmt):
    content = clean_photo(_upload(tagged_photo(fmt))).read()

    assert b"Tagged Camera" not in content
    assert b"GPSLatitude" not in content
    assert b"tagged comment" not in content
    assert not has_gps(io.BytesIO(content))
    with Image.open(io.BytesIO(content)) as img:
        assert img.format == fmt
        assert not img.getexif()
        assert not {"exif", "xmp", "comment", "Comment"} & set(img.info)
        assert img.info["icc_profile"]


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_clean_photo_applies_the_orientation(fmt):
    with Image.open(clean_photo(_upload(tagged_photo(fmt)))) as img:
        assert img.size == (20, 40)
        top, bottom = (img.convert("RGB").getpixel((10, y)) for y in (5, 35))

    assert top[0] > 200 and top[2] < 60
    assert bottom[2] > 200 and bottom[0] < 60


@pytest.mark.parametrize(
    "fmt,extension", [("JPEG", ".jpg"), ("PNG", ".png"), ("WEBP", ".webp")]
)
def test_clean_photo_has_a_random_name_and_the_real_extension(fmt, extension):
    names = {clean_photo(_upload(tagged_photo(fmt))).name for _ in range(2)}

    assert len(names) == 2
    assert all(name.endswith(extension) and "Rossi" not in name for name in names)


def test_clean_photo_keeps_png_transparency():
    palette = Image.new("P", (8, 8), 0)
    palette.putpalette([255, 0, 0, 0, 255, 0])
    content = _bytes(palette, "PNG", transparency=0)

    with Image.open(clean_photo(_upload(content, "logo.png"))) as img:
        assert img.convert("RGBA").getpixel((0, 0))[3] == 0


@pytest.mark.parametrize(
    "content",
    [
        b"<script>alert(1)</script>",
        _bytes(Image.new("RGB", (4, 4)), "GIF"),
        # The header is fine, the pixels are not all there.
        _bytes(Image.effect_noise((200, 200), 90), "JPEG")[:3000],
    ],
    ids=["not an image", "gif", "truncated"],
)
def test_clean_photo_refuses_what_it_cannot_read(content):
    with pytest.raises(ValidationError):
        clean_photo(_upload(content))


def test_clean_photo_refuses_huge_images(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 700)
    with pytest.raises(ValidationError):
        clean_photo(_upload(tagged_photo()))


@pytest.mark.parametrize("mode,fmt", [
    ("RGB", "JPEG"), ("L", "JPEG"), ("CMYK", "JPEG"), ("RGBA", "PNG"), ("P", "PNG"),
    ("I;16", "PNG"), ("1", "PNG"), ("LA", "PNG"), ("RGBA", "WEBP"),
])
def test_photo_preview_is_small_in_every_mode(mode, fmt):
    photo = clean_photo(_upload(_bytes(Image.new(mode, (1200, 900)), fmt)))

    content, mime_type = photo_preview(photo)

    assert mime_type == "image/webp"
    with Image.open(io.BytesIO(content)) as img:
        assert img.format == "WEBP"
        assert img.size == (600, 450)


def test_private_storage_has_no_url_and_closed_permissions(settings, tmp_path):
    storage = PrivateMediaStorage()
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"  # changed after creation

    name = storage.save("photos/a.jpg", ContentFile(b"x"))

    path = Path(storage.path(name))
    assert path == tmp_path / "private" / "photos" / "a.jpg"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for folder in (path.parent, path.parent.parent):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    with pytest.raises(ValueError):
        storage.url(name)


def test_private_folder_is_not_served_or_shipped():
    root = Path(settings.BASE_DIR)
    for ignore in (".gitignore", ".dockerignore"):
        assert "private_media/" in (root / ignore).read_text().splitlines()
