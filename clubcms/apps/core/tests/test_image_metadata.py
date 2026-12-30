"""Animations and AVIF files lose their metadata, and nothing else."""

import io
import struct
import zlib

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import ExifTags, Image, ImageOps

from apps.core import image_metadata
from apps.core.images import PictureLoss, clean_photo, has_gps, photo_preview
from apps.factories import ANIMATION_DURATIONS, tagged_animation, tagged_photo

ANIMATED = ["PNG", "WEBP", "GIF", "AVIF"]
# 45 degrees and 30 minutes, as the EXIF data hold them.
RAW_POSITION = struct.pack(">4I", 45, 1, 30, 1)
PERSONAL = (
    b"GPSLatitude",
    b"Tagged Camera",
    b"tagged comment",
    b"adobe:ns:meta",
    b"secret",
    RAW_POSITION,
)


def _upload(content, name="IMG_Rossi_home"):
    return SimpleUploadedFile(name, content)


def _clean(content, **options):
    return clean_photo(_upload(content), **options).read()


def _personal(content):
    return [item for item in PERSONAL if item in content]


def _pictures(content):
    """Return the time and the pixels of every picture, the right way up."""
    pictures = []
    with Image.open(io.BytesIO(content)) as img:
        for number in range(getattr(img, "n_frames", 1)):
            img.seek(number)
            img.load()
            upright = ImageOps.exif_transpose(img).convert("RGBA")
            pictures.append((img.info.get("duration"), upright.size, upright.tobytes()))
    return pictures


def _open_info(content):
    with Image.open(io.BytesIO(content)) as img:
        return img.format, img.info.get("loop"), dict(img.getexif())


@pytest.mark.parametrize("fmt", ANIMATED)
def test_the_test_animation_is_tagged(fmt):
    content = tagged_animation(fmt)

    assert has_gps(io.BytesIO(content))
    assert b"GPSLatitude" in content
    if fmt != "GIF":  # has no EXIF data
        assert RAW_POSITION in content and b"Tagged Camera" in content
    assert [time for time, *_ in _pictures(content)] == ANIMATION_DURATIONS


@pytest.mark.parametrize("fmt", ANIMATED)
def test_animation_keeps_pictures_times_and_loop(fmt):
    content = tagged_animation(fmt)

    cleaned = _clean(content)

    assert _pictures(cleaned) == _pictures(content)
    assert len(_pictures(cleaned)) == 3
    assert _open_info(cleaned) == (fmt, None if fmt == "AVIF" else 3, {})


@pytest.mark.parametrize("fmt", ANIMATED)
def test_animation_has_no_metadata(fmt):
    cleaned = _clean(tagged_animation(fmt))

    assert _personal(cleaned) == []
    assert not has_gps(io.BytesIO(cleaned))
    with Image.open(io.BytesIO(cleaned)) as img:
        img.load()
        assert not {"exif", "xmp", "comment", "Comment", "XML:com.adobe.xmp"} & set(
            img.info
        )


def test_avif_photo_keeps_pixels_orientation_and_colour_profile():
    content = tagged_photo("AVIF")

    cleaned = _clean(content)

    assert _personal(cleaned) == [] and not has_gps(io.BytesIO(cleaned))
    assert _pictures(cleaned) == _pictures(content)
    assert _pictures(cleaned)[0][1] == (20, 40)
    with Image.open(io.BytesIO(cleaned)) as img, Image.open(io.BytesIO(content)) as old:
        assert img.format == "AVIF"
        assert img.info["icc_profile"] == old.info["icc_profile"]
        assert dict(img.getexif()) == {ExifTags.Base.Orientation: 6}


def _png_chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def _with_foreign_data(fmt):
    """An animation with data in places that no reader of images looks at."""
    content = tagged_animation(fmt)
    if fmt == "PNG":
        end = content.index(b"IDAT") - 4
        extra = _png_chunk(b"prVt", b"secret") + _png_chunk(b"tIME", bytes(7))
        return content[:end] + extra + content[end:] + b"secret"
    if fmt == "WEBP":
        chunks = content[12:] + b"PRVT" + struct.pack("<I", 6) + b"secret"
        return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WEBP" + chunks + b"secret"
    if fmt == "GIF":
        text = b"\x21\x01\x0c" + bytes(12) + b"\x06secret\x00"
        application = b"\x21\xff\x0bPRIVATE-1.0\x06secret\x00"
        return content[:-1] + text + application + b";secret"
    box = struct.pack(">I", 30) + b"uuid" + bytes(16) + b"secret"
    return content + box + struct.pack(">I", 14) + b"free" + b"secret"


