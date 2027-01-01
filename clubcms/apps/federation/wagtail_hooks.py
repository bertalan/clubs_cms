"""
Wagtail hooks for the Federation admin interface.

Registers FederatedClub and ExternalEvent admin panels under
a "Federation" menu group in the Wagtail sidebar.
"""

from django.contrib.auth import get_user_model
from django.urls import path, reverse
from django.utils.translation import gettext_lazy as _

from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.admin.panels import FieldPanel, HelpPanel, MultiFieldPanel
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.permissions import register_permission_policy
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet, SnippetViewSetGroup

from apps.core.admin_guides import GuidePanel
from apps.core.admin_words import ReadOnlyPanel, YesNoColumn
from apps.core.secret_field import end_of
from apps.federation import views_admin
from apps.federation.admin_guides import FEDERATED_CLUB_GUIDE
from apps.federation.models import ExternalEvent, FederatedClub
from apps.website.functions import FEDERATION, FunctionMenuMixin, is_on


class _PartnerToolsPanel(HelpPanel):
    """HelpPanel whose template knows whether the club is already saved.

    ``instance.pk`` is not enough: the UUID primary key is set before the
    first save.
    """

    class BoundPanel(HelpPanel.BoundPanel):
        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            context["saved"] = self.instance is not None and not self.instance._state.adding
            return context


class InboundCredentialPanel(_PartnerToolsPanel):
    """The access credential we issued: copy the key, or replace key and secret."""

    def __init__(self, **kwargs):
        kwargs.setdefault("template", "admin/federation/inbound_credential_panel.html")
        super().__init__(**kwargs)

    class BoundPanel(_PartnerToolsPanel.BoundPanel):
        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            context["secret_end"] = end_of(self.instance.inbound_secret)
            return context


class ConnectionTestPanel(_PartnerToolsPanel):
    """"Test connection" button under the partner's credential."""

    def __init__(self, **kwargs):
        kwargs.setdefault("template", "admin/federation/connection_test_panel.html")
        super().__init__(**kwargs)


class FederatedClubViewSet(SnippetViewSet):
    """Admin interface for managing partner clubs."""

    model = FederatedClub
    # A copy would have the partner's key without its secret.
    copy_view_enabled = False
    edit_template_name = "admin/federation/federatedclub_edit.html"
    icon = "globe"
    menu_label = _("Partner Clubs")
    menu_order = 100
    add_to_admin_menu = False
    list_display = [
        "name",
        "short_code",
        "city",
        "base_url",
        YesNoColumn(FederatedClub, "is_active"),
        YesNoColumn(FederatedClub, "is_approved"),
        YesNoColumn(FederatedClub, "share_our_events"),
        "last_sync",
    ]
    list_filter = ["is_active", "is_approved", "share_our_events"]
    search_fields = ["name", "short_code", "city"]

    panels = [
        GuidePanel(FEDERATED_CLUB_GUIDE),
        MultiFieldPanel(
            [
                FieldPanel("name"),
                FieldPanel("short_code"),
                FieldPanel("base_url"),
                FieldPanel("city"),
                FieldPanel("description"),
                FieldPanel("logo_url"),
            ],
            heading=_("Partner club"),
        ),
        MultiFieldPanel(
            [InboundCredentialPanel()],
            heading=_("Access we grant to this partner"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("outbound_key"),
                FieldPanel("outbound_secret"),
                ConnectionTestPanel(),
            ],
            heading=_("Access this partner grants us"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("is_approved"),
                FieldPanel("is_active"),
                FieldPanel("share_our_events"),
                FieldPanel("share_our_helpers"),
                FieldPanel("auto_import"),
            ],
            heading=_("Status and exchange"),
        ),
        MultiFieldPanel(
            [
                ReadOnlyPanel("last_sync", read_only=True),
                ReadOnlyPanel("last_error", read_only=True),
                ReadOnlyPanel("created_at", read_only=True),
                ReadOnlyPanel("created_by", read_only=True),
            ],
            heading=_("Filled in by the system"),
        ),
    ]


class ImportedEventPermissionPolicy(ModelPermissionPolicy):
    """External events arrive only through the partner sync: no manual add."""

    def user_has_permission(self, user, action):
        if action == "add":
            return False
        return super().user_has_permission(user, action)

    def users_with_any_permission(self, actions):
        actions = [action for action in actions if action != "add"]
        if not actions:
            return get_user_model().objects.none()
        return super().users_with_any_permission(actions)


register_permission_policy(
    ExternalEvent, ImportedEventPermissionPolicy(ExternalEvent), exact_class=True
)


class ExternalEventViewSet(SnippetViewSet):
    """Admin interface for viewing imported external events."""

    model = ExternalEvent
    icon = "calendar"
    menu_label = _("External Events")
    menu_order = 200
    add_to_admin_menu = False
    list_display = [
        "event_name",
        "source_club",
        "start_date",
        "event_status",
        YesNoColumn(ExternalEvent, "is_approved"),
        YesNoColumn(ExternalEvent, "is_hidden"),
    ]
    list_filter = ["source_club", "is_approved", "is_hidden", "event_status"]
    search_fields = ["event_name", "location_name"]

    panels = [
        MultiFieldPanel(
            [
                FieldPanel("is_approved"),
                FieldPanel("is_hidden"),
            ],
            heading=_("Decided by our club"),
        ),
        MultiFieldPanel(
            [
                ReadOnlyPanel(name, read_only=True)
                for name in (
                    "source_club",
                    "event_name",
                    "event_status",
                    "start_date",
                    "end_date",
                    "location_name",
                    "location_address",
                    "location_lat",
                    "location_lon",
                    "description",
                    "image_url",
                    "detail_url",
                    "external_id",
                )
            ],
            heading=_("Imported from the partner"),
        ),
        MultiFieldPanel(
            [
                ReadOnlyPanel("fetched_at", read_only=True),
                ReadOnlyPanel("updated_at", read_only=True),
            ],
            heading=_("Filled in by the system"),
        ),
    ]


class FederationViewSetGroup(FunctionMenuMixin, SnippetViewSetGroup):
    """Groups federation admin panels under a single menu item."""

    function = FEDERATION
    items = (FederatedClubViewSet, ExternalEventViewSet)
    menu_label = _("Federation")
    menu_icon = "globe"
    menu_order = 700


register_snippet(FederationViewSetGroup)


@hooks.register("register_admin_urls")
def register_federation_admin_urls():
    return [
        path(
            "federation/regenerate-access/<uuid:pk>/",
            views_admin.regenerate_inbound,
            name="federation_regenerate_inbound",
        ),
        path(
            "federation/test-connection/<uuid:pk>/",
            views_admin.test_connection,
            name="federation_test_connection",
        ),
        path(
            "reports/partner-interest/",
            views_admin.PartnerInterestView.as_view(),
            name="federation_interest_report",
        ),
    ]


class PartnerInterestMenuItem(MenuItem):
    def is_shown(self, request):
        return is_on(FEDERATION, request) and any(
            request.user.has_perm(permission) for permission in views_admin.READ_INTEREST
        )


@hooks.register("register_reports_menu_item")
def register_partner_interest_menu_item():
    return PartnerInterestMenuItem(
        views_admin.PartnerInterestView.page_title,
        reverse("federation_interest_report"),
        icon_name="globe",
        order=1100,
    )


@hooks.register("after_create_snippet")
def after_new_partner_club(request, instance):
    if not isinstance(instance, FederatedClub):
        return None
    if instance.created_by_id is None:
        instance.created_by = request.user
        instance.save(update_fields=["created_by"])
    return views_admin.show_new_credential(request, instance)
