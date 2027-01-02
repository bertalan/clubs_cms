"""
Utility functions for the events app.

Provides pricing calculations, ICS calendar generation,
waitlist promotion logic, and EventsAreaPage URL resolution.
"""

import logging
from collections import defaultdict
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import get_language, override
from django.utils.translation import gettext_lazy as _
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale, Site

from apps.core.hidden_addresses import spell
from apps.core.page_access import visible_pages

logger = logging.getLogger(__name__)

# Extra people one registration can bring, not counting the passenger.
MAX_GUESTS = 20


# ---------------------------------------------------------------------------
# EventsAreaPage URL resolver
# ---------------------------------------------------------------------------


def events_area_url(route_name, args=None, default="/", site=None):
    """
    Resolve a URL for an EventsAreaPage routable sub-page, in the active language.

    Args:
        route_name: The route name (e.g. "my_registrations", "payment_choice").
        args: Optional list of positional args for the route.
        default: What to return on a site without the page.
        site: Whose page, if there is more than one site: the member is signed in on one.
            Without a page of its own, that of another site.

    Returns:
        str: The resolved URL path, or *default*.
    """
    from apps.website.models.pages import EventsAreaPage

    # Not page.localized: the versions made by code can have nothing in common.
    pages = list(EventsAreaPage.objects.live())
    if site:
        pages = [page for page in pages if _is_page_of(page, site)] or pages
    language = Locale.get_active().pk
    page = next((page for page in pages if page.locale_id == language), None)
    page = page or next(iter(pages), None)
    if page and page.url:
        if args:
            return page.url + page.reverse_subpage(
                route_name, args=[str(a) for a in args]
            )
        return page.url + page.reverse_subpage(route_name)
    return default


def person_of(registration, viewer):
    """Who made the registration, as this viewer can read it."""
    if registration.user:
        return registration.user.get_visible_name(viewer=viewer)
    guest = f"{registration.first_name} {registration.last_name}".strip()
    return guest or registration.email


def payment_state(registration, is_test):
    """The state of the payment as staff read it. Two words, if no money has moved."""
    state = registration.get_payment_status_display()
    return _("{state} (test)").format(state=state) if is_test else str(state)


def _is_page_of(page, site):
    address = page.get_url_parts()
    return bool(address) and address[0] == site.pk


def site_of(event):
    """The site that the event belongs to. The main one for a page outside all of them."""
    return event.get_site() or Site.objects.get(is_default_site=True)


# ---------------------------------------------------------------------------
# The language versions of an event
# ---------------------------------------------------------------------------


def original_version(pages):
    """
    Choose the original among the language versions of one event, or None.

    It is the page that wagtail-localize translated into the others. Copies made by
    code have no record: the default language is then the original, or the oldest page.
    """
    pages = list(pages.select_related("locale").order_by("pk"))
    if len(pages) < 2:
        return pages[0] if pages else None

    from wagtail_localize.models import Translation

    translated = set(
        Translation.objects.filter(source__object=pages[0].translation_key).values_list(
            "target_locale", flat=True
        )
    )
    pages = [page for page in pages if page.locale_id not in translated] or pages
    default = get_supported_content_language_variant(settings.LANGUAGE_CODE)
    return next((p for p in pages if p.locale.language_code == default), pages[0])


def one_per_event(pages, language=None):
    """
    Return one page for each event of the queryset, in the same order.

    The version in *language* or, without one, the original among those in *pages*.
    """
    pages = list(pages.select_related("locale"))
    events = defaultdict(list)
    for page in pages:
        events[page.translation_key].append(page)

    chosen = set()
    for versions in events.values():
        pks = [page.pk for page in versions if page.locale.language_code == language]
        if len(versions) > 1 and not pks:
            all_versions = type(versions[0]).objects.filter(pk__in=[p.pk for p in versions])
            pks = [original_version(all_versions).pk]
        chosen.add(pks[0] if pks else versions[0].pk)
    return [page for page in pages if page.pk in chosen]


def favorite_events(user, request):
    """The events the user saved, from any language, that the request can open."""
    from apps.events.models import EventFavorite
    from apps.website.models.pages import EventDetailPage

    saved = EventFavorite.objects.filter(user=user).values("event__translation_key")
    pages = EventDetailPage.objects.filter(translation_key__in=saved).order_by("start_date")
    return one_per_event(visible_pages(pages, request), get_language())


def own_registrations(user, events):
    """
    The registrations of the user for these events, by the translation key of the event.

    In any language, with a place or on the waiting list.
    """
    from apps.events.models import SEAT_STATUSES, EventRegistration

    found = {}
    if user and user.is_authenticated:
        for registration in EventRegistration.objects.filter(
            user=user,
            event__translation_key__in=[event.translation_key for event in events],
            status__in=[*SEAT_STATUSES, "waitlist"],
        ).select_related("event"):
            key = registration.event.translation_key
            # Old ones can be two, from two languages: the one with a place counts.
            if key not in found or registration.holds_seats:
                found[key] = registration
    return found


