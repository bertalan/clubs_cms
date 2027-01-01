"""
Route and waypoint blocks for the Club CMS website.

Blocks for motorcycle route maps with waypoints and elevation.
Template convention: website/blocks/{block_name_snake_case}.html
CSS class convention: block-{block-name} (kebab-case)
"""

from django.utils.translation import gettext_lazy as _

from wagtail.blocks import (
    CharBlock,
    ChoiceBlock,
    IntegerBlock,
    ListBlock,
    StructBlock,
    StructValue,
    TextBlock,
)

from apps.core.positions import PositionBlock

from .common import BlockSettings

STOP_TYPES = [
    ("start", _("Start")),
    ("waypoint", _("Waypoint")),
    ("fuel", _("Fuel stop")),
    ("food", _("Food / restaurant")),
    ("photo", _("Photo spot")),
    ("warning", _("Warning / caution")),
    ("end", _("End")),
]
# Font Awesome, in the list and on the map. A plain waypoint has only its number.
STOP_ICONS = {
    "start": "fa-flag",
    "fuel": "fa-gas-pump",
    "food": "fa-utensils",
    "photo": "fa-camera",
    "warning": "fa-triangle-exclamation",
    "end": "fa-flag-checkered",
}
ROUTE_TYPES = [
    ("scenic", _("Scenic ride")),
    ("touring", _("Touring")),
    ("sport", _("Sport / twisties")),
    ("offroad", _("Off-road / adventure")),
    ("commute", _("Commute / practical")),
]
DIFFICULTIES = [
    ("easy", _("Easy")),
    ("moderate", _("Moderate")),
    ("challenging", _("Challenging")),
    ("expert", _("Expert")),
]

# ---------------------------------------------------------------------------
# WaypointBlock
# ---------------------------------------------------------------------------


class WaypointValue(StructValue):
    @property
    def icon(self):
        return STOP_ICONS.get(self.get("icon_type"), "")

    @property
    def type_label(self):
        return dict(STOP_TYPES).get(self.get("icon_type"), "")


class WaypointBlock(PositionBlock):
    """
    A single waypoint along a motorcycle route.
    """

    name = CharBlock(
        max_length=255,
        required=True,
        label=_("Name"),
        help_text=_(
            "For example Passo dello Stelvio. Shown in the list under the map "
            "and when a visitor clicks the marker."
        ),
    )
    address = CharBlock(
        max_length=500,
        required=False,
        label=_("Address"),
    )
    coordinates = CharBlock(
        max_length=100,
        required=True,
        label=_("Coordinates"),
        help_text=_(
            "Latitude and longitude separated by a comma, for example "
            "46.5287,10.4531."
        ),
    )
    icon_type = ChoiceBlock(
        choices=STOP_TYPES,
        default="waypoint",
        label=_("Point type"),
    )
    notes = TextBlock(
        required=False,
        label=_("Notes"),
        help_text=_(
            "Shown in the list under the map and "
            "when a visitor clicks the marker."
        ),
    )

    class Meta:
        icon = "site"
        label = _("Waypoint")
        value_class = WaypointValue


# ---------------------------------------------------------------------------
# RouteBlock
# ---------------------------------------------------------------------------


class RouteValue(StructValue):
    @property
    def type_label(self):
        return dict(ROUTE_TYPES).get(self.get("route_type"), "")

    @property
    def difficulty_label(self):
        return dict(DIFFICULTIES).get(self.get("difficulty"), "")


class RouteBlock(StructBlock):
    """
    Full motorcycle route with multiple waypoints and metadata.
    Rendered as an interactive map with the route path.
    """

    title = CharBlock(
        max_length=255,
        required=True,
        label=_("Route name"),
    )
    description = TextBlock(
        required=False,
        label=_("Description"),
    )
    waypoints = ListBlock(
        WaypointBlock(),
        min_num=2,
        label=_("Waypoints"),
        help_text=_(
            "Add at least 2, from start to finish. The map joins them with "
            "a line in this order."
        ),
    )
    route_type = ChoiceBlock(
        choices=ROUTE_TYPES,
        default="touring",
        label=_("Route type"),
    )
    distance = CharBlock(
        max_length=50,
        required=False,
        label=_("Distance"),
        help_text=_("Shown exactly as written, for example 320 km."),
    )
    elevation = CharBlock(
        max_length=50,
        required=False,
        label=_("Elevation gain"),
        help_text=_("Shown exactly as written, for example 2500 m."),
    )
    estimated_duration = CharBlock(
        max_length=50,
        required=False,
        label=_("Riding time"),
        help_text=_("Shown exactly as written, for example 5-6 hours."),
    )
    difficulty = ChoiceBlock(
        choices=DIFFICULTIES,
        default="moderate",
        label=_("Difficulty"),
    )
    map_height = IntegerBlock(
        default=500,
        label=_("Map height"),
        help_text=_("In pixels, for example 500."),
    )
    settings = BlockSettings(required=False, label=_("Advanced settings"))

    class Meta:
        template = "website/blocks/route_block.html"
        icon = "site"
        label = _("Route map")
        value_class = RouteValue
