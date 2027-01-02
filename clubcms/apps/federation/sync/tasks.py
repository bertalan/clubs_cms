"""
Federation sync tasks.

Handles fetching events from partner clubs, syncing interest counts,
and cleaning up old external events. Designed to be called by
django-q2 scheduled tasks or the management command.
"""

import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from time import monotonic
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone as dj_tz
from django_q.models import OrmQ
from django_q.tasks import async_task

from apps.federation.api.security import build_signed_request
from apps.federation.interest import clubs_to_tell, events_to_tell
from apps.federation.models import ExternalEvent, FederatedClub
from apps.federation.utils import sanitize_html, web_address
from apps.mutual_aid.areas import MIN_MEMBERS, is_town
from apps.mutual_aid.geo import parse_coordinates
from apps.website.functions import FEDERATION, MUTUAL_AID, is_on

logger = logging.getLogger(__name__)

# Timeout for outbound HTTP requests (seconds)
HTTP_TIMEOUT = 30

# What a partner can write freely, or point at another site. When one of these
# changes, an event that staff approved by hand waits for them again.
REVIEWED_FIELDS = (
    "event_name", "description", "location_name", "location_address",
    "image_url", "detail_url",
)

# One request for each event. A partner accepts 60 in an hour, and the events, the areas of
# roadside help and the button of the staff need some too.
INTERESTS_PER_HOUR = 40

# The worker stops a job after 60 seconds: no new request after the first number. The second
# one counts twice, to connect and to wait for the answer.
SECONDS_FOR_A_PARTNER = 30
INTEREST_TIMEOUT = 10

# What a message about one event can get.
TAKEN, REFUSED, LATER, STOP = "taken", "refused", "later", "stop"

# Bytes of the answer about the events: about a hundred of them, each with the longest
# description that we keep. A longer answer is cut, so it is not valid and changes nothing.
MAX_EVENTS_ANSWER = 2_000_000

# The answer about roadside help is short: bytes, and areas.
MAX_AID_ANSWER = 100_000
MAX_AID_AREAS = 100


def build_events_request(club, from_date):
    """Signed GET for the partner's events, with the credential it issued us."""
    url = f"{club.base_url.rstrip('/')}/api/federation/events/?from_date={from_date}"
    return build_signed_request(url, club.outbound_key, club.outbound_secret)


def _clubs_to_ask(**which):
    """
    The active partners, if the club exchanges something. A club whose key we do not have
    yet, as the ones of the demo, cannot be asked: it is not an error.
    """
    if not is_on(FEDERATION):
        return []
    clubs = FederatedClub.objects.filter(is_active=True, is_approved=True, **which)
    return [club for club in clubs if club.has_outbound_credential]


def sync_all_clubs():
    """
    Every hour: ask each partner for its events and its areas of roadside help. Each one in a
    job of its own, so a partner that does not answer takes no time from the others.

    A partner whose last job is still in the queue gets no other one.
    """
    function = f"{__name__}.sync_partner"
    jobs = [job.task for job in OrmQ.objects.all()]
    waiting = {job["args"][0] for job in jobs if job.get("func") == function}
    for club in _clubs_to_ask():
        if str(club.pk) not in waiting:
            # A job that fails does not start again by itself: the next hour asks again.
            async_task(function, str(club.pk), ack_failure=True)


def sync_partner(club_pk):
    """Returns whether the events arrived. It can have been switched off in the meantime."""
    club = next(iter(_clubs_to_ask(pk=club_pk)), None)
    if club is None:
        return False
    error = None
    try:
        sync_club_events(club_pk)
    except Exception as exc:
        error = exc
        logger.error("Failed to sync %s: %s", club.short_code, exc)
    # To wait a second time for a site that does not answer could take all the time of the job.
    no_answer = isinstance(error, OSError) and not isinstance(error, urllib.error.HTTPError)
    try:
        if no_answer:
            _forget_aid_areas(club)
        else:
            sync_aid_areas(club)
    except Exception as exc:
        # Only the kind of error: the text can repeat what the partner sent.
        logger.error("Failed to sync the aid areas of %s: %s", club.short_code, type(exc).__name__)
    return error is None


