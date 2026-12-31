"""
Where our members can help, as a partner club and a visitor may know it.

A member who is alone in an area can be recognised. So what leaves the site is coarse on
purpose, and every public answer comes from ``public_areas``:

- An area is a square of a fixed grid, about 55 by 39 km in Italy. Nobody who asks chooses
  its place or its size, so it cannot be divided in small pieces, and areas never overlap.
- The number is there only from ``MIN_MEMBERS`` up. Below, the answer is ``None``, the same
  for one member and for two.
- So is the name: at least ``MIN_MEMBERS`` members wrote it. The others are together in the
  other areas, wherever they are.
- The list changes once a day. Two answers of the same day are equal, so nobody sees the
  moment when one member comes or goes.
- The order is alphabetical: an order by number would tell which areas are the smallest.
"""

import re
from collections import Counter, defaultdict
from math import floor

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.mutual_aid.geo import parse_coordinates

MIN_MEMBERS = 3

# Side of a square, in degrees.
SQUARE = 0.5

# The members of all the places without a name.
OTHER_AREAS = ""

# A member writes the town by hand: a text with digits can be a street or a phone number.
TOWN = re.compile(r"[^\W\d_][^\d,;:@/()]*")


def reachable_helpers():
    """
    Valid members and staff who offer help and want to receive the requests. Everybody can
    open an account, so an account alone must not receive who asks, nor be counted.
    """
    # The same rule as ``ClubUser.is_active_member``.
    valid = Q(card_status="active", membership_expiry__gte=timezone.localdate())
    return (
        get_user_model()
        .objects.filter(aid_available=True, aid_requests=True, is_active=True)
        .filter(valid | Q(is_staff=True))
        .exclude(aid_location_city="")
        .exclude(email="")
        .order_by("pk")
    )


def helpers_by_area():
    """The name of each area, with its members. It never leaves the site."""
    helpers = [(helper, _town(helper), _square(helper)) for helper in reachable_helpers()]
    squares_of = defaultdict(Counter)
    for _helper, town, square in helpers:
        if town and square:
            squares_of[town][square] += 1

    places = defaultdict(list)
    for helper, town, square in helpers:
        if not square and squares_of[town]:
            square = _first(squares_of[town])
        places[square or town].append((helper, town))

    areas = defaultdict(list)
    for members in places.values():
        towns = Counter(town for _helper, town in members if town)
        areas[_name(towns)] += [helper for helper, _town in members]
    return areas


def _name(towns):
    """The town that most members of a place wrote. It must not be the word of one of them."""
    town = _first(towns) if towns else OTHER_AREAS
    return town if towns[town] >= MIN_MEMBERS else OTHER_AREAS


def public_areas():
    """What everybody may know: ``[{"area": name, "members": number or None}]``."""
    key = f"mutual_aid_areas_{timezone.localdate()}"
    areas = cache.get(key)
    # An empty list hides nobody: the first helper of a club does not wait for tomorrow.
    if not areas:
        areas = _coarse_areas()
        cache.set(key, areas, 60 * 60 * 24)
    return areas


def _coarse_areas():
    return [
        {"area": name, "members": len(helpers) if len(helpers) >= MIN_MEMBERS else None}
        for name, helpers in sorted(
            helpers_by_area().items(),
            key=lambda item: (item[0] == OTHER_AREAS, item[0].casefold()),
        )
    ]


def describe(area, members):
    """The sentence for the visitors, on our site and on the one of a partner."""
    if members and area:
        text = _("{count} members available in the {area} area")
    elif members:
        text = _("{count} members available in other areas")
    elif area:
        text = _("Some members available in the {area} area")
    else:
        text = _("Some members available in other areas")
    return text.format(count=members, area=area)


def _square(helper):
    coordinates = parse_coordinates(helper.aid_coordinates)
    return tuple(floor(value / SQUARE) for value in coordinates) if coordinates else None


def _town(helper):
    town = " ".join(helper.aid_location_city.split())
    if not TOWN.fullmatch(town):
        return ""
    return town.title() if town in (town.lower(), town.upper()) else town


def _first(counter):
    """The most common, and the first in order when two are equal: always the same one."""
    return min(counter, key=lambda value: (-counter[value], value))
