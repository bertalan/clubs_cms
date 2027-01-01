"""
"Your data" in the members area: the routes are in MembersAreaPage.

The site asks for the password again before the page opens, as it does before a change to
the login: a computer left open must not be enough to take the data of a person away.
"""

from allauth.account.internal.flows.reauthentication import (
    raise_if_reauthentication_required,
)
from allauth.core.internal import ratelimit
from django.contrib import messages
from django.http import FileResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _

from apps.members import export
from apps.members.two_step import is_shared_demo_account
from apps.website.models import SiteSettings

# To make the file reads all the photos of the member.
RATE_LIMITS = {"download_data": "5/h/user"}


def my_data(page, request):
    """The page with the button."""
    if refusal := _refuse(page, request):
        return refusal
    return _private(page.render(request, template="account/my_data.html"))


def download_data(page, request):
    """The file. Only a POST: a link in an email must not start the work."""
    if refusal := _refuse(page, request):
        return refusal
    here = page.url + page.reverse_subpage("my_data")
    if request.method != "POST":
        return redirect(here)
    if not ratelimit.consume(
        request, app="members", action="download_data", config=RATE_LIMITS
    ):
        messages.error(
            request,
            _("You downloaded your data several times in a short time. Try again in an hour."),
        )
        return redirect(here)
    site_name = SiteSettings.for_request(request).resolved_site_name
    return _private(
        FileResponse(
            export.write_zip(request.user, site_name),
            as_attachment=True,
            filename=f"my-data-{timezone.localdate().isoformat()}.zip",
            content_type="application/zip",
        )
    )


def _refuse(page, request):
    """
    Where a request goes that cannot continue, or None. If only the password is missing,
    allauth asks for it and then repeats the request.
    """
    if response := page._login_required(request):
        return response
    if is_shared_demo_account(request.user):
        messages.info(
            request,
            _("This is a demonstration account that several people use: its data cannot be downloaded or deleted."),
        )
        return redirect(page.url + page.reverse_subpage("profile"))
    raise_if_reauthentication_required(request, app="account")
    return None


def _private(response):
    """No copy in the browser, or in a proxy on the way."""
    patch_cache_control(response, private=True, no_store=True)
    return response
