"""
Federation API views.

Endpoints for partner clubs to consume our events and send interest counts.
All endpoints are HMAC-authenticated and rate-limited.
"""

import json
import logging
import time
from datetime import date, timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from apps.federation.api.security import claim_nonce, verify_request
from apps.federation.interest import keep_numbers
from apps.federation.models import FederatedClub
from apps.website.functions import FEDERATION, MUTUAL_AID, is_on

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rate-limit constants
# ---------------------------------------------------------------------------
FEDERATION_RATE_LIMIT = 60  # max requests per hour per partner
FEDERATION_RATE_WINDOW = 3600  # seconds


def _rate_limit_check(club):
    """
    Count one request. True if the partner has used up the ones of this hour of the clock.

    The lock on the club is there because the cache cannot add one by itself: requests that
    arrive together would all read the same number.
    """
    cache_key = f"federation_rate_{club.pk}_{int(time.time()) // FEDERATION_RATE_WINDOW}"
    with transaction.atomic():
        FederatedClub.objects.select_for_update(no_key=True).filter(pk=club.pk).first()
        used = cache.get(cache_key, 0)
        if used >= FEDERATION_RATE_LIMIT:
            return True
        cache.set(cache_key, used + 1, FEDERATION_RATE_WINDOW)
    return False


def _authenticate_partner(request):
    """
    Authenticate a federation API request.

    Reads X-Federation-Key, X-Timestamp, X-Nonce and X-Signature, looks up
    the partner by the access key we issued it, verifies the HMAC signature
    with the paired secret, rejects reused nonces and checks rate limits.

    Returns
    -------
    tuple[FederatedClub | None, JsonResponse | None]
        ``(club, None)`` on success, ``(None, error_response)`` on failure.
        A club that has switched the exchange off answers 404 to everybody.
    """
    if not is_on(FEDERATION, request):
        return None, JsonResponse({"error": "Not found"}, status=404)

    federation_key = request.headers.get("X-Federation-Key", "")
    timestamp = request.headers.get("X-Timestamp", "")
    nonce = request.headers.get("X-Nonce", "")
    signature = request.headers.get("X-Signature", "")
    auth_failed = JsonResponse({"error": "Authentication failed"}, status=401)

    if not federation_key or not timestamp or not nonce or not signature:
        return None, JsonResponse(
            {"error": "Missing authentication headers"}, status=401
        )

    try:
        club = FederatedClub.objects.get(
            inbound_key=federation_key,
            is_active=True,
            is_approved=True,
        )
    except FederatedClub.DoesNotExist:
        logger.warning("Federation auth failed: unknown key %s...", federation_key[:8])
        return None, auth_failed

    if not verify_request(
        secret=club.inbound_secret,
        method=request.method,
        path=request.get_full_path(),
        timestamp=timestamp,
        nonce=nonce,
        signature=signature,
        body=request.body,
    ):
        logger.warning("Federation HMAC verification failed for %s", club.short_code)
        return None, auth_failed

    if not claim_nonce(club.pk, nonce):
        logger.warning("Federation nonce reused by %s", club.short_code)
        return None, auth_failed

    # Counted only after authentication, so a stranger who knows the key
    # cannot use up the partner's quota.
    if _rate_limit_check(club):
        logger.warning("Federation rate limit exceeded for %s", club.short_code)
        return None, JsonResponse(
            {"error": "Rate limit exceeded"}, status=429
        )

    return club, None


# ---------------------------------------------------------------------------
# Events API
# ---------------------------------------------------------------------------


