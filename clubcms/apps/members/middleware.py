"""Two-step verification in front of the two admins."""

from django.shortcuts import redirect
from django.urls import reverse

from apps.members import two_step

ADMINS = ("admin/", "django-admin/")
# What works before the login, or without it.
OPEN = tuple(
    admin + route
    for admin in ADMINS
    for route in ("login/", "logout/", "password_reset/", "jsi18n/", "sprite")
)
SET_UP = ("mfa_activate_totp", "mfa_add_webauthn")


class TwoStepMiddleware:
    """
    No page of the admins without the second step, however the session was opened: any
    login, an earlier session, a login added in future.

    After the middleware of allauth, whose functions need the request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        match = request.resolver_match
        if match.url_name in SET_UP:
            if request.user.is_authenticated and two_step.reason_against(request.user):
                return redirect("mfa_index")
        elif match.route.startswith(ADMINS) and not match.route.startswith(OPEN):
            return self._check(request)
        return None

    def _check(self, request):
        user = request.user
        if not user.is_authenticated or not two_step.has_staff_access(user):
            # The admins refuse them on their own.
            return None
        missing = two_step.redirect_to_missing_step(request, then=self._page(request))
        if missing is None and two_step.NEXT in request.session:
            del request.session[two_step.NEXT]
        return missing

    @staticmethod
    def _page(request):
        """The page to come back to. Not a part of one, which the admin loads by itself."""
        whole = request.headers.get("Sec-Fetch-Dest", "document") == "document"
        if request.method == "GET" and whole:
            return request.get_full_path()
        return reverse("wagtailadmin_home")
