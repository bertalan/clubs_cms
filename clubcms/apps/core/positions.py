"""
The coordinates that staff write in the panel. Without a position that exists there is no map,
and nobody would see why: the form says it instead.

The forms check only what somebody changes: an old mistake must not stop who changes something
else. So it is a rule of the forms, and not of the models, which also save by themselves. A block
in the text of a page does not know what was there before, so it always checks.
"""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from wagtail.admin.forms import WagtailAdminPageForm
from wagtail.blocks import StructBlock, StructBlockValidationError

from apps.mutual_aid.geo import parse_coordinates

NOT_A_POSITION = _(
    "Write the latitude and the longitude in decimal degrees, with a comma between them and a "
    "point before the decimals, for example 45.4642,9.1900. The latitude goes from -90 to 90, "
    "the longitude from -180 to 180."
)
ONLY_ONE = _("Write both coordinates, or none: with only one there is no map.")
LIMITS = {
    "latitude": (90, _("The latitude goes from -90 to 90, for example 45.916700.")),
    "longitude": (180, _("The longitude goes from -180 to 180, for example 9.316700.")),
}


def clean_position(form, name):
    """For a field with both numbers, in the ``clean_<name>`` of its form."""
    text = form.cleaned_data[name]
    if text and name in form.changed_data and not parse_coordinates(text):
        raise ValidationError(NOT_A_POSITION)
    return text


class LocationForm(WagtailAdminPageForm):
    """For a page with ``location_coordinates``."""

    def clean_location_coordinates(self):
        return clean_position(self, "location_coordinates")


class PositionBlock(StructBlock):
    """For a block with ``coordinates``."""

    def clean(self, value):
        cleaned, errors = None, {}
        try:
            cleaned = super().clean(value)
        except StructBlockValidationError as error:
            errors = error.block_errors
        text = (value.get("coordinates") or "").strip()
        if text and not parse_coordinates(text):
            errors = {"coordinates": ValidationError(NOT_A_POSITION), **errors}
        if errors:
            raise StructBlockValidationError(errors)
        return cleaned


class TwoCoordinatesForm(WagtailAdminPageForm):
    """For a page with a field for each number."""

    def clean(self):
        cleaned = super().clean()
        if not LIMITS.keys() & set(self.changed_data):
            return cleaned
        for name, (most, message) in LIMITS.items():
            value = cleaned.get(name)
            if value is not None and abs(value) > most:
                self.add_error(name, message)
        empty = [name for name in LIMITS if cleaned.get(name) is None]
        if len(empty) == 1 and not any(self.has_error(name) for name in LIMITS):
            self.add_error(empty[0], ONLY_ONE)
        return cleaned
