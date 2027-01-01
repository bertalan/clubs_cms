"""An animated picture moves in the pages, and can be stopped. The others do not change."""

import io
from pathlib import Path
from threading import Barrier
from time import sleep

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client
from django.test.utils import CaptureQueriesContext
from PIL import Image as Pillow
from wagtail.images import get_image_model
from wagtail.images.formats import get_image_format
from wagtail.models import Collection, Page
from wagtail.rich_text import RichText

from apps.core import animations
from apps.core.animations import ANIMATION, animation_url, is_animated
from apps.core.images import has_gps
from apps.factories import ANIMATION_DURATIONS, ImageFactory, tagged_animation, tagged_photo
from apps.website.blocks.media import GalleryBlock, ImageBlock
from apps.website.models import GalleryPage

pytestmark = pytest.mark.django_db

Rendition = get_image_model().get_rendition_model()
FORMATS = ["PNG", "WEBP", "GIF", "AVIF"]


def picture(content, fmt="GIF", **fields):
    return ImageFactory(file=ContentFile(content, f"wheel.{fmt.lower()}"), **fields)


def moving(fmt="GIF", **fields):
    return picture(tagged_animation(fmt, size=(120, 60)), fmt, **fields)


def image_block(image, **value):
    block = ImageBlock()
    value = {"image": image, "caption": "A wheel", "alignment": "center", **value}
    return block.render(block.to_python({**value, "image": image.pk}))


def gallery_block(image, lightbox):
    block = GalleryBlock()
    images = [{"image": image, "caption": "A wheel"}]
    return block.render(block.normalize({"title": "", "images": images, "lightbox": lightbox}))


def text(image):
    embed = f'<embed embedtype="image" id="{image.pk}" alt="A wheel" format="left"/>'
    return str(RichText(embed))


@pytest.fixture()
def committed(in_threads):
    """An animation that other connections can see."""
    [image] = in_threads(moving)
    yield image
    in_threads(image.delete)


PLACES = {
    "image block": image_block,
    "gallery that opens": lambda image: gallery_block(image, True),
    "gallery that does not open": lambda image: gallery_block(image, False),
    "text": text,
}


def soup_of(html):
    return BeautifulSoup(html, "html.parser")


def read(rendition):
    """The times and the colours of the pictures of a file, and how often it goes round."""
    with rendition.file.open("rb") as file, Pillow.open(file) as img:
        pictures = []
        for number in range(getattr(img, "n_frames", 1)):
            img.seek(number)
            red, green, blue = img.convert("RGB").getpixel((img.width // 2, img.height // 2))
            time = img.info.get("duration")
            pictures.append((time, max(zip((red, green, blue), "RGB"))[1]))
        return pictures, img.info.get("loop"), img.size


# ── Which files move ──────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", FORMATS)
def test_an_animation_is_recognised(fmt):
    assert is_animated(moving(fmt).file)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "AVIF"])
def test_a_photo_is_not_an_animation(fmt):
    assert not is_animated(picture(tagged_photo(fmt), fmt).file)


def test_a_gif_with_one_picture_is_not_an_animation():
    assert not is_animated(picture(tagged_animation("GIF", ["red"])).file)


def test_a_file_that_is_missing_or_damaged_does_not_move():
    image, cut = moving(), moving()
    image.file.storage.delete(image.file.name)
    Path(cut.file.path).write_bytes(tagged_animation("GIF")[:20])

    assert not is_animated(image.file)
    assert not is_animated(cut.file)


def test_an_animation_with_a_damaged_end_is_a_still_picture():
    image = moving("PNG")
    path = Path(image.file.path)
    path.write_bytes(path.read_bytes()[:-60])

    assert len(read(image.get_rendition(ANIMATION))[0]) == 1


# ── The moving version ────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", FORMATS)
def test_the_moving_version_has_all_the_pictures_and_no_metadata(fmt):
    version = moving(fmt).get_rendition(ANIMATION)

    pictures, loop, _size = read(version)
    assert pictures == list(zip(ANIMATION_DURATIONS, "RGB"))
    assert loop == {"PNG": 3, "WEBP": 3, "GIF": 4, "AVIF": 0}[fmt]
    with version.file.open("rb") as file:
        assert not has_gps(file)
        assert b"comment" not in file.read()


def test_a_large_animation_becomes_smaller():
    image = picture(tagged_animation("GIF", size=(1600, 400)))

    version = image.get_rendition(ANIMATION)

    assert (version.width, version.height) == (800, 200)
    assert read(version)[2] == (800, 200)


def test_a_time_that_is_too_short_is_the_one_of_the_browsers():
    first, second = Pillow.new("RGB", (80, 60), "red"), Pillow.new("RGB", (80, 60), "blue")
    buf = io.BytesIO()
    first.save(buf, "GIF", save_all=True, append_images=[second], duration=[0, 250])

    pictures, loop, _size = read(picture(buf.getvalue()).get_rendition(ANIMATION))

    assert pictures == [(100, "R"), (250, "B")]
    assert loop == 1, "a GIF that does not say how often goes round once"


def test_many_pictures_make_a_smaller_animation(monkeypatch):
    """The time to make it depends on the pixels of all the pictures."""
    monkeypatch.setattr(animations, "MAX_PIXELS", 3 * 300 * 150)

    version = picture(tagged_animation("GIF", size=(600, 300))).get_rendition(ANIMATION)

    pictures, _loop, size = read(version)
    assert (len(pictures), size) == (3, (300, 150))


