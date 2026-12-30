"""What a demo site does with the requests of its visitors. Other sites do not load it."""

from django.conf import settings
from django.core.exceptions import MiddlewareNotUsed
from django.shortcuts import render

from apps.core.demo import reload

SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")


class DemoSiteMiddleware:
    """
    While a reload works, nobody can write: the answer comes at once and says so.

    Without it a form waits for the end of the reload, and then what it wrote about is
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
        return self.get_response(request)