def sync_club_events(club_id):
    """
    Fetch events from a single partner club via their Federation API.

    Builds an HMAC-signed request, fetches the JSON response via
    ``urllib``, and upserts ``ExternalEvent`` records.

    Parameters
    ----------
    club_id : str
        UUID primary key of the ``FederatedClub`` record (as string).
    """
    club = FederatedClub.objects.get(pk=club_id)

    if not club.has_outbound_credential:
        error_msg = f"Missing the partner's access key or secret for {club.short_code}: sync skipped"
        logger.error(error_msg)
        club.last_error = error_msg
        club.save(update_fields=["last_error"])
        raise ValueError(error_msg)

    from_date = (dj_tz.now() - timedelta(days=1)).date().isoformat()
    req = build_events_request(club, from_date)

    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
            raw = response.read(MAX_EVENTS_ANSWER).decode("utf-8")
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        error_msg = f"HTTP {exc.code} from {club.short_code}: {exc.reason}"
        logger.error(error_msg)
        club.last_error = error_msg
        club.save(update_fields=["last_error"])
        raise
    except urllib.error.URLError as exc:
        error_msg = f"Connection error for {club.short_code}: {exc.reason}"
        logger.error(error_msg)
        club.last_error = error_msg
        club.save(update_fields=["last_error"])
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        error_msg = f"Invalid JSON from {club.short_code}: {exc}"
        logger.error(error_msg)
        club.last_error = error_msg
        club.save(update_fields=["last_error"])
        raise

    # Parse and upsert events
    events = data.get("events", [])
    created_count = 0
    updated_count = 0

    for event_data in events:
        external_id = event_data.get("id", "")
        if not external_id:
            continue

        # Parse dates
        start_date = _parse_datetime(event_data.get("start_date"))
        if start_date is None:
            logger.warning("Skipping event %s: invalid start_date", external_id)
            continue

        end_date = _parse_datetime(event_data.get("end_date"))

        # Sanitize description HTML
        description = sanitize_html(event_data.get("description", ""))

        # Whatever the partner writes there: a wrong position is no position.
        lat, lon = event_data.get("location_lat"), event_data.get("location_lon")
        lat, lon = parse_coordinates(f"{lat},{lon}") or (None, None)

        defaults = {
            "event_name": event_data.get("event_name", "")[:255],
            "start_date": start_date,
            "end_date": end_date,
            "location_name": event_data.get("location_name", "")[:255],
            "location_address": event_data.get("location_address", "")[:500],
            "location_lat": lat,
            "location_lon": lon,
            "description": description,
            "event_status": event_data.get("event_status", "EventScheduled"),
            "image_url": web_address(event_data.get("image_url"))[:200],
            "detail_url": web_address(event_data.get("detail_url"))[:200],
        }

        # Staff approved what they read. Dates and status pass without them: a
        # visitor must know at once that an event is moved or cancelled.
        if not club.auto_import:
            saved = ExternalEvent.objects.filter(
                source_club=club, external_id=external_id
            ).first()
            if saved:
                # A new version of the filter is not a change made by the partner.
                # Only a text that differs is filtered again: a second pass can
                # change it, for example the line breaks of <pre>.
                if saved.description != description:
                    saved.description = sanitize_html(saved.description)
                if any(getattr(saved, name) != defaults[name] for name in REVIEWED_FIELDS):
                    defaults["is_approved"] = False

        _, created = ExternalEvent.objects.update_or_create(
            source_club=club,
            external_id=external_id,
            defaults=defaults,
            # Staff may change the approval later: only a new event gets it here.
            create_defaults={**defaults, "is_approved": club.auto_import},
        )

        if created:
            created_count += 1
        else:
            updated_count += 1

    # Update club sync status
    club.last_sync = dj_tz.now()
    club.last_error = ""
    club.save(update_fields=["last_sync", "last_error"])

    logger.info(
        "Synced %s: %d created, %d updated (of %d total)",
        club.short_code,
        created_count,
        updated_count,
        len(events),
    )


def sync_aid_areas(club):
    """
    Read in which areas the members of a partner club can help on the road.

    Without a good answer the areas saved before are deleted: nobody knows if they are
    still true. A partner that does not share them, or that has an older version, refuses.
    A club that we cannot ask, as the ones of the demo, stays as it is.
    """
    from apps.mutual_aid.models import MutualAidPage

    if not club.has_outbound_credential:
        return
    club.aid_areas, club.aid_url = [], ""
    pages = MutualAidPage.objects.live().filter(enable_federation=True)
    if is_on(MUTUAL_AID) and pages.exists():
        request = build_signed_request(
            f"{club.base_url.rstrip('/')}/api/federation/aid-areas/",
            club.outbound_key,
            club.outbound_secret,
        )
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                answer = json.loads(response.read(MAX_AID_ANSWER))
            club.aid_areas = _read_aid_areas(answer["areas"])
            club.aid_url = _address_on_the_site_of(club, answer.get("url"))
        except Exception as error:
            logger.info("No aid areas from %s: %s", club.short_code, error)
    club.save(update_fields=["aid_areas", "aid_url"])


