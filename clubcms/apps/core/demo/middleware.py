"""What a demo site does with the requests of its visitors. Other sites do not load it."""

from django.conf import settings
from django.core.exceptions import MiddlewareNotUsed
from django.db import transaction
from django.shortcuts import render

from apps.core.demo import reload, uploads, views

SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")


class DemoSiteMiddleware:
    """
    While a reload works, nobody can write: the answer comes at once and says so. The
    files have the limits of ``uploads``.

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
        if request.content_type != "multipart/form-data":
            return None
        try:
            with transaction.atomic():
                return view(request, *args, **kwargs)
        except uploads.UploadRefused as refusal:
            uploads.current_visit().take_back()
            return self._refuse(request, refusal)

    def process_exception(self, request, exception):
        for error in (exception, exception.__cause__):
            if isinstance(error, uploads.UploadRefused):
                return self._refuse(request, error)
        return None

    def _refuse(self, request, refusal):
        context = {"reasons": refusal.messages}
        return render(request, "core/demo_refused.html", context, status=413)
