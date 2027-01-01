"""The photos of a gallery: albums, gallery blocks, places."""

from django import template
from django.utils.translation import gettext
from wagtail.images.models import Filter
from wagtail.images.views.serve import generate_image_url

from apps.core.animations import ANIMATION, animation_url

register = template.Library()

LARGE = "max-1600x1200"
WIDTHS = (300, 600)  # of a thumbnail: the browser takes the one that suits its screen
# Width and height of each shape of the gallery block. The others keep the shape of the photo.
SHAPES = {"1x1": (1, 1), "4x3": (4, 3), "16x9": (16, 9), "3x4": (3, 4)}


def thumbnail_spec(shape, width):
    if shape not in SHAPES:
        return f"width-{width}"
    across, down = SHAPES[shape]
    return f"fill-{width}x{round(width * down / across)}"


ALBUM_VERSIONS = (LARGE, *(thumbnail_spec("1x1", width) for width in WIDTHS), ANIMATION)

register.simple_tag(animation_url, name="animation")


def photo_urls(image, *specs):
    """
    The addresses of some versions of a photo.

    A version that does not exist yet is made when a browser asks for it: made together,
    those of an album of 24 phone photos kept the page waiting for seconds.
    """
    filters = [Filter(spec) for spec in specs]
    ready = image.find_existing_renditions(*filters)
    return [
        ready[one].url if one in ready else generate_image_url(image, one.spec, "photo_version")
        for one in filters
    ]


@register.inclusion_tag("includes/photo.html")
def photo(image, caption="", alt="", shape="1x1", opens=True):
    """
    One photo of a ``.photo-grid``. With ``opens`` it is a link to its large version.

    ``alt`` is for a photo without a caption. The title of the photo takes no place here: it
    is often the name of the file. A link has nothing else inside, so it needs a name.

    A thumbnail that opens stays still, and an animation moves in the large version.
    """
    small, medium, large = photo_urls(
        image, *(thumbnail_spec(shape, width) for width in WIDTHS), LARGE
    )
    across, down = SHAPES.get(shape, (image.width, image.height))
    return {
        "id": image.pk,
        "caption": caption,
        "alt": caption or alt or (gettext("Photo") if opens else ""),
        "small": small,
        "medium": medium,
        "large": large if opens else "",
        "moving": animation_url(image),
        "width": WIDTHS[0],
        "height": round(WIDTHS[0] * down / across),
    }
