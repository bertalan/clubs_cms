"""
How many members of the other clubs are interested in our events.

Only numbers, and only from ``MIN_MEMBERS`` up: with one or two people, everybody in the two
clubs knows who they are. So a smaller number does not leave the site, and one that an older
site sends is not kept.

Two answers close in time would tell a small number by difference: "3 going, 3 interested",
then "4 going" means that one of the three has changed their mind. So the numbers change once
a day, at night, whatever the members choose in the meantime.
"""

import logging
from collections import defaultdict

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Exists, OuterRef
from django.utils import timezone

from apps.federation.models import ExternalEvent, ExternalEventInterest, FederatedClub
from apps.mutual_aid.areas import MIN_MEMBERS
from apps.website.functions import FEDERATION, is_on

logger = logging.getLogger(__name__)

LEVELS = ("going", "interested", "maybe")

# More members than a club sends to one event. A larger number is a mistake, or made up.
MAX_FROM_A_CLUB = 1000

# A partner sends its numbers again every day. More than one day can fail.
KEEP_SECONDS = 60 * 60 * 24 * 3


def numbers_to_share(counts):
    """The numbers of an event without the small ones, and without what is not a number."""
    if not isinstance(counts, dict):
        return {}
    return {
        level: counts[level]
        for level in LEVELS
        if type(counts.get(level)) is int and counts[level] >= MIN_MEMBERS
    }


def count_interests():
    """
    Once a day: the numbers of our members that each partner may know until tomorrow.
    ``sync_interest_counts`` sends them.

    An event without numbers gets a message only if the partner has some to forget: an empty
    message about a new event would tell that the first person is interested.
    """
    if not is_on(FEDERATION):
        return
    with transaction.atomic():
        if not cache.add(f"federation_counted_{timezone.localdate()}", True, 60 * 60 * 24):
            return
        people = defaultdict(dict)
        for event, level, number in (
            ExternalEventInterest.objects.filter(external_event__start_date__gte=timezone.now())
            .values_list("external_event", "interest_level")
            .annotate(number=Count("pk"))
        ):
            people[event][level] = number
        coming = ExternalEvent.objects.filter(start_date__gte=timezone.now())
        for event in coming.select_for_update():
            numbers = numbers_to_share(people[event.pk])
            to_send = numbers if numbers or event.partner_has_numbers else None
            if to_send != event.numbers_to_send:
                event.numbers_to_send = to_send
                event.save(update_fields=["numbers_to_send"])


def events_to_tell():
    """The coming events whose numbers wait to leave, the next one first."""
    return ExternalEvent.objects.filter(
        numbers_to_send__isnull=False, start_date__gte=timezone.now()
    ).order_by("start_date", "pk")


def clubs_to_tell():
    if not is_on(FEDERATION):
        return FederatedClub.objects.none()
    events = events_to_tell().filter(source_club=OuterRef("pk"))
    return FederatedClub.objects.filter(Exists(events), is_active=True, is_approved=True)


def _key(event_pk, club_pk):
    return f"federation_interest:{event_pk}:{club_pk}"


def keep_numbers(event, club, counts):
    """
    What a partner sent for one of our events replaces what it sent before. Everybody reads
    the total, so a number above ``MAX_FROM_A_CLUB`` is not kept.
    """
    numbers = numbers_to_share(counts)
    kept = {level: number for level, number in numbers.items() if number <= MAX_FROM_A_CLUB}
    if kept != numbers:
        logger.warning("Too many people from %s for event %s", club.short_code, event.pk)
    cache.set(_key(event.pk, club.pk), kept, KEEP_SECONDS)


def _coming_events():
    from apps.website.models import EventDetailPage

    return EventDetailPage.objects.live().public().filter(start_date__gte=timezone.now())


def _partners():
    return FederatedClub.objects.filter(is_active=True, is_approved=True)


def people_interested(event):
    """
    For everybody, on the page of one of our events: how many people of the partner clubs are
    going, interested or may go, all together. None without a number.

    At least that many, because a club does not send a number below ``MIN_MEMBERS``. So the
    total never holds a smaller one either, also when it comes from one club.
    """
    from apps.events.utils import one_per_event

    versions = _coming_events().filter(translation_key=event.translation_key)
    # The page that the partners know: see FederationEventsAPIView
    pages = one_per_event(versions)
    keys = [
        _key(page.pk, club) for page in pages for club in _partners().values_list("pk", flat=True)
    ]
    return sum(sum(numbers.values()) for numbers in cache.get_many(keys).values()) or None


def numbers_received():
    """One row for each coming event and each club with a number, the next event first."""
    clubs = _partners().order_by("name")
    pairs = {
        _key(event.pk, club.pk): (event, club)
        for event in _coming_events().order_by("start_date", "pk")
        for club in clubs
    }
    kept = cache.get_many(pairs)
    return [
        {"event": event, "club": club, "numbers": [kept[key].get(level) for level in LEVELS]}
        for key, (event, club) in pairs.items()
        if kept.get(key)
    ]
