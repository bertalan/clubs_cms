"""The logo of the club, if it can be seen on the white of the card."""

import logging

from PIL import Image, ImageOps

from apps.core.theming.colour import UI_MINIMUM, WHITE, contrast

logger = logging.getLogger(__name__)

# Enough for the space on the card at 600 dots per inch.
LARGEST = (600, 400)
# How much of the logo must stand out. The rest may be a light detail of the drawing.
VISIBLE_SHARE = 0.4


def readable_logo(site_settings):
    """
    The picture of the logo, or None.

    The logo for dark pages comes second: it is usually white, but not always.
    """
    for logo in (site_settings.logo, site_settings.logo_dark):
        picture = _load(logo) if logo else None
        if picture and _is_visible(picture):
            return picture
    return None


def _load(logo):
    """
    The picture without its empty margins, or None if it cannot be drawn.

    An SVG has no pixels. A file that is missing must not take the card away.
    """
    try:
        with logo.file.open("rb") as file, Image.open(file) as picture:
            picture.thumbnail(LARGEST)
            picture = picture.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        logger.warning("The logo %s is not on the card: %s", logo.pk, error)
        return None
    on_white = Image.new("RGBA", picture.size, WHITE)
    on_white.alpha_composite(picture)
    on_white = on_white.convert("RGB")
    return on_white.crop(ImageOps.invert(on_white).getbbox())


def _is_visible(picture):
    """Whether enough of what is drawn has the contrast of a sign on white."""
    drawn = visible = 0
    small = picture.copy()
    small.thumbnail((60, 60))
    for count, (red, green, blue) in small.getcolors(maxcolors=3600):
        ratio = contrast(f"#{red:02X}{green:02X}{blue:02X}", WHITE)
        # Pure white is the paper.
        drawn += count if ratio > 1.05 else 0
        visible += count if ratio >= UI_MINIMUM else 0
    return visible > 0 and visible >= drawn * VISIBLE_SHARE