def with_own_registration(user, events):
    """The same events, each with ``own_registration``: the one of the user, or None."""
    events = list(events)
    found = own_registrations(user, events)
    for event in events:
        event.own_registration = found.get(event.translation_key)
    return events


# ---------------------------------------------------------------------------
# 1. calculate_current_tier — find the active PricingTier for an event
# ---------------------------------------------------------------------------


def calculate_current_tier(event_page):
    """
    Return the currently active PricingTier for the given event page.

    Tiers are evaluated from the longest time-before-event to the
    shortest.  The first tier whose deadline has not yet passed
    (i.e. we are still *before* the tier boundary) is the active one.

    Returns None if no tier is active or no tiers are defined.
    """
    now = timezone.now()
    start = event_page.start_date
    if not start:
        return None

    # Fetch tiers ordered from longest offset to shortest
    tiers = list(
        event_page.pricing_tiers.all().order_by(
            "-days_before", "-hours_before", "-minutes_before"
        )
    )
    if not tiers:
        return None

    for tier in tiers:
        offset = timedelta(
            days=tier.days_before,
            hours=tier.hours_before,
            minutes=tier.minutes_before,
        )
        tier_deadline = start - offset
        if now <= tier_deadline:
            return tier

    # All tier deadlines have passed — no active tier
    return None


# ---------------------------------------------------------------------------
# 2. calculate_price — compute final price with tier + member discounts
# ---------------------------------------------------------------------------


def _percent(value):
    """A discount from 0 to 100, also if the stored number is older than the limits."""
    return max(0, min(value or 0, 100))


def _discounted(amount, percent):
    """Take a percentage off, rounded to the cent: what is shown is what is paid."""
    price = amount * (100 - _percent(percent)) / Decimal(100)
    return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _early_bird_discount(event_page):
    """Return the early-bird percentage, 0 once its deadline has passed."""
    deadline = getattr(event_page, "early_bird_deadline", None)
    if not deadline or timezone.now() > deadline:
        return 0
    return _percent(getattr(event_page, "early_bird_discount", 0))


def calculate_price(event_page, user=None):
    """
    Calculate the price of an event for this user (None for a guest).

    The only place where the price is computed: the event page, the
    registration form, the stored amount and the emails all use it.

    The early bird and the pricing tier are both discounts on time, so they
    do not add up: the higher one applies.  The member discount is added to
    it.  Discounts are capped at 100%.

    The price is the same in every language: the one of the original version.

    Returns a dict with:
        - base_fee: Decimal
        - tier: PricingTier or None (also None when the early bird wins)
        - tier_discount_percent: int
        - early_bird_discount_percent: int (0 when the tier wins)
        - member_discount_percent: int
        - total_discount_percent: int (capped at 100)
        - final_price: Decimal
        - member_price: Decimal, what a member without a better plan pays
        - passenger_price: Decimal
    """
    event_page = event_page.original
    base_fee = Decimal(str(event_page.base_fee or 0))

    tier = calculate_current_tier(event_page)
    tier_discount = _percent(tier.discount_percent) if tier else 0
    early_bird = _early_bird_discount(event_page)
    if early_bird and early_bird > tier_discount:
        tier, tier_discount = None, 0
    else:
        early_bird = 0
    time_discount = tier_discount + early_bird

    event_member_discount = _percent(
        getattr(event_page, "member_discount_percent", 0)
    )
    member_discount = 0
    if user and getattr(user, "is_active_member", False):
        # Use the higher of event member_discount_percent and user max_discount_percent
        user_max_discount = _percent(getattr(user, "max_discount_percent", 0))
        member_discount = max(event_member_discount, user_max_discount)

    total_discount = _percent(time_discount + member_discount)

    return {
        "base_fee": base_fee,
        "tier": tier,
        "tier_discount_percent": tier_discount,
        "early_bird_discount_percent": early_bird,
        "member_discount_percent": member_discount,
        "total_discount_percent": total_discount,
        "final_price": _discounted(base_fee, total_discount),
        "member_price": _discounted(base_fee, time_discount + event_member_discount),
        "passenger_price": _calculate_passenger_price(event_page, user),
    }


def registration_total(pricing, guests=0, has_passenger=False):
    """Return the amount of a registration: the only place that adds the prices."""
    total = pricing["final_price"] * (1 + guests)
    return total + pricing["passenger_price"] if has_passenger else total


