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


def is_town(text):
    """For our members and for the partners. A hidden character can turn or break a page."""
    return bool(TOWN.fullmatch(text)) and text.isprintable()


def helpers_today():
    """
    Valid members and staff who offer help: every list of helpers starts here. Everybody
    can open an account, and who leaves the club keeps it, so an account is not enough.
    """
    # The same rule as ``ClubUser.is_active_member``.
    valid = Q(card_status="active", membership_expiry__gte=timezone.localdate())
    return (
        get_user_model()
        .objects.filter(aid_available=True, is_active=True)
        .filter(valid | Q(is_staff=True))
    )


def reachable_helpers():
    """
    The helpers who said yes to the requests of people who are not members. The others
    help only the members: a stranger neither reaches nor counts them.
    """
    return (
        helpers_today()
        .filter(aid_requests=True, aid_open_since__isnull=False)
        .exclude(aid_location_city="")
        .exclude(email="")
        .order_by("pk")
    )


def public_areas():
    """What everybody may know: ``[{"area": name, "members": number or None}]``."""
    return _today()["areas"]


def helpers_in(area):
    """Who can help at this moment in an area of today. They never leave the site."""
    names = _today()["names"]
    return [helper for helper in reachable_helpers() if _area(helper, names) == area]


def _today():
    """
    The public list, with the name that each place has until tomorrow. A visitor chooses an
    area of this list: its name must find the same places, also if the members write other
    towns in the meantime. The places stay in this module, because they are not coarse.
    """
    # Not "today": the lists with that name counted also who had not said yes.
    key = f"mutual_aid_open_{timezone.localdate()}"
    today = cache.get(key)
    # An empty list hides nobody: the first helper of a club does not wait for tomorrow.
    if not today or not today["areas"]:
        helpers = list(reachable_helpers())
        names = _names(helpers)
        numbers = Counter(_area(helper, names) for helper in helpers)
        areas = [
            {"area": name, "members": numbers[name] if numbers[name] >= MIN_MEMBERS else None}
            for name in sorted(numbers, key=lambda name: (name == OTHER_AREAS, name.casefold()))
        ]
        today = {"areas": areas, "names": names}
        cache.set(key, today, 60 * 60 * 24)
    return today


def _names(helpers):
    """The name of each place: a square, or a town for the members without a position."""
    squares_of = defaultdict(Counter)
    for helper in helpers:
        if _square(helper):
            squares_of[_town(helper)][_square(helper)] += 1
    # A member without a position is where most members of the same town are.
    square_of = {town: _first(squares) for town, squares in squares_of.items() if town}

    towns_in = defaultdict(Counter)
    for helper in helpers:
        town = _town(helper)
        towns_in[_square(helper) or square_of.get(town, town)][town] += 1
    names = {place: _name(towns) for place, towns in towns_in.items()}
    return names | {town: names[square] for town, square in square_of.items()}


def _name(towns):
    """The town that most members of a place wrote. It must not be the word of one of them."""
    written = {town: n for town, n in towns.items() if town and n >= MIN_MEMBERS}
    return _first(written) if written else OTHER_AREAS


def _area(helper, names):
    return names.get(_square(helper), names.get(_town(helper), OTHER_AREAS))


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
    if not is_town(town):
        return ""
    return town.title() if town in (town.lower(), town.upper()) else town


def _first(numbers):
    """The most common, and the first in order when two are equal: always the same one."""
    return min(numbers, key=lambda value: (-numbers[value], value))
