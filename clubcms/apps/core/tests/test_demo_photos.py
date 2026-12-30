"""A new load of the demo uses again the photos it already has: the service that gave them may refuse."""

from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from wagtail.images import get_image_model
from wagtail.images.tests.utils import get_test_image_file_jpeg

from apps.website.models import HomePage

Image = get_image_model()


def demo_photo(title, filename):
    return Image.objects.create(title=title, file=get_test_image_file_jpeg(filename=filename))


@pytest.fixture()
def refused():
    """The photo service answers every request with an error."""
    with patch("apps.core.demo.loader.http_requests.get", side_effect=OSError("401")) as get:
        yield get


@pytest.mark.django_db
def test_a_new_load_keeps_the_demo_photos_it_needs(refused):
    call_command("build_demo_db", lang="en", verbosity=0)
    hero = demo_photo("Demo: hero_homepage", "demo_1.jpg")
    unused = demo_photo("Demo: gone_from_the_data", "demo_2.jpg")
    own = demo_photo("Our bikes", "bikes.jpg")

    call_command(
        "load_demo", "--lang", "en", "--primary", "--flush", "--apply", stdout=StringIO()
    )

    assert set(Image.objects.values_list("pk", flat=True)) == {hero.pk, own.pk}
    assert not Image.objects.filter(pk=unused.pk).exists()
    assert HomePage.objects.get().hero_image == hero
    asked = [call.args[0] for call in refused.call_args_list]
    assert asked and len(asked) == 20