def test_two_visitors_together_make_the_version_once(committed, in_threads, monkeypatch):
    made, write, ready = [], animations._write, Barrier(2, timeout=20)

    def slow(*args):
        made.append(args)
        sleep(0.5)  # the other visitor arrives in the meantime
        return write(*args)

    monkeypatch.setattr(animations, "_write", slow)

    def visit():
        ready.wait()
        return Client().get(animation_url(committed))

    first, second = in_threads(visit, visit)

    assert (first.status_code, second.status_code) == (302, 302)
    assert first.url == second.url
    assert len(made) == 1


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("size", [(200, 40), (1600, 80)])
def test_a_picture_that_its_button_would_cover_stays_still(place, size):
    image = picture(tagged_animation("GIF", size=size))

    assert "animation" not in PLACES[place](image)
    assert len(read(image.get_rendition(ANIMATION))[0]) == 1


@pytest.mark.parametrize("place", PLACES)
def test_an_animation_that_stays_too_heavy_is_a_still_picture(place, monkeypatch):
    monkeypatch.setattr(animations, "MAX_SIZE", 10)
    image = moving()

    assert len(read(image.get_rendition(ANIMATION))[0]) == 1
    assert "animation" not in PLACES[place](image)


def test_an_older_file_over_the_limit_of_pixels_stays_still(settings):
    settings.PHOTO_MAX_PIXELS = 120 * 60 * 2

    assert len(read(moving().get_rendition(ANIMATION))[0]) == 1


# ── The pages ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("place", PLACES)
def test_the_page_has_the_first_picture_and_a_hidden_button(place, client):
    html = soup_of(PLACES[place](moving()))

    [button] = html.find_all("button")
    assert button.has_attr("hidden"), "without the script nothing moves"
    assert button["type"] == "button"
    assert button["data-stop"] == button["aria-label"] == "Stop the animation"
    assert button["data-start"] == "Start the animation"
    address = button["data-animation"]
    assert address not in html.img["src"] + html.img.get("srcset", "")
    assert not button.find_parent("a")
    script = button.find_next_sibling("script")
    assert (script["type"], script["src"]) == ("module", "/static/js/animation.js")

    answer = client.get(address)
    assert answer.status_code == 302
    version = Rendition.objects.get(filter_spec=ANIMATION)
    assert answer["Location"] == version.url
    assert len(read(version)[0]) == 3


def test_the_photos_that_open_move_only_in_the_window():
    """The script of the window takes the button from there: js/photo-preview.js."""
    html = soup_of(gallery_block(moving(), True))

    template = html.select_one("a[data-lightbox-src] + template")
    assert template.button["data-script"] == "/static/js/animation.js"


def test_once_made_the_page_goes_straight_to_the_file():
    image = moving()
    version = image.get_rendition(ANIMATION)

    button = soup_of(image_block(image)).select_one(".animation__button")

    assert button["data-animation"] == version.url


STATIC_BLOCK = (
    '<figure class="block-image" data-align="center"> '
    '<img src="{url}" alt="A wheel" loading="lazy" width="40" height="30"> '
    '<figcaption class="block-image__caption">A wheel</figcaption> </figure>'
)


def test_a_still_picture_has_the_same_page_as_ever(django_assert_num_queries):
    image = ImageFactory()
    version = image.get_rendition("width-800")
    fresh = get_image_model().objects.get(pk=image.pk)
    block = ImageBlock()
    value = block.normalize({"image": fresh, "caption": "A wheel", "alignment": "center"})

    with django_assert_num_queries(1):  # the version, as before
        html = block.render(value)

    assert " ".join(html.split()) == STATIC_BLOCK.format(url=version.url)
    assert list(image.renditions.values_list("filter_spec", flat=True)) == ["width-800"]


@pytest.mark.parametrize("place", PLACES)
def test_nothing_about_animations_around_a_still_picture(place):
    image = ImageFactory()

    html = PLACES[place](image)

    assert "animation" not in html and "<template" not in html
    assert not image.renditions.filter(filter_spec=ANIMATION).exists()


def test_the_editor_of_a_text_has_the_picture_only():
    html = get_image_format("left").image_to_editor_html(moving(), "A wheel")

    assert html.startswith("<img ") and html.count("<") == 1


def test_the_photos_of_an_album_ask_the_database_the_same(client):
    """Their versions arrive together, also the moving ones."""
    root = Collection.get_first_root_node()
    albums = root.add_child(instance=Collection(name="Gallery albums"))
    album = albums.add_child(instance=Collection(name="Rally"))
    page = Page.objects.filter(depth=2).first().add_child(
        instance=GalleryPage(title="Gallery", slug="gallery", root_collection=albums)
    )
    ImageFactory(collection=album)

    def count():
        with CaptureQueriesContext(connection) as queries:
            html = client.get(page.url, {"album": album.pk}).content.decode()
        return len(queries), html.count("animation__button")

    count()
    before = count()
    for _ in range(3):
        moving(collection=album)

    assert before[1] == 0
    assert count() == (before[0], 3)


# ── The look ──────────────────────────────────────────────────────────────


def test_the_button_is_large_enough_for_a_finger():
    css = (Path(settings.BASE_DIR) / "static/css/base.css").read_text()

    rule = css.split(".block-hero-slider__pause {")[1].split("}")[0]
    assert "width: 2rem;" in rule and "height: 2rem;" in rule
    assert ".animation__button[hidden] {\n  display: none;" in css


def test_who_asked_for_less_motion_starts_it_by_hand():
    script = (Path(settings.BASE_DIR) / "static/js/animation.js").read_text()

    assert "(prefers-reduced-motion: reduce)" in script
    assert "if (!lessMotion.matches && " in script


def test_the_button_has_no_text_for_a_summary():
    html = render_to_string("includes/animation_button.html", {"moving": "/a.webp"})

    assert soup_of(html).get_text().strip() == ""