@pytest.mark.parametrize("fmt", ANIMATED)
def test_unknown_parts_of_the_file_are_removed(fmt):
    content = _with_foreign_data(fmt)
    assert b"secret" in content

    cleaned = _clean(content)

    assert _personal(cleaned) == []
    assert _pictures(cleaned) == _pictures(tagged_animation(fmt))


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_animation_keeps_its_orientation_only(fmt):
    pictures = [Image.new("RGB", (40, 20), colour) for colour in ("red", "blue")]
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make] = "Tagged Camera"
    buf = io.BytesIO()
    pictures[0].save(
        buf, format=fmt, save_all=True, append_images=pictures[1:], exif=exif, duration=100
    )

    cleaned = _clean(buf.getvalue())

    assert _open_info(cleaned)[2] == {ExifTags.Base.Orientation: 6}
    assert b"Tagged Camera" not in cleaned
    assert _pictures(cleaned) == _pictures(buf.getvalue())


def test_the_preview_of_an_avif_photo_is_the_right_way_up():
    preview = photo_preview(io.BytesIO(_clean(tagged_photo("AVIF"))))

    with Image.open(io.BytesIO(preview)) as img:
        assert img.size == (20, 40)
        assert img.convert("RGB").getpixel((10, 5))[0] > 200


# ---------------------------------------------------------------------------
# What cannot be kept whole: only with the consent of the person
# ---------------------------------------------------------------------------


def _loss(content):
    with pytest.raises(PictureLoss) as error:
        clean_photo(_upload(content, "wave"))
    assert "wave" in error.value.messages[0]
    return error.value.code


@pytest.mark.parametrize("fmt", ANIMATED)
def test_the_limit_counts_the_pixels_of_all_the_pictures(fmt, settings):
    colours = ["red", "lime", "blue", "white", "black", "yellow"]
    content = tagged_animation(fmt, colours)  # 6 pictures of 800 pixels
    settings.PHOTO_MAX_PIXELS = 6 * 800
    assert len(_pictures(_clean(content))) == 6

    settings.PHOTO_MAX_PIXELS -= 1

    assert _loss(content) == "animation_too_large"


@pytest.mark.parametrize("fmt", ANIMATED)
def test_first_picture_only_if_the_person_agrees(fmt, settings, monkeypatch):
    monkeypatch.setattr(image_metadata, "MAX_PICTURES", 2)
    content = tagged_animation(fmt)
    assert _loss(content) == "animation_too_large"

    cleaned = _clean(content, first_picture_only=True)

    assert _personal(cleaned) == [] and not has_gps(io.BytesIO(cleaned))
    assert _open_info(cleaned)[0] == fmt
    ((_time, size, pixels),) = _pictures(cleaned)
    assert size == (40, 20) and pixels[0] > 200 and pixels[1] < 60


def test_damaged_animation_is_a_question_and_not_an_error():
    content = tagged_animation("GIF")
    content = content[: content.rindex(b"\x21\xf9\x04") + 30]  # in the last picture

    assert _loss(content) == "animation_damaged"
    assert len(_pictures(_clean(content, first_picture_only=True))) == 1


@pytest.mark.parametrize("fmt", ANIMATED)
def test_animation_that_would_change_is_a_question(fmt, monkeypatch):
    """The cleaned file is read again: it must hold the same pictures."""
    shorter = tagged_animation(fmt, ["red", "lime"])
    monkeypatch.setattr(image_metadata, "strip_metadata", lambda data, fmt: shorter)

    assert _loss(tagged_animation(fmt)) == "animation_damaged"


def test_avif_with_metadata_where_no_box_names_them_is_a_question():
    content = tagged_photo("AVIF")
    size = struct.pack(">I", 8 + len(b"GPSLatitude"))
    content += size + b"mdat" + b"GPSLatitude"

    assert _loss(content) == "saved_again"


def test_avif_photo_saved_again_is_clean_and_the_right_way_up():
    cleaned = _clean(tagged_photo("AVIF"), first_picture_only=True)

    assert _personal(cleaned) == [] and not has_gps(io.BytesIO(cleaned))
    ((_time, size, pixels),) = _pictures(cleaned)
    assert _open_info(cleaned) == ("AVIF", None, {})
    assert size == (20, 40) and pixels[0] > 200


@pytest.mark.parametrize("fmt", ANIMATED)
@pytest.mark.parametrize("first_picture_only", [False, True])
def test_file_that_cannot_be_read_is_an_error(fmt, first_picture_only):
    content = tagged_animation(fmt)[:40]

    with pytest.raises(ValidationError) as error:
        _clean(content, first_picture_only=first_picture_only)

    assert not isinstance(error.value, PictureLoss)


@pytest.mark.parametrize("fmt", ANIMATED)
def test_one_picture_with_too_many_pixels_is_an_error(fmt, settings):
    settings.PHOTO_MAX_PIXELS = 100

    with pytest.raises(ValidationError) as error:
        _clean(tagged_animation(fmt), first_picture_only=True)

    assert error.value.code == "too_many_pixels"
