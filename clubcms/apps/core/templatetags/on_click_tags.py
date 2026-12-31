"""
Maps, videos and images of other sites, shown after a click.

Another site learns the address of a visitor as soon as the page loads something
from it, so the page shows a text, a button and a link in place of the content.
The rest is in static/js/on-click.js.
"""

import json
from urllib.parse import urlencode, urlsplit

from django import template
from django.utils.translation import gettext as _

register = template.Library()

MAP_SITE = "https://www.openstreetmap.org/"


@register.simple_tag(takes_context=True)
def other_site(context, address):
    """The host of an address outside this site, or an empty string."""
    host = urlsplit(address or "").hostname
    request = context.get("request")
    if not host or (request and host == urlsplit(f"//{request.get_host()}").hostname):
        return ""
    return host


@register.inclusion_tag("includes/partner_images.html", takes_context=True)
def partner_images(context, items, field):
    """One box for the images of a list, if some of them come from another site."""
    if any(other_site(context, getattr(item, field)) for item in items):
        return {"group": "partner-images"}
    return {}


@register.inclusion_tag("includes/map_on_click.html")
def map_on_click():
    """A map that another script draws, with the event ``map:ready``."""
    return {"address": MAP_SITE}


@register.inclusion_tag("includes/map_on_click.html")
def point_map(latitude, longitude, title="", *lines, zoom=14, directions=False):
    """A map with one point. ``title`` and ``lines`` go in its popup."""
    point = _point(latitude, longitude, title, lines)
    if point and directions:
        at = ",".join(map(str, point["at"]))
        point["directions"] = {
            "text": _("Get directions"),
            "url": f"https://maps.google.com/maps?daddr={at}",
        }
    return _map([point], zoom)


@register.inclusion_tag("includes/map_on_click.html")
def coordinates_map(coordinates, zoom=14):
    """The same, from ``"45.4642,9.1900"``."""
    latitude, _comma, longitude = str(coordinates).partition(",")
    return _map([_point(latitude, longitude)], zoom)


@register.inclusion_tag("includes/map_on_click.html")
def route_map(waypoints):
    """The stops of a route, numbered, and a line from one to the next.

    A stop with a type of its own has its icon in place of the pin.
    """
    points = []
    for number, stop in enumerate(waypoints, start=1):
        latitude, _comma, longitude = str(stop.get("coordinates")).partition(",")
        title = f"{number}. {stop.get('name')}"
        kind = stop.type_label if stop.icon else ""
        point = _point(latitude, longitude, title, [kind, stop.get("notes")])
        points.append(point and point | ({"icon": stop.icon} if stop.icon else {}))
    return _map(points, line=True)


@register.inclusion_tag("includes/map_on_click.html")
def features_map(features):
    """The points of a list of GeoJSON features, each with the link to its page."""
    points = []
    for feature in features:
        longitude, latitude = feature["geometry"]["coordinates"]
        point = _point(latitude, longitude, feature["properties"]["name"])
        points.append(point and point | {"url": feature["properties"]["url"] or ""})
    return _map(points)


def _point(latitude, longitude, title="", lines=()):
    """A point of a map, or None if the coordinates are wrong."""
    try:
        at = [float(latitude), float(longitude)]
    except (TypeError, ValueError):
        return None
    # The comparison is also false for "nan".
    if not (abs(at[0]) <= 90 and abs(at[1]) <= 180):
        return None
    lines = [str(line) for line in lines if line]
    return {"at": at, "title": str(title), "lines": lines}


def _map(points, zoom=14, line=False):
    points = [point for point in points if point]
    if not points:
        return {}
    latitudes, longitudes = zip(*(point["at"] for point in points))
    if len(points) == 1:
        [latitude], [longitude] = latitudes, longitudes
        address = f"?mlat={latitude}&mlon={longitude}#map={zoom}/{latitude}/{longitude}"
    else:
        area = {
            "minlon": min(longitudes),
            "minlat": min(latitudes),
            "maxlon": max(longitudes),
            "maxlat": max(latitudes),
        }
        address = f"?{urlencode(area)}"
    return {
        "address": MAP_SITE + address,
        "data": json.dumps({"points": points, "zoom": zoom, "line": line}),
    }
