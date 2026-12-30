"""
Wagtail hooks for the events app.

Registers the EventRegistration ModelViewSet with the Wagtail admin
and adds PricingTier as an InlinePanel on EventDetailPage.
"""

from django.urls import path
from wagtail import hooks
from wagtail.admin.ui.components import Component

from apps.events.admin import event_registration_viewset
from apps.events.models import EventRegistration, LatePayment
from apps.events.staff import PERMISSION
from apps.events.views_admin import LatePaymentsView, TransferDecisionView


@hooks.register("register_admin_viewset")
def register_event_registration_viewset():
    return event_registration_viewset


@hooks.register("register_admin_urls")
def register_transfer_decision_url():
    return [
        path(
            "events/registrations/<int:pk>/transfer/",
            TransferDecisionView.as_view(),
            name="events_transfer_decision",
        ),
        path(
            "events/late-payments/",
            LatePaymentsView.as_view(),
            name="events_late_payments",
        ),
    ]


class DecisionsPanel(Component):
    """How many decisions wait, for those who can take them."""

    template_name = "events/admin/decisions_panel.html"
    order = 30

    def get_context_data(self, parent_context):
        if not parent_context["request"].user.has_perm(PERMISSION):
            return {}
        return {
            "transfers": EventRegistration.objects.overdue().count(),
            "payments": LatePayment.objects.waiting().count(),
        }


@hooks.register("construct_homepage_panels")
def add_decisions(request, panels):
    panels.append(DecisionsPanel())


@hooks.register("construct_page_action_menu")
def add_pricing_tiers_panel(menu_items, request, context):
    """
    Hook placeholder for PricingTier InlinePanel.

    The actual InlinePanel("pricing_tiers", ...) should be added
    to EventDetailPage.content_panels in the website app's page
    model definition:

        InlinePanel("pricing_tiers", label="Pricing Tiers"),

    This hook is kept as documentation / registration point.
    """
    pass
