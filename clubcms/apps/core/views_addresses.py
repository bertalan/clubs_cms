"""The address search for the pages of the site. The service behind it is in addresses.py."""

from allauth.core.internal import ratelimit
from django.http import JsonResponse
from django.utils.translation import get_language, get_supported_language_variant, override
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from apps.core import addresses
from apps.mutual_aid.geo import parse_coordinates
from apps.website.functions import MUTUAL_AID, is_on

RATE_LIMITS = {"address_search": "30/10m/ip"}
SHORTEST, LONGEST = 3, 200


@require_POST  # an address in the URL would end up in the logs of the web server
@sensitive_post_parameters("q", "lat", "lng")
def address_search(request):
    """
    The places for the text in ``q``, or the one at ``lat`` and ``lng``.

    The answer has a message to show as it is, in the language of the page.
    """
    with override(_language_of_the_page(request)):
        places, message, status = _answer(request)
        return JsonResponse({"places": places, "message": message}, status=status)


def _answer(request):
    if not _has_the_search(request):
        return [], _("Log in to search for an address."), 403

    text = " ".join(request.POST.get("q", "").split())[:LONGEST]
    position = parse_coordinates(f"{request.POST.get('lat')},{request.POST.get('lng')}")
    if len(text) < SHORTEST and not position:
        return [], _("Write at least 3 letters."), 400

    if not ratelimit.consume(
        request, app="core", action="address_search", config=RATE_LIMITS
    ):
        message = _("Too many searches in a short time. Wait ten minutes, then try again.")
        return [], message, 429

    try:
        if position:
            places = addresses.place_at(*position, get_language())
        else:
            places = addresses.find(text, get_language())
    except addresses.NoAnswer:
        # Not an error of the site, which would write to the administrators
        return [], _("The address search does not answer now. Try again in a minute."), 200

    if not places:
        message = _("No place found. Check the text, or write only the town.")
    elif len(places) == 1:
        message = _("Place found: %(place)s") % {"place": places[0]["label"]}
    else:
        message = _("%(count)d places found. Choose one from the list.") % {"count": len(places)}
    return places, message, 200


def _has_the_search(request):
    """
    The search is on the pages of roadside help, which need a login, and in the admin.
    For anybody else this address would be a free way to the service in the name of the site.
    """
    user = request.user
    return user.is_authenticated and (
        is_on(MUTUAL_AID, request) or user.has_perm("wagtailadmin.access_admin")
    )


def _language_of_the_page(request):
    """The admin has more languages than the site, and no language in its addresses."""
    try:
        return get_supported_language_variant(request.POST.get("language", ""))
    except (LookupError, ValueError):
        return get_language()
