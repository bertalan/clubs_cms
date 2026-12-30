"""Uploaded photos are re-encoded without metadata; private files have no URL."""

import io
import stat
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import ExifTags, Image, ImageFile, TiffImagePlugin

from apps.core.images import (
    clean_photo,
    has_gps,
    photo_preview,
    read_position,
    validate_photo,
)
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
        _bytes(Image.new("RGB", (4, 4)), "BMP"),
        # The header is fine, the pixels are not all there.
        _bytes(Image.effect_noise((200, 200), 90), "JPEG")[:3000],
    ],
    ids=["not an image", "another format", "truncated"],
)
def test_clean_photo_refuses_what_it_cannot_read(content):
    with pytest.raises(ValidationError):
        clean_photo(_upload(content))


def _mpo(first, second):
    """A JPEG file with two pictures, as some phones make."""
    exif = first.info.get("exif", b"")
    return _bytes(first, "MPO", save_all=True, append_images=[second], exif=exif)


def test_jpeg_with_several_pictures_keeps_only_the_first():
    with Image.open(io.BytesIO(tagged_photo())) as img:
        content = _mpo(img, Image.new("RGB", (40, 20), "lime"))
    with Image.open(io.BytesIO(content)) as img:
        assert (img.format, img.n_frames) == ("MPO", 2)
    assert has_gps(io.BytesIO(content))

    validate_photo(_upload(content))
    photo = clean_photo(_upload(content))

    assert photo.name.endswith(".jpg")
    cleaned = photo.read()
    assert not has_gps(io.BytesIO(cleaned)) and b"Tagged Camera" not in cleaned
    assert cleaned.count(b"\xff\xd8\xff") == 1  # one picture
    with Image.open(io.BytesIO(cleaned)) as img:
        assert img.format == "JPEG" and not img.info.get("mp")
        assert img.size == (20, 40)
        assert img.getpixel((10, 5))[0] > 200


def test_large_jpeg_with_several_pictures_is_decoded_at_a_smaller_size():
    content = _mpo(Image.new("RGB", (8160, 600)), Image.new("RGB", (40, 20)))

    with Image.open(clean_photo(_upload(content))) as img:
        assert img.size == (4080, 300)


# The test photo has 40 x 20 pixels. Only a JPEG can be decoded at a smaller size,
# and only if it is not progressive: the other files have a lower limit.
@pytest.mark.parametrize(
    "content,limit",
    [
        (tagged_photo("JPEG"), 800),
        (tagged_photo("PNG"), 2400),
        (_bytes(Image.new("RGB", (40, 20)), "JPEG", progressive=True), 1600),
        (tagged_photo("WEBP"), 3200),
    ],
    ids=["jpeg", "png", "progressive jpeg", "webp"],
)
@pytest.mark.parametrize("check", [validate_photo, clean_photo])
def test_photos_over_the_pixel_limit_are_refused(settings, content, limit, check):
    settings.PHOTO_MAX_PIXELS = limit
    check(_upload(content))

    settings.PHOTO_MAX_PIXELS = limit - 1
    with pytest.raises(ValidationError, match="too many pixels"):
        check(_upload(content))


def test_the_pixel_limit_is_checked_before_decoding(monkeypatch):
    def load(self):
        raise AssertionError("decoded")

    content = _bytes(Image.new("L", (15000, 15000)), "PNG")  # Pillow refuses it too
    monkeypatch.setattr(ImageFile.ImageFile, "load", load)

    for check in (validate_photo, clean_photo):
        with pytest.raises(ValidationError, match="too many pixels"):
            check(_upload(content))


def test_the_default_limit_accepts_the_cameras_of_today(settings):
    assert 8192 * 6144 < settings.PHOTO_MAX_PIXELS < 60_000_000  # "50 megapixels"
    assert 4080 * 3060 < settings.PHOTO_MAX_PIXELS // 4  # "12 megapixels", as WebP
    assert settings.WAGTAILIMAGES_MAX_IMAGE_PIXELS == settings.PHOTO_MAX_PIXELS


@pytest.mark.parametrize(
    "mode,fmt", [("RGB", "JPEG"), ("RGBA", "PNG"), ("I;16", "PNG"), ("RGB", "WEBP")]
)
def test_clean_photo_scales_large_photos_down(mode, fmt):
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    content = _bytes(Image.new(mode, (8160, 600)), fmt, exif=exif)

    with Image.open(clean_photo(_upload(content))) as img:
        assert img.size == ((300, 4080) if fmt == "JPEG" else (301, 4096))
        img.load()


