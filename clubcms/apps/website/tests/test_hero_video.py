"""
The video at the top of a page: its picture never covers it, and it can be stopped.

The script (``static/js/hero-video.js``) shows the button. How it behaves needs a browser.
"""

import pytest
from bs4 import BeautifulSoup
from django.conf import settings

from apps.core.tests.css_page import Page
from apps.core.tests.test_theme_contrast import every_theme
from apps.factories import ImageFactory
from apps.website.blocks import HeroVideoBlock

pytestmark = pytest.mark.django_db

OWN = "/media/ride.mp4"
OTHER = "https://videos.example.com/ride.mp4"

WITH_A_VIDEO = """<html><body><section class="block-hero-video">{video}
<div class="block-hero-video__fallback"><img src="ride.jpg"></div>
</section></body></html>"""


@pytest.fixture()
def picture():
    return ImageFactory()


def hero(video_url, picture, **values):
    block = HeroVideoBlock()
    value = {"video_url": video_url, "fallback_image": picture.pk, "title": "Ride", **values}
    html = block.render(block.to_python(value))
    return BeautifulSoup(html, "html.parser")


def test_the_picture_is_in_the_video_until_it_starts(picture):
    """A browser shows the poster also when the video cannot be played."""
    page = hero(OWN, picture)

    assert ".fill-1920x900." in page.video["poster"]
    assert not page.select(".block-hero-video__fallback")


def test_a_video_of_another_site_leaves_its_place_to_the_picture(picture):
    page = hero(OTHER, picture)

    assert "<video" in str(page.template)
    assert page.select_one(".block-hero-video__fallback img")


@every_theme
def test_the_picture_goes_away_when_that_video_arrives(slug):
    before = Page(slug, "light", WITH_A_VIDEO.format(video=""))
    after = Page(slug, "light", WITH_A_VIDEO.format(video="<video></video>"))

    assert before.property(before.soup.section.div, "display") != "none"
    assert after.property(after.soup.section.div, "display") == "none"


@pytest.mark.parametrize("address", [OWN, OTHER])
def test_a_video_that_starts_by_itself_can_be_stopped(picture, address):
    """WCAG 2.2.2. The script shows the button when there is a video to see."""
    page = hero(address, picture)
    [button] = page.select(".block-hero-video__pause")
    [script] = page.select('script[type="module"]')

    assert button.has_attr("hidden")
    assert button["aria-label"] == button["data-pause"] == "Pause the video"
    assert button["data-play"] == "Play the video"
    assert script["src"].endswith("js/hero-video.js")
    assert (settings.BASE_DIR / "static" / "js" / "hero-video.js").is_file()
