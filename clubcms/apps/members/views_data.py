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

from apps.members import deletion, export
from apps.members.models import DeletionRequest
from apps.members.two_step import is_shared_demo_account
from apps.website.models import SiteSettings

RATE_LIMITS = {
    # To make the file reads all the photos of the member.
    "download_data": "5/h/user",
    # Each one writes to the staff.
    "ask_deletion": "3/d/user",
}


def my_data(page, request):
    """The page with the two buttons."""
    if refusal := _refuse(page, request):
        return refusal
    context = {
        "deletion_request": DeletionRequest.objects.filter(user=request.user).first(),
        "is_for_staff": deletion.is_for_staff(request.user),
    }
    return _private(
        page.render(request, template="account/my_data.html", context_overrides=context)
    )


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


def ask_deletion(page, request):
    """Store the request for the staff. Nothing is deleted here."""
    if refusal := _refuse(page, request):
        return refusal
    here = page.url + page.reverse_subpage("my_data") + "#deletion"
    # The page of who works in the admin has no button.
    if request.method != "POST" or deletion.is_for_staff(request.user):
        return redirect(here)
    if not ratelimit.consume(
        request, app="members", action="ask_deletion", config=RATE_LIMITS
    ):
        messages.error(
            request, _("You asked several times today. Try again tomorrow, or write to the club.")
        )
        return redirect(here)
    deletion.ask(request.user)
    messages.success(
        request, _("The club has your request. Until somebody confirms it, you can take it back.")
    )
    return redirect(here)


def withdraw_deletion(page, request):
    """Without the password: it only keeps things as they are."""
    if response := page._login_required(request):
        return response
    if request.method == "POST" and deletion.withdraw(request.user):
        messages.success(request, _("You keep your account: the club will not delete it."))
    return redirect(page.url + page.reverse_subpage("profile") + "#data")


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