def test_a_large_jpeg_is_decoded_at_a_smaller_size(monkeypatch):
    decoded = []
    load = ImageFile.ImageFile.load

    def spy(self):
        decoded.append(self.size)
        return load(self)

    content = _bytes(Image.new("L", (8160, 6120)), "JPEG")
    monkeypatch.setattr(ImageFile.ImageFile, "load", spy)

    clean_photo(_upload(content))

    assert decoded[0] == (4080, 3060)


@pytest.mark.parametrize("mode,fmt", [
    ("RGB", "JPEG"), ("L", "JPEG"), ("CMYK", "JPEG"), ("RGBA", "PNG"), ("P", "PNG"),
    ("I;16", "PNG"), ("1", "PNG"), ("LA", "PNG"), ("RGBA", "WEBP"),
])
def test_photo_preview_is_small_in_every_mode(mode, fmt):
    photo = clean_photo(_upload(_bytes(Image.new(mode, (1200, 900)), fmt)))

    content = photo_preview(photo)

    with Image.open(io.BytesIO(content)) as img:
        assert img.format == "WEBP"
        assert img.size == (600, 450)


# ---------------------------------------------------------------------------
# Where a photo was taken
# ---------------------------------------------------------------------------


def _photo_at(latitude, north, longitude, east):
    exif = Image.Exif()
    exif.get_ifd(ExifTags.IFD.GPSInfo).update(
        {
            ExifTags.GPS.GPSLatitudeRef: north,
            ExifTags.GPS.GPSLatitude: latitude,
            ExifTags.GPS.GPSLongitudeRef: east,
            ExifTags.GPS.GPSLongitude: longitude,
        }
    )
    return io.BytesIO(_bytes(Image.new("RGB", (4, 4)), "JPEG", exif=exif))


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_read_position(fmt):
    photo = io.BytesIO(tagged_photo(fmt))
    photo.seek(100)

    assert read_position(photo) == (Decimal("45.5"), Decimal("9.25"))
    assert photo.tell() == 0


def test_read_position_south_and_west():
    photo = _photo_at((33.0, 51.0, 24.84), "S", (70.0, 30.0, 0.0), "W")

    assert read_position(photo) == (Decimal("-33.8569"), Decimal("-70.5"))


@pytest.mark.parametrize(
    "xmp",
    [
        'exif:GPSLatitude="45,30.0N" exif:GPSLongitude="9,15,0E"',
        "><exif:GPSLatitude>45,30.0N</exif:GPSLatitude>"
        "<exif:GPSLongitude>9,15.0E</exif:GPSLongitude",
    ],
    ids=["attributes", "elements"],
)
def test_read_position_from_xmp(xmp):
    content = _bytes(Image.new("RGB", (4, 4)), "JPEG", xmp=f"<x {xmp}/>".encode())

    assert read_position(io.BytesIO(content)) == (Decimal("45.5"), Decimal("9.25"))


ZERO, NINE = (0.0, 0.0, 0.0), (9.0, 0.0, 0.0)


@pytest.mark.parametrize(
    "photo",
    [
        _photo_at(ZERO, "N", ZERO, "E"),
        _photo_at((91.0, 0.0, 0.0), "N", NINE, "E"),
        _photo_at(NINE, "N", (180.0, 0.0, 1.0), "E"),
        _photo_at((9.0, 75.0, 0.0), "N", NINE, "E"),
        _photo_at(NINE, "", NINE, "E"),
        _photo_at(NINE, "N", NINE, "N"),
        _photo_at((TiffImagePlugin.IFDRational(0, 0),) * 3, "N", NINE, "E"),
        _photo_at((9.0,), "N", NINE, "E"),
        io.BytesIO(_bytes(Image.new("RGB", (4, 4)), "JPEG")),
        io.BytesIO(b"not a photo"),
    ],
    ids=[
        "0/0", "latitude", "longitude", "minutes", "no hemisphere",
        "wrong hemisphere", "not a number", "one value", "no position", "no photo",
    ],
)
def test_read_position_ignores_what_makes_no_sense(photo):
    assert read_position(photo) is None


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