def _forget_aid_areas(club):
    club.aid_areas, club.aid_url = [], ""
    club.save(update_fields=["aid_areas", "aid_url"])


def _read_aid_areas(rows):
    """
    Only the name of the area and the number, whatever else a partner sends: an older or
    changed site could still send its members, or a number that we must not show.
    """
    areas = []
    for row in rows[:MAX_AID_AREAS]:
        name = " ".join(row["area"].split())
        members = row.get("members")
        if name and not (len(name) <= 100 and is_town(name)):
            continue
        if type(members) is not int or members < MIN_MEMBERS:
            members = None
        areas.append({"area": name, "members": members})
    return areas


def _address_on_the_site_of(club, url):
    """The button says that it opens the site of the partner: another site is not accepted."""
    url = web_address(url)
    same_site = urlsplit(url).netloc == urlsplit(club.base_url).netloc
    return url if same_site and len(url) <= 500 else ""


def sync_interest_counts():
    """
    Send each partner the numbers of last night that it does not have yet: see
    ``count_interests``. Each one in a job of its own, so a partner that does not answer
    takes no time from the others.
    """
    for club in clubs_to_tell():
        async_task(f"{__name__}.send_interest_counts", club.pk)


def send_interest_counts(club_pk):
    """What does not fit in this hour, or does not arrive, goes in the next one as it is."""
    club = clubs_to_tell().filter(pk=club_pk).first()
    if club is None:
        return
    our_code = getattr(settings, "FEDERATION_OUR_CLUB_CODE", "")
    start = monotonic()
    for event in events_to_tell().filter(source_club=club)[:INTERESTS_PER_HOUR]:
        if monotonic() - start > SECONDS_FOR_A_PARTNER:
            break
        answer = _post_interest_to_partner(
            club, event.external_id, event.numbers_to_send, our_code
        )
        if answer == STOP:
            break
        if answer != LATER:
            _note_the_answer(event, was_taken=answer == TAKEN)


@transaction.atomic
def _note_the_answer(event, was_taken):
    """The numbers of a new day can have come while the message was leaving."""
    numbers = event.numbers_to_send
    row = ExternalEvent.objects.select_for_update().filter(pk=event.pk).first()
    if row is None:
        return
    if row.numbers_to_send == numbers:
        row.numbers_to_send = None
    elif was_taken and numbers and row.numbers_to_send is None:
        # That count found small numbers, and the partner had none to forget yet.
        row.numbers_to_send = {}
    if was_taken:
        row.partner_has_numbers = bool(numbers)
    row.save(update_fields=["numbers_to_send", "partner_has_numbers"])


def _post_interest_to_partner(club, event_id, counts, our_code):
    """
    POST interest counts for a single event to a partner club.

    Return TAKEN, REFUSED if the partner does not want this event, LATER if it had an error
    about it, and STOP if the next events would not arrive either.
    """
    if not club.has_outbound_credential:
        logger.warning("Missing the partner's access key or secret for %s: interest push skipped", club.short_code)
        return STOP
    url = f"{club.base_url.rstrip('/')}/api/federation/interest/"

    body_data = {
        "event_id": event_id,
        "club_code": our_code,
        "counts": counts,
    }
    body_bytes = json.dumps(body_data).encode("utf-8")
    req = build_signed_request(
        url, club.outbound_key, club.outbound_secret, method="POST", body=body_bytes
    )

    try:
        with urllib.request.urlopen(req, timeout=INTEREST_TIMEOUT) as response:
            result = json.loads(response.read().decode("utf-8"))
            logger.debug(
                "Posted interest to %s for event %s: %s",
                club.short_code, event_id, result,
            )
            return TAKEN
    except Exception as exc:
        logger.warning(
            "Failed to post interest to %s for event %s: %s",
            club.short_code, event_id, exc,
        )
        code = getattr(exc, "code", None) or 0
        if code in (400, 404):  # it has taken the event away
            return REFUSED
        return LATER if code >= 500 else STOP


def past_events(days):
    """The external events that started more than *days* days ago."""
    return ExternalEvent.objects.filter(start_date__lt=dj_tz.now() - timedelta(days=days))


def cleanup_past_events(days=90):
    """
    Remove external events older than *days* days.

    Parameters
    ----------
    days : int
        Number of days after which past events are deleted.
        Defaults to 90.

    Returns
    -------
    int
        Number of deleted events.
    """
    deleted, _ = past_events(days).delete()
    logger.info("Cleaned up %d past external events (older than %d days)", deleted, days)
    return deleted


def _parse_datetime(value):
    """
    Parse an ISO 8601 datetime string into a timezone-aware datetime.

    Returns ``None`` on failure.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError, AttributeError):
        return None
