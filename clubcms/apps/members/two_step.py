"""
Two-step verification: who needs it, and which sessions have passed it.

django-allauth (allauth.mfa) has the codes, the passkeys and most of the pages. Here are
the rules of the site, which TwoStepMiddleware and AccountAdapter apply.
"""

import logging
from datetime import date
from urllib.parse import urlencode

from allauth.account.adapter import get_adapter
from allauth.account.internal.flows.login import (
    get_authentication_records,
    record_authentication,
)
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.utils import is_mfa_enabled
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import override
from wagtail.log_actions import log

logger = logging.getLogger(__name__)

APP = Authenticator.Type.TOTP
PASSKEY = Authenticator.Type.WEBAUTHN
RECOVERY_CODES = Authenticator.Type.RECOVERY_CODES

# In the session: the page to open when nothing is missing any more.
NEXT = "two_step_next"

RESET_ACTION = "members.two_step_reset"


def required_from():
    """The day from which the staff need it. None: never."""
    value = settings.STAFF_TWO_STEP.strip().lower()
    if value == "optional":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        # "required", or a value with a mistake: a system check reports it.
        return date.min


def has_staff_access(user):
    return user.is_staff or user.has_perm("wagtailadmin.access_admin")


def is_shared_demo_account(user):
    """
    A demo member: many people know the password. The first to add a phone would lock
    out all the others.
    """
    return (
        settings.DEMO_SITE and user.username.startswith("demo_") and not user.is_superuser
    )


def may_be_required(user):
    """Whether the day in the setting concerns this person."""
    return (
        required_from() is not None
        and has_staff_access(user)
        and not is_shared_demo_account(user)
    )


def is_required(user):
    return may_be_required(user) and timezone.localdate() >= required_from()


def is_on(user):
    # Recovery codes do not count: they only stand in for the other two.
    return is_mfa_enabled(user, [APP, PASSKEY])


def reason_against(user):
    """Why this person cannot turn it on. Empty: they can."""
    if is_shared_demo_account(user):
        return _("This is a demonstration account that several people use, so it has no two-step verification.")
    # Otherwise a stranger could sign up with somebody else's address and lock its owner
    # out for good. Who has staff access was let in by an administrator.
    if (
        not has_staff_access(user)
        and EmailAddress.objects.filter(user=user, verified=False).exists()
    ):
        return _("First confirm your email address, with the link that we sent you.")
    return ""


def has_passed(request):
    """
    Whether this session gave the second step, with something the person still has: a
    phone removed from the account does not count any more.
    """
    used = [
        record.get("id")
        for record in get_authentication_records(request, request.user)
        if record["method"] == "mfa"
    ]
    return bool(used) and Authenticator.objects.filter(user=request.user, pk__in=used).exists()


def is_missing(request):
    """Whether a logged-in person still has to give the second step, or to set it up."""
    if is_on(request.user):
        return not has_passed(request)
    return is_required(request.user)


def redirect_to_missing_step(request, then):
    """
    Where a logged-in person goes before the pages of the staff, to come back to ``then``.
    None if nothing is missing.
    """
    if not is_missing(request):
        return None
    user = request.user
    if is_on(user):
        address = get_adapter().get_reauthentication_methods(user)[0]["url"]
        return redirect(f"{address}?{urlencode({'next': then})}")
    request.session[NEXT] = then
    return redirect("mfa_index")


def accept_new_method(request, method):
    """
    The person has just shown that the new app or passkey works: do not ask again.
    Not in a session that skipped the methods they already had.
    """
    others = Authenticator.objects.filter(user=method.user, type__in=[APP, PASSKEY])
    if has_passed(request) or not others.exclude(pk=method.pk).exists():
        _accept(request, method)


def accept_new_recovery_codes(request, codes):
    """Who logged in with a recovery code and then replaced the codes stays in."""
    records = get_authentication_records(request, codes.user)
    if any(record["method"] == "mfa" for record in records):
        _accept(request, codes)


def _accept(request, method):
    record_authentication(request, method.user, "mfa", id=method.pk, type=method.type)
    request.session.cycle_key()


def reset(user, by=None):
    """
    Remove the app, the passkeys and the recovery codes of a person who lost them.

    Returns whether the email that tells the person has left.
    """
    with transaction.atomic():
        Authenticator.objects.filter(user=user).delete()
        log(user, RESET_ACTION, user=by)
    return _tell_about_the_reset(user)


def _tell_about_the_reset(user):
    # Imported here: that module imports the pages, which import the models of this app.
    from apps.notifications.services import get_email_language
    from apps.website.models.settings import SiteSettings
    from wagtail.models import Site

    if not user.email:
        return False
    site = Site.objects.filter(is_default_site=True).first()
    club = SiteSettings.for_site(site).resolved_site_name if site else settings.WAGTAIL_SITE_NAME
    with override(get_email_language(user)):
        names = {"username": user.username, "site": club}
        subject = _("Two-step verification was reset on %(site)s") % names
        text = "\n\n".join(
            [
                _("An administrator of %(site)s has removed the second step at login from your account, %(username)s: app, passkeys and recovery codes.") % names,
                _("From now on the password is enough to log in, until you set up the second step again. If you work in the admin area, the site asks you to do it at the next login."),
                _("If you did not ask for this, change your password and tell the club."),
                settings.WAGTAILADMIN_BASE_URL.rstrip("/"),
            ]
        )
    try:
        send_mail(subject, text, settings.DEFAULT_FROM_EMAIL, [user.email])
    except Exception as error:
        # Without the text: a mail server can repeat the address in it.
        logger.error(
            "The email about the reset of two-step verification was not sent to user %s: %s",
            user.pk,
            type(error).__name__,
        )
        return False
    return True
