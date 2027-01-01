"""
The pages that say no.

All but the last use error.html, which has the look of the site. A script that reads JSON
gets the same answer as {"error": text}.
"""

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import translation
from django.utils.translation import get_language_from_request
from django.utils.translation import gettext as _
from django.views import csrf, defaults
from django.views.decorators.csrf import requires_csrf_token

from apps.core.exceptions import AccessDenied


@requires_csrf_token
def permission_denied(request, exception):
    if isinstance(exception, AccessDenied):
        reason, refusal = str(exception), exception.refusal
    else:
        reason, refusal = _("You do not have permission to open this page."), None
    return _answer(request, 403, _("Access denied"), reason, refusal=refusal)


def csrf_failure(request, reason=""):
    """A form without its token. ``reason`` is technical: Django writes it in the log too."""
    if settings.DEBUG:
        return csrf.csrf_failure(request, reason)
    return _answer(
        request,
        403,
        _("The form was not sent"),
        _(
            "The page was open too long, or your browser does not accept cookies from "
            "this site."
        ),
        _(
            "Go back, reload the page and send the form again. If it happens again, "
            "allow cookies for this site."
        ),
    )


@requires_csrf_token
def page_not_found(request, exception):
    return _answer(
        request,
        404,
        _("Page not found"),
        _("The address may be wrong, or the page may have been moved or deleted."),
    )


def not_valid(request, reason):
    """
    For a view that cannot use what it received.

    Not the handler of Django for a 400, which also answers to a host that the site does
    not know: there a page of the site cannot be drawn.
    """
    return _answer(request, 400, _("The form was not sent"), reason)


def too_many_requests(request):
    """For allauth, which looks for ``handler429`` next to the ones of Django."""
    return _answer(
        request,
        429,
        _("Too many requests"),
        _("You tried too many times in a short time. Wait a few minutes, then try again."),
    )


def _answer(request, status, title, *texts, refusal=None):
    if _reads_json(request):
        return JsonResponse({"error": " ".join(texts)}, status=status)
    context = {
        "error_title": title,
        "error_texts": texts,
        "error_status": status,
        "refusal": refusal,
    }
    return render(request, "error.html", context, status=status)


def _reads_json(request):
    if (
        request.content_type == "application/json"
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    ):
        return True
    try:
        preferred = request.get_preferred_type(["text/html", "application/json"])
    except Exception:  # a header that Django cannot read: ValueError, but not only
        return False
    return preferred == "application/json"


def server_error(request):
    """
    500.html in the language of the visitor, without the database.

    The language comes from the request: the error can be older than the middleware that
    sets it. When that fails too, the page is in English and reads no catalog.
    """
    try:
        with translation.override(get_language_from_request(request, check_path=True)):
            return defaults.server_error(request)
    except Exception:
        with translation.override(None):
            return defaults.server_error(request)
