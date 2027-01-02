"""The pages that only a demo site has. On any other site they do not exist."""

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import Http404
from django.shortcuts import redirect, render, resolve_url
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.demo import automatic
from apps.members.models import ClubUser


def _only_on_a_demo(view):
    @wraps(view)
    def check(request):
        if not settings.DEMO_SITE:
            raise Http404
        return view(request)

    return check


def _demo_member():
    """
    A member that a load of the demo made, or None.

    Never somebody who can enter the admin, also when the site has other people with
    these names: no staff, no superuser, no group and no permission.
    """
    from apps.core.demo.data_en import DATA

    return (
        ClubUser.objects.filter(
            username__in=[row["username"] for row in DATA["members"]],
            membership_expiry__gte=timezone.localdate(),
            is_active=True,
            is_staff=False,
            is_superuser=False,
            groups=None,
            user_permissions=None,
        )
        .order_by("pk")
        .first()
    )


@_only_on_a_demo
@require_POST
def enter(request):
    """Log a visitor in as a demo member, without a password and without registration."""
    target = request.POST.get("next", "")
    # "#top" or "page/" would count from this address, where there is no page.
    is_whole = target.startswith(("/", "http://", "https://"))
    if not is_whole or not url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        target = resolve_url(settings.LOGIN_REDIRECT_URL)
    if request.user.is_authenticated:
        return redirect(target)
    member = _demo_member()
    if member is None:
        messages.error(request, _("The demo members are not there now. Try again in some minutes."))
        return redirect("account_login")
    login(request, member, backend="django.contrib.auth.backends.ModelBackend")
    return redirect(target)


@_only_on_a_demo
def privacy(request):
    """What the site records, for how long, and whom to ask. Only what the code does."""
    contact = settings.DEMO_CONTACT
    try:
        validate_email(contact)
        is_email = True
    except ValidationError:  # an address of the web, or a name
        is_email = False
    context = {"contact": contact, "contact_is_email": is_email, **automatic.countdown()}
    return render(request, "core/demo_privacy.html", context)


# Pages of allauth that make an account, or that change the password and the email of one.
# The visitors share the demo members: nobody can take one away from the others.
CLOSED = {
    "account_signup",
    "account_email",
    "account_change_password",
    "account_set_password",
    "account_reset_password",
    "account_reset_password_done",
    "account_reset_password_from_key",
    "account_reset_password_from_key_done",
    "socialaccount_signup",
    "socialaccount_connections",
}


def closed(request):
    return render(request, "core/demo_closed.html", status=403)