def registration_totals(pricing):
    """
    Return the amounts the registration form can show, ready to print.

    One row for each number of guests, so the script of the page chooses a
    row and never calculates.
    """
    return [
        {
            name: number_format(amount, decimal_pos=2)
            for name, amount in {
                "guests": registration_total(pricing, guests) - pricing["final_price"],
                "total": registration_total(pricing, guests),
                "with_passenger": registration_total(pricing, guests, has_passenger=True),
            }.items()
        }
        for guests in range(MAX_GUESTS + 1)
    ]


def price_key(pricing):
    """Return the prices as the form sends them back, to notice a change."""
    return f"{pricing['final_price']} {pricing['passenger_price']}"


def _calculate_passenger_price(event_page, user=None):
    """
    Calculate the price for a passenger/companion.

    If passenger_included is True, returns 0.
    If passenger_fee is 0, uses the base_fee.
    Applies passenger_member_discount_percent if user is an active member.
    """
    if getattr(event_page, "passenger_included", False):
        return Decimal("0.00")

    passenger_fee = Decimal(str(getattr(event_page, "passenger_fee", 0) or 0))
    if passenger_fee <= 0:
        passenger_fee = Decimal(str(event_page.base_fee or 0))

    discount = 0
    if user and getattr(user, "is_active_member", False):
        discount = getattr(event_page, "passenger_member_discount_percent", 0)

    return _discounted(passenger_fee, discount)


# ---------------------------------------------------------------------------
# 3. generate_single_ics — ICS for a single event
# ---------------------------------------------------------------------------