@method_decorator(csrf_exempt, name="dispatch")
class FederationEventsAPIView(View):
    """
    GET /api/federation/events/

    Returns our published events for an authenticated partner club.
    Query params:
        from_date (YYYY-MM-DD): only events starting on or after this date.
    """

    http_method_names = ["get"]

    def get(self, request):
        club, error = _authenticate_partner(request)
        if error:
            return error

        # Check that we are sharing events with this partner
        if not club.share_our_events:
            return JsonResponse(
                {"error": "Event sharing is not enabled for this partner"},
                status=403,
            )

        # Parse from_date filter
        from_date_str = request.GET.get("from_date", "")
        if from_date_str:
            try:
                from_date = date.fromisoformat(from_date_str)
            except ValueError:
                from_date = date.today() - timedelta(days=1)
        else:
            from_date = date.today() - timedelta(days=1)

        # Query published events
        from apps.events.utils import one_per_event
        from apps.website.models.pages import EventDetailPage

        events_qs = (
            EventDetailPage.objects.live()
            .public()
            .filter(start_date__date__gte=from_date)
            .order_by("start_date")
        )

        events_data = []
        # One id for each event: the interest of the partner is counted on it.
        for event in one_per_event(events_qs):
            # Parse coordinates if available
            lat = None
            lon = None
            if event.location_coordinates:
                parts = event.location_coordinates.split(",")
                if len(parts) == 2:
                    try:
                        lat = float(parts[0].strip())
                        lon = float(parts[1].strip())
                    except (ValueError, IndexError):
                        pass

            # Build image URL
            image_url = ""
            if event.cover_image:
                try:
                    rendition = event.cover_image.get_rendition("fill-800x400")
                    image_url = request.build_absolute_uri(rendition.url)
                except Exception:
                    pass

            events_data.append(
                {
                    "id": str(event.pk),
                    "event_name": event.title,
                    "start_date": event.start_date.isoformat(),
                    "end_date": event.end_date.isoformat() if event.end_date else None,
                    "location_name": event.location_name,
                    "location_address": event.location_address,
                    "location_lat": lat,
                    "location_lon": lon,
                    "description": event.intro or "",
                    "event_status": "EventScheduled",
                    "image_url": image_url,
                    "detail_url": request.build_absolute_uri(event.url),
                }
            )

        our_name = getattr(settings, "FEDERATION_OUR_CLUB_NAME", "")
        our_code = getattr(settings, "FEDERATION_OUR_CLUB_CODE", "")
        base_url = getattr(settings, "WAGTAILADMIN_BASE_URL", "")

        return JsonResponse(
            {
                "club": {
                    "name": our_name,
                    "code": our_code,
                    "url": base_url,
                },
                "events": events_data,
                "total": len(events_data),
                "last_updated": timezone.now().isoformat(),
            }
        )


# ---------------------------------------------------------------------------
# Mutual aid API
# ---------------------------------------------------------------------------


@method_decorator(csrf_exempt, name="dispatch")
class FederationAidAreasAPIView(View):
    """
    GET /api/federation/aid-areas/

    The areas where our members help: ``{"url": …, "areas": [{"area", "members"}]}``.
    ``members`` is null below 3. It takes no parameters: a partner that could choose the
    area would find a low number with more questions. See ``apps/mutual_aid/areas.py``.
    """

    http_method_names = ["get"]

    def get(self, request):
        club, error = _authenticate_partner(request)
        if error:
            return error

        from apps.mutual_aid.areas import public_areas
        from apps.mutual_aid.models import MutualAidPage

        page = MutualAidPage.objects.live().public().first()
        if not (club.share_our_helpers and page and is_on(MUTUAL_AID, request)):
            return JsonResponse(
                {"error": "Mutual aid is not shared with this partner"}, status=403
            )
        url = page.get_url(request) + page.reverse_subpage("ask_for_help")
        return JsonResponse(
            {"url": request.build_absolute_uri(url), "areas": public_areas()}
        )


# ---------------------------------------------------------------------------
# Interest API
# ---------------------------------------------------------------------------


@method_decorator(csrf_exempt, name="dispatch")
class FederationInterestAPIView(View):
    """
    POST /api/federation/interest/

    Receives interest counts from a partner club for one of our events.
    Body JSON:
        {
            "event_id": "<page_id>",
            "club_code": "PARTNER",
            "counts": {"interested": 5, "going": 3, "maybe": 2}
        }
    """

    http_method_names = ["post"]

    def post(self, request):
        club, error = _authenticate_partner(request)
        if error:
            return error

        # Parse JSON body
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        if not isinstance(body, dict):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        event_id = body.get("event_id")
        if not event_id:
            return JsonResponse({"error": "event_id is required"}, status=400)

        # Validate event exists
        from apps.website.models.pages import EventDetailPage

        try:
            event = EventDetailPage.objects.live().public().get(pk=event_id)
        except (EventDetailPage.DoesNotExist, TypeError, ValueError):
            return JsonResponse({"error": "Event not found"}, status=404)

        # The club is the one of the key, whatever the body says.
        keep_numbers(event, club, body.get("counts"))
        logger.info("Received federation interest from %s for event %s", club.short_code, event.pk)

        return JsonResponse({"status": "ok", "received": True})
