"""
Why someone cannot send contributions or photos, or see who can help on the road.

The pages that show the reason and the routes that refuse ask here, so they always agree.
"""

import functools
from dataclasses import dataclass

from django.contrib.auth.views import redirect_to_login
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.exceptions import AccessDenied


@dataclass(frozen=True)
class Refusal:
    text: str
    # What to do about it: names of links, see templatetags/access_tags.py.
    ways_out: tuple[str, ...]
    # For who can add the same thing in the admin.
    admin_url: str = ""
    admin_label: str = ""


def _problem(user):
    """A sentence about the account and the ways out. None for an active member."""
    if not user.is_authenticated:
        return _("If you are a member, log in."), ("login", "join")
    return {
        "": None,
        "none": (_("Your account has no membership."), ("join",)),
        "expired": (
            _("Your membership expired on %(day)s.")
            % {"day": date_format(user.membership_expiry) if user.membership_expiry else ""},
            ("renew",),
        ),
        "suspended": (
            _("Your card is suspended: to use it again, contact the club."),
            ("contact",),
        ),
        "terminated": (
            _("Your card is no longer valid: you need a new membership."),
            ("join",),
        ),
    }[user.membership_problem]


def why_no_contributions(user, **admin):
    """The ``Refusal``, or None for who can send. ``admin`` has its fields about the admin."""
    if problem := _problem(user):
        sentence, ways_out = problem
        rule = _("Only members with an active membership can send contributions.")
        return Refusal(f"{rule} {sentence}", ways_out, **admin)
    return None


def members_only(user, rule):
    """The same for anything that every active membership includes. ``rule`` is its sentence."""
    if problem := _problem(user):
        sentence, ways_out = problem
        return Refusal(f"{rule} {sentence}", ways_out)
    return None


def why_no_photos(user, **admin):
    """The same for the photos of the gallery, which not every membership includes."""
    if problem := _problem(user):
        sentence, ways_out = problem
        rule = _("Only members with an active membership can send photos.")
        return Refusal(f"{rule} {sentence}", ways_out, **admin)
    if not user.can_upload:
        text = _("Your membership does not include gallery upload privileges.")
        return Refusal(text, ("plans",), **admin)
    return None


def why_no_helpers(user):
    """The same for the map of who can help on the road."""
    if problem := _problem(user):
        sentence, ways_out = problem
        rule = _("Only members with an active membership can see who can help near you.")
        return Refusal(f"{rule} {sentence}", ways_out)
    return None


def senders_only(view):
    """
    For the routes of a page where members send something. The page has ``refusal_for(user)``.

    A visitor goes to the login, the others read the reason in the page of the 403.
    """

    @functools.wraps(view)
    def checked(page, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if refusal := page.refusal_for(request.user):
            raise AccessDenied(refusal.text, refusal=refusal)
        return view(page, request, *args, **kwargs)

    return checked
