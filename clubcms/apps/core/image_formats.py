"""
The images inside a text. Wagtail finds this module by its name.

The formats are those of Wagtail. An animation also moves: see ``apps.core.animations``.
"""

from django.template.loader import render_to_string
from django.utils.html import format_html
from wagtail.images.formats import (
    FORMATS,
    Format,
    register_image_format,
    unregister_image_format,
)

from apps.core.animations import animation_url


class MovingFormat(Format):
    def image_to_html(self, image, alt_text, extra_attributes=None):
        html = super().image_to_html(image, alt_text, extra_attributes)
        if extra_attributes is not None or not (moving := animation_url(image)):
            return html  # the editor passes some attributes
        button = render_to_string("includes/animation_button.html", {"moving": moving})
        return format_html('<span class="animation">{}{}</span>', html, button)


for one in list(FORMATS):
    unregister_image_format(one)
    register_image_format(MovingFormat(one.name, one.label, one.classname, one.filter_spec))
