"""Haversine distance calculation for mutual aid geo-search."""

import math


def haversine_km(lat1, lon1, lat2, lon2):
    """Return great-circle distance in km between two (lat, lon) points."""
    R = 6371  # Earth radius in km
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# Areas of 0.1 degrees, about 11 by 8 km in Italy: no point is farther than 8 km
# from the centre of its area.
AREA_DECIMALS = 1
AREA_ERROR_KM = 8


def area_centre(coords):
    """
    Return the centre of the area of *coords*: all that the others may know about a
    position that is not shared, both as a distance and as a circle on the map.

    The same for every point of the area, down to the text: adding zero turns -0.0, which
    would say on which side of the meridian of Greenwich the helper is, into 0.0.
    """
    lat, lon = (round(value, AREA_DECIMALS) + 0.0 for value in coords)
    return lat, lon


def distance_within(lat, lng, coords, radius_km, exact):
    """
    Return the km from (lat, lng) to *coords*, or None when out of the radius.

    The caller chooses the start and the radius, so a few answers are enough to
    work out a position. Unless *exact*, the answer depends only on the area of
    the helper, and the radius grows by the error: nobody near is left out.
    """
    if exact:
        distance = haversine_km(lat, lng, *coords)
        return round(distance, 1) if distance <= radius_km else None
    distance = haversine_km(lat, lng, *area_centre(coords))
    return round(distance) if distance <= radius_km + AREA_ERROR_KM else None


def parse_coordinates(coord_string):
    """Parse a 'lat,lng' string into (float, float) or None."""
    if not coord_string or "," not in coord_string:
        return None
    parts = coord_string.split(",", 1)
    try:
        lat = float(parts[0].strip())
        lng = float(parts[1].strip())
        if -90 <= lat <= 90 and -180 <= lng <= 180:
            return (lat, lng)
    except (ValueError, IndexError):
        pass
    return None
