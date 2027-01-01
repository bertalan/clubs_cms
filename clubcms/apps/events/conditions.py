"""
The conditions of sale that a person accepts before registering for an event with a price.

The club writes them on a page of the site. Until then nobody can register for such an event.
The registration keeps the text that the person read, word for word: the page can change or
go, what was accepted cannot.
"""

import hashlib

from django.db.models import Q
from django.utils import timezone
from wagtail.models import Locale

from apps.core.page_access import visible_pages
from apps.events.models import AcceptedConditions


def conditions_for(request, event, pricing):
    """
    The page that the person has to accept, or None.

    In the language of the menu if the club has written it, also for an event that is not
    translated. Otherwise in the one of the event, or in any other.

    None also when this person has nothing to pay. See ``are_missing_for`` for an event with a
    price and no page.
    """
    from apps.website.models.pages import SaleConditionsPage

    if pricing["final_price"] <= 0 and pricing["passenger_price"] <= 0:
        return None
    menu = Locale.get_active()
    if menu != event.locale:
        pages = visible_pages(SaleConditionsPage.objects.filter(locale=menu), request)
        # An alias has an address in this language, and the text of another.
        if page := pages.filter(alias_of=None).first():
            return page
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


def are_missing_for(request, event):
    """
    Whether the event has a price and this visitor finds no conditions to accept.

    Then nobody can register. The text in another language is better than none.
    """
    from apps.website.models.pages import SaleConditionsPage

    if not event.has_price:
        return False
    found = getattr(request, "finds_sale_conditions", None)
    if found is None:
        found = SaleConditionsPage.for_visitor(request, event.locale) is not None
        if request:
            request.finds_sale_conditions = found  # the same for all the events of a list
    return not found


def are_missing():
    """Whether an event with a price is closed because not everybody can read the conditions."""
    from apps.website.models.pages import EventDetailPage, SaleConditionsPage

    if visible_pages(SaleConditionsPage.objects.all()).exists():
        return False
    return (
        EventDetailPage.objects.live()
        .filter(
            # The same as EventDetailPage.has_price.
            Q(base_fee__gt=0) | Q(passenger_fee__gt=0, passenger_included=False),
            registration_open=True,
            start_date__gte=timezone.now(),
        )
        .exists()
    )
