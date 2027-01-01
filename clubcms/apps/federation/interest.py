"""
How many members of the other clubs are interested in our events.

Only numbers, and only from ``MIN_MEMBERS`` up: with one or two people, everybody in the two
clubs knows who they are. So a smaller number does not leave the site, and one that an older
site sends is not kept.
"""

from django.core.cache import cache
from django.utils import timezone

from apps.federation.models import FederatedClub
from apps.mutual_aid.areas import MIN_MEMBERS

LEVELS = ("going", "interested", "maybe")

# A partner sends its numbers again every hour, and stops when nobody is interested any more.
KEEP_SECONDS = 60 * 60 * 24 * 2


def numbers_to_share(counts):
    """The numbers of an event without the small ones, and without what is not a number."""
    if not isinstance(counts, dict):
        return {}
    return {
        level: counts[level]
        for level in LEVELS
        if type(counts.get(level)) is int and counts[level] >= MIN_MEMBERS
    }


def _key(event_pk, club_pk):
    return f"federation_interest:{event_pk}:{club_pk}"


def keep_numbers(event, club, counts):
    """What a partner sent for one of our events replaces what it sent before."""
    cache.set(_key(event.pk, club.pk), numbers_to_share(counts), KEEP_SECONDS)


def numbers_received():
    """One row for each coming event and each club with a number, the next event first."""
    from apps.website.models import EventDetailPage

    events = EventDetailPage.objects.live().public().filter(start_date__gte=timezone.now())
    clubs = FederatedClub.objects.filter(is_active=True, is_approved=True).order_by("name")
    pairs = {
        _key(event.pk, club.pk): (event, club)
        for event in events.order_by("start_date", "pk")
        for club in clubs
    }
    kept = cache.get_many(pairs)
    return [
        {"event": event, "club": club, "numbers": [kept[key].get(level) for level in LEVELS]}
        for key, (event, club) in pairs.items()
        if kept.get(key)
    ]
