"""
Wagtail hooks for the Mutual Aid admin interface.

Registers AidRequest under a "Mutual Aid" menu group in the Wagtail sidebar.
"""

from django.utils.translation import gettext_lazy as _

from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet, SnippetViewSetGroup

from apps.mutual_aid.models import AidRequest
from apps.website.functions import MUTUAL_AID, FunctionMenuMixin


class AidRequestViewSet(SnippetViewSet):
    """Admin interface for aid requests."""

    model = AidRequest
    icon = "help"
    menu_label = _("Aid Requests")
    menu_order = 100
    add_to_admin_menu = False
    list_display = [
        "requester_name",
        "helper",
        "area",
        "issue_type",
        "urgency",
        "status",
        "emails",
        "created_at",
    ]
    list_filter = ["status", "emails", "urgency", "issue_type"]
    search_fields = ["requester_name", "description"]


class MutualAidViewSetGroup(FunctionMenuMixin, SnippetViewSetGroup):
    """Groups mutual aid admin panels under a single menu item."""

    function = MUTUAL_AID
    items = (AidRequestViewSet,)
    menu_label = _("Mutual Aid")
    menu_icon = "help"
    menu_order = 750


register_snippet(MutualAidViewSetGroup)
