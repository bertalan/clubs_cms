"""
The conditions of sale that a person accepts before registering for an event with a price.

The club writes them on a page of the site. The registration keeps the text that the
person read, word for word: the page can change or go, what was accepted cannot.
"""

import hashlib

from django.db.models import Q
from django.utils import timezone

from apps.events.models import AcceptedConditions


def conditions_for(request, event, pricing):
    """
    The page that the person has to accept, in the language of the event, or None.

    None also when nothing can have a price, or the club has not written the page.
    """
    from apps.website.models.pages import SaleConditionsPage

    if pricing["final_price"] <= 0 and pricing["passenger_price"] <= 0:
        return None
    return SaleConditionsPage.for_visitor(request, event.locale)


def digest_of(page):
    """The form sends it back: a text that changed in the meantime was not accepted."""
    text = "\n".join([page.locale.language_code, page.title, page.body])
    return hashlib.sha256(text.encode()).hexdigest()


def accepted_version(page):
    """The text of this page as it is now. The same text is stored once."""
    version, _created = AcceptedConditions.objects.get_or_create(
        digest=digest_of(page),
        defaults={
            "language": page.locale.language_code,
            "title": page.title,
            "text": page.body,
            "published_at": page.last_published_at or timezone.now(),
        },
    )
    return version


def are_missing():
    """Whether people can register for an event with a price and accept nothing."""
    from apps.website.models.pages import EventDetailPage, SaleConditionsPage

    if SaleConditionsPage.objects.live().exists():
        return False
    return (
        EventDetailPage.objects.live()
        .filter(
            Q(base_fee__gt=0) | Q(passenger_fee__gt=0),
            registration_open=True,
            start_date__gte=timezone.now(),
        )
        .exists()
    )