def _escape_ics(text):
    """Escape text for use in an ICS field value, without an email address to collect."""
    if not text:
        return ""
    return (
        spell(str(text)).replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _format_dt(dt):
    """Format a datetime as ICS DTSTART/DTEND value (UTC)."""
    if dt.tzinfo is not None:
        from datetime import timezone as tz

        dt = dt.astimezone(tz.utc)
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _build_vevent(event, lines):
    """Append a VEVENT block to *lines* for a single event."""
    # The same event for the calendar apps, from any language.
    original = event.original
    lines.append("BEGIN:VEVENT")
    lines.append(f"UID:event-{original.pk}@clubcms")
    lines.append(f"DTSTART:{_format_dt(original.start_date)}")

    if original.end_date:
        lines.append(f"DTEND:{_format_dt(original.end_date)}")
    else:
        # Fallback: 2-hour duration so calendar apps don't show 0-length events
        fallback_end = original.start_date + timedelta(hours=2)
        lines.append(f"DTEND:{_format_dt(fallback_end)}")

    lines.append(f"SUMMARY:{_escape_ics(event.title)}")

    # Location
    location_parts = []
    if getattr(event, "location_name", ""):
        location_parts.append(event.location_name)
    if getattr(event, "location_address", ""):
        location_parts.append(event.location_address)
    if location_parts:
        lines.append(f"LOCATION:{_escape_ics(', '.join(location_parts))}")

    # GEO (latitude;longitude per RFC 5545)
    lat = getattr(event, "latitude", None)
    lng = getattr(event, "longitude", None)
    if lat is not None and lng is not None:
        lines.append(f"GEO:{lat};{lng}")

    # Description (no PII)
    description = getattr(event, "search_description", "") or ""
    if description:
        lines.append(f"DESCRIPTION:{_escape_ics(description)}")

    # URL — link back to event page
    url = getattr(event, "full_url", "") or ""
    if url:
        lines.append(f"URL:{url}")

    # Categories from tags
    tags = getattr(event, "tags", None)
    if tags:
        try:
            tag_names = [t.name for t in tags.all()]
        except (AttributeError, TypeError):
            tag_names = []
        if tag_names:
            lines.append(f"CATEGORIES:{_escape_ics(','.join(tag_names))}")

    # SEQUENCE from last_published_at (revision counter)
    last_pub = getattr(event, "last_published_at", None)
    if last_pub:
        lines.append(f"LAST-MODIFIED:{_format_dt(last_pub)}")

    now_str = _format_dt(timezone.now())
    lines.append(f"DTSTAMP:{now_str}")
    lines.append("SEQUENCE:0")
    lines.append("END:VEVENT")


def generate_single_ics(event):
    """
    Generate an ICS calendar string for a single event page.

    Only exposes event data (title, dates, location) — no PII.

    Args:
        event: An EventDetailPage instance.

    Returns:
        str: A complete ICS calendar string.
    """
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ClubCMS//Event//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    _build_vevent(event, lines)
    lines.append("END:VCALENDAR")

    return "\r\n".join(lines)


# ---------------------------------------------------------------------------
# 4. generate_ics — ICS for multiple events
# ---------------------------------------------------------------------------


def generate_ics(events, cal_name=None):
    """
    Generate an ICS calendar string for a list of event pages.

    Only exposes event data (title, dates, location) — no PII.

    Args:
        events: An iterable of EventDetailPage instances.
        cal_name: Calendar display name (defaults to translated
                  "My Favorite Events").

    Returns:
        str: A complete ICS calendar string with multiple VEVENTs.
    """
    if cal_name is None:
        cal_name = str(_("My Favorite Events"))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ClubCMS//Events//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ics(cal_name)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]

    for event in events:
        _build_vevent(event, lines)

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


# ---------------------------------------------------------------------------
# 5. promote_from_waitlist — when a spot opens
# ---------------------------------------------------------------------------


def lock_event(event_page):
    """
    Lock the event until the transaction ends and return it as it is stored now.

    Who gives seats takes this lock before counting them: otherwise two requests
    at the same time could give the same seat. It holds every language version, and
    returns the original one.
    """
    from apps.website.models.pages import EventDetailPage

    return original_version(
        EventDetailPage.objects.select_for_update(of=("self",), no_key=True).filter(
            translation_key=event_page.translation_key
        )
    )


def seats_over_the_limit(event_page):
    """How many people and places, if the event has more people than places."""
    from apps.events.models import EventRegistration

    limit = event_page.original.max_attendees
    people = EventRegistration.objects.of_event(event_page).holding_seats().seats()
    return {"people": people, "places": limit} if limit and people > limit else None


def promote_from_waitlist(event_page):
    """
    Give the free seats to the waiting list, after a cancellation.

    In order of registration. A group larger than the seats left keeps its turn,
    and the seats go to those after it: a new registration could take them anyway.
    An event without a limit has no waiting list.

    Returns the promoted registrations.
    """
    from apps.events.models import EventRegistration

    promoted = []
    with transaction.atomic():
        limit = lock_event(event_page).max_attendees
        if not limit:
            return promoted

        registrations = EventRegistration.objects.of_event(event_page)
        free = limit - registrations.holding_seats().seats()
        # By number and not by time: the clock of a computer can go back when it is set right.
        waiting = registrations.filter(status="waitlist").order_by("pk")
        for registration in waiting.select_for_update():
            if registration.seats <= free:
                registration.status = "registered"
                registration.save(update_fields=["status"])
                free -= registration.seats
                promoted.append(registration)

    for registration in promoted:
        announce_promotion(registration)
    return promoted


def announce_promotion(registration):
    """Tell who was waiting about the place, and until when to pay if there is a price."""
    try:
        start_the_days(registration)
        _announce_promotion(registration)
    except Exception:
        logger.exception(
            "Failed to announce the promotion of registration %s", registration.pk
        )


def start_the_days(registration):
    """Who has just got a place has all the days to pay from now."""
    from apps.events.models import EventRegistration
    from apps.events.payment import give_deadline, payment_settings_of

    if not registration.awaits_payment:
        return
    # Who had a place before, and lost it, has all the days again. Staff can have given more.
    before = registration.payment_expires_at
    registration.payment_expires_at = None
    if give_deadline(registration, payment_settings_of(registration.event)) and before:
        registration.payment_expires_at = max(before, registration.payment_expires_at)
    # Not with save(): a payment that arrives now must stay.
    EventRegistration.objects.filter(
        pk=registration.pk, payment_status__in=["pending", "expired"]
    ).update(payment_status="pending", payment_expires_at=registration.payment_expires_at)
    registration.refresh_from_db(fields=["payment_status", "payment_expires_at"])


def _announce_promotion(registration):
    from apps.events.closing import remember_told
    from apps.events.guests import offer_transfer
    from apps.events.payment import deadline_note
    from apps.events.signals import send_registration_email
    from apps.notifications.services import create_notification, get_email_language

    event = registration.event
    if not registration.user:
        offer_transfer(registration)
        # The active language is the one of who freed the place.
        with override(registration.guest_language):
            send_registration_email(registration)
        return

    if registration.awaits_payment:
        text = _(
            "A spot has opened up! You have been promoted from the waitlist for "
            "{event}. You can now choose how to pay."
        )
        page = ("payment_choice", [registration.pk])
    else:
        text = _(
            "A spot has opened up! You have been promoted "
            "from the waitlist for {event}."
        )
        page = ("my_registrations", None)

    with override(get_email_language(registration.user)):
        url = events_area_url(*page, default=event.url, site=site_of(event))
    notices = create_notification(
        notification_type="waitlist_promoted",
        title=lambda: _("Spot available: {event}").format(event=event.title),
        body=lambda: f"{text.format(event=event.title)} {deadline_note(registration)}".strip(),
        url=url,
        recipients=[registration.user],
        channels=["email", "push"],
        content_object=registration,
    )
    remember_told(registration, notices)
