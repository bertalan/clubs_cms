"""What a demo site does with the requests of its visitors. Other sites do not load it."""

from allauth.core.internal import ratelimit
from django.conf import settings
from django.core.exceptions import MiddlewareNotUsed
from django.db import transaction
from django.shortcuts import render
from django.utils.formats import number_format
from django.utils.translation import gettext as _

from apps.core.demo import reload, uploads, views

SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")

# Forms sent from one address. A club that tries the demo together has one address.
RATE_LIMITS = {"demo_forms": "300/10m/ip"}

# Characters of one form, with all its fields.
TEXT_MAX = 100_000


class DemoSiteMiddleware:
    """
    While a reload works, nobody can write: the answer comes at once and says so. The
    files have the limits of ``uploads``. The texts have a limit too, and so has the
    number of forms: a visitor cannot fill the disk between two reloads.

    Without the first a form waits for the end of the reload, and then what it wrote about is
    gone. A few of them stop every process of the web server. Reading goes on as before.
    """

    def __init__(self, get_response):
        if not settings.DEMO_SITE:
            raise MiddlewareNotUsed
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in SAFE_METHODS and reload.is_running():
            response = render(request, "core/demo_busy.html", status=503)
            response["Retry-After"] = "60"
            return response
        with uploads.visit(request):
            return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        """
        Nobody can take a shared member away from the others: see ``views.CLOSED``.

        A form with files is saved whole, or not at all. Its fields already show the
        limits: only two files that arrive together can still find no room here.
        """
        if request.resolver_match.url_name in views.CLOSED and not request.user.is_superuser:
            return views.closed(request)
        if request.method not in SAFE_METHODS and not request.user.is_superuser:
            if _text_size(request) > TEXT_MAX:
                limit = number_format(TEXT_MAX, force_grouping=True)
                reason = _("This text is too long. The limit is %(limit)s characters.")
                return self._refuse(request, [reason % {"limit": limit}])
            if not ratelimit.consume(
                request, app="core", action="demo_forms", config=RATE_LIMITS
            ):
                reason = _("You sent many forms in a short time. Wait ten minutes.")
                return self._refuse(request, [reason], status=429)
        if request.content_type != "multipart/form-data":
            return None
        try:
            with transaction.atomic():
                return view(request, *args, **kwargs)
        except uploads.UploadRefused as refusal:
            uploads.current_visit().take_back()
            return self._refuse(request, refusal.messages)

    def process_exception(self, request, exception):
        for error in (exception, exception.__cause__):
            if isinstance(error, uploads.UploadRefused):
                return self._refuse(request, error.messages)
        return None

    def _refuse(self, request, reasons, status=413):
        return render(request, "core/demo_refused.html", {"reasons": reasons}, status=status)


def _text_size(request):
    if request.content_type != "multipart/form-data":
        return len(request.body)
    return sum(len(text) for name, texts in request.POST.lists() for text in texts)
