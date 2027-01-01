"""
Admin-only helpers for the partner club edit page.

- show_new_credential: the only page with the secret we issued, right after the site
  creates it. Then the database holds it encrypted, and no page sends it again.
- regenerate_inbound: replaces the access credential we issued to the
  partner; the old one stops working at once.
- test_connection: request to the partner's events endpoint, signed with
  the credential the partner issued us, with an explanation of the most
  common failures.
- PartnerInterestView: how many members of the partners are interested in our events.
"""

import json
import urllib.error
import urllib.request

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.decorators import method_decorator
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView
from wagtail.admin.auth import any_permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from apps.events.staff import PERMISSION as MANAGE_REGISTRATIONS
from apps.federation.interest import numbers_received
from apps.federation.models import FederatedClub
from apps.federation.sync.tasks import build_events_request
from apps.mutual_aid.areas import MIN_MEMBERS
from apps.website.functions import FEDERATION, is_on

TEST_TIMEOUT = 10  # seconds

# Who prepares the events, and who manages the partners
READ_INTEREST = (MANAGE_REGISTRATIONS, "federation.change_federatedclub")


@method_decorator(any_permission_required(*READ_INTEREST), name="dispatch")
class PartnerInterestView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "admin/federation/interest.html"
    page_title = gettext_lazy("Interest of the partner clubs")
    header_icon = "globe"

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        if not is_on(FEDERATION, self.request):
            raise Http404
        return super().get_context_data(rows=numbers_received(), minimum=MIN_MEMBERS, **kwargs)


def _edit_url(club):
    return reverse("wagtailsnippets_federation_federatedclub:edit", args=[club.pk])


class NewCredentialView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "admin/federation/new_credential.html"
    page_title = gettext_lazy("New access key and secret")
    header_icon = "globe"

    def get_breadcrumbs_items(self):
        club = self.kwargs["club"]
        return [
            *self.breadcrumbs_items,
            {
                "url": reverse("wagtailsnippets_federation_federatedclub:list"),
                "label": capfirst(FederatedClub._meta.verbose_name_plural),
            },
            {"url": _edit_url(club), "label": str(club)},
            {"url": "", "label": self.page_title},
        ]

    def get_context_data(self, **kwargs):
        return super().get_context_data(edit_url=_edit_url(kwargs["club"]), **kwargs)

    def post(self, request, *args, **kwargs):
        return self.get(request, *args, **kwargs)


def show_new_credential(request, club):
    """The answer to the form that created the credential, not an address of its own."""
    response = NewCredentialView.as_view()(request, club=club)
    add_never_cache_headers(response)
    return response


@require_POST
@staff_member_required
def regenerate_inbound(request, pk):
    if not request.user.has_perm("federation.change_federatedclub"):
        raise PermissionDenied
    club = get_object_or_404(FederatedClub, pk=pk)
    club.regenerate_inbound_credential()
    messages.success(
        request,
        _(
            "New access key and secret created for %(club)s. The old ones no "
            "longer work: send the new values to the partner's administrator."
        )
        % {"club": club.name},
    )
    return show_new_credential(request, club)


def _connection_error_message(club, exc):
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 401:
            return _(
                "The partner answered 401 (not authenticated). Check that you "
                "pasted exactly the access key and secret the partner issued to "
                "us, and that the partner has marked our club as approved and "
                "active on its site."
            )
        if exc.code == 403:
            return _(
                "The partner answered 403: it recognised us but does not share "
                "its events with us. Ask them to tick \"Share our events\" in "
                "the record for our club."
            )
        if exc.code == 404:
            return _(
                "The partner answered 404. Check the site address (root only, no "
                "path) and that federation is enabled on the partner site."
            )
        if exc.code == 429:
            return _("The partner answered 429: too many requests. Try again in an hour.")
        return _("The partner answered with HTTP error %(code)s.") % {"code": exc.code}
    if isinstance(exc, OSError):  # URLError, timeouts, TLS errors
        return _("Could not reach %(url)s: %(reason)s. Check the address.") % {
            "url": club.base_url,
            "reason": getattr(exc, "reason", exc),
        }
    return _(
        "The partner answered, but not with federation data. Check that the "
        "address points to a ClubCMS site."
    )


@require_POST
@staff_member_required
def test_connection(request, pk):
    if not request.user.has_perm("federation.change_federatedclub"):
        raise PermissionDenied
    club = get_object_or_404(FederatedClub, pk=pk)
    edit_url = _edit_url(club)

    if not is_on(FEDERATION, request):
        messages.error(
            request,
            _("The exchange with other clubs is switched off in the site settings."),
        )
        return redirect(edit_url)

    if not club.has_outbound_credential:
        messages.error(
            request,
            _(
                "Paste the access key and secret the partner issued to us, "
                "save, then test again."
            ),
        )
        return redirect(edit_url)

    req = build_events_request(club, timezone.now().date().isoformat())
    try:
        with urllib.request.urlopen(req, timeout=TEST_TIMEOUT) as response:
            data = json.loads(response.read().decode("utf-8"))
        if "events" not in data:
            raise ValueError("no events key")
    except (OSError, ValueError) as exc:
        messages.error(request, _connection_error_message(club, exc))
        return redirect(edit_url)

    messages.success(
        request,
        _("Connection OK: %(club)s answered and shares %(count)d upcoming events.")
        % {"club": club.name, "count": len(data.get("events", []))},
    )
    return redirect(edit_url)
