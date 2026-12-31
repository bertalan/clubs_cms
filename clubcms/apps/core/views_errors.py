"""The page for an error of the site. The one for a wrong address is only a template, 404.html."""

from django.utils import translation
from django.utils.translation import get_language_from_request
from django.views import defaults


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
