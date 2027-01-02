"""
Wagtail hooks for the events app.

Registers the EventRegistration ModelViewSet with the Wagtail admin
and adds PricingTier as an InlinePanel on EventDetailPage.
"""

from datetime import date, timedelta

from django.shortcuts import redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from wagtail import hooks
from wagtail.admin import messages
from wagtail.admin.ui.components import Component
from wagtail.admin.utils import get_valid_next_url_from_request
from wagtail.log_actions import LogFormatter
from wagtail.models import Page, Site

from apps.events import ledger, views_export
from apps.events.admin import event_registration_viewset
from apps.events.closing import open_failures
from apps.events.conditions import are_missing
from apps.events.deletion import warning_before_deleting
from apps.events.models import EventRegistration, LatePayment
from apps.events.staff import PERMISSION
from apps.events.views_admin import LatePaymentsView, TransferDecisionView
from apps.website.models import PaymentSettings, SaleConditionsPage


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


@hooks.register("register_log_actions")
def register_export_log(actions):
    @actions.register_action(views_export.PEOPLE_ACTION)
    class PeopleExportFormatter(LogFormatter):
        label = _("Export the people of an event")

        def format_message(self, log_entry):
            total = log_entry.data["registrations"]
            return ngettext(
                "Exported the people of the event: %(total)s registration",
                "Exported the people of the event: %(total)s registrations",
                total,
            ) % {"total": total}

    @actions.register_action(views_export.PAYMENTS_ACTION)
    class PaymentsExportFormatter(LogFormatter):
        label = _("Export the payments")

        def format_message(self, log_entry):
            total = log_entry.data["payments"]
            return ngettext(
                "Exported the payments. First day: %(first)s. Last day: %(last)s. %(total)s payment",
                "Exported the payments. First day: %(first)s. Last day: %(last)s. %(total)s payments",
                total,
            ) % {
                "total": total,
                **{
                    name: date_format(date.fromisoformat(log_entry.data[name]))
                    for name in ("first", "last")
                },
            }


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
            "closed": EventRegistration.objects.closed_by_the_site()
            .filter(closed_by_site_at__gt=timezone.now() - timedelta(days=7))
            .count(),
        }


class MissingConditionsPanel(Component):
    """
    Nobody can register for the events with a price until the club has written them.

    For who can write the page, and for who manages the registrations.
    """

    template_name = "events/admin/missing_conditions.html"
    order = 40

    def get_context_data(self, parent_context):
        request = parent_context["request"]
        site = Site.find_for_request(request)
        home = site.root_page if site else None
        can_write = home and home.permissions_for_user(request.user).can_add_subpage()
        if not (can_write or request.user.has_perm(PERMISSION)) or not are_missing():
            return {}

        draft = SaleConditionsPage.objects.first()
        if draft and draft.permissions_for_user(request.user).can_edit():
            url = reverse("wagtailadmin_pages:edit", args=[draft.pk])
        elif can_write and not draft:
            url = reverse(
                "wagtailadmin_pages:add", args=["website", "saleconditionspage", home.pk]
            )
        else:
            url = ""
        return {"missing": True, "url": url}


class MissingWebhookPanel(Component):
    """People pay by card and Stripe cannot tell the site. For who can change the settings."""

    template_name = "events/admin/missing_webhook.html"
    order = 50

    def get_context_data(self, parent_context):
        if not parent_context["request"].user.has_perm("website.change_paymentsettings"):
            return {}
        for payment_settings in PaymentSettings.objects.all():
            if payment_settings.stripe_enabled and not payment_settings.stripe_webhook_secret:
                args = ["website", "paymentsettings", payment_settings.site_id]
                return {"url": reverse("wagtailsettings:edit", args=args)}
        return {}


class BrokenPaymentsPanel(Component):
    """
    Nobody can pay with a provider, for example because of a wrong key.

    For who manages the registrations, and for who can change the settings.
    """

    template_name = "events/admin/broken_payments.html"
    order = 45

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        can_change = user.has_perm("website.change_paymentsettings")
        if not (can_change or user.has_perm(PERMISSION)):
            return {}
        first = {}  # of each provider of each site
        for payment_settings in PaymentSettings.objects.all():
            for failure in open_failures(payment_settings).order_by("failed_at"):
                first.setdefault((failure.site_id, failure.provider), failure)
        return {
            "failures": [
                {
                    "provider": failure.get_provider_display(),
                    "since": date_format(timezone.localtime(failure.failed_at), "DATETIME_FORMAT"),
                    "url": reverse(
                        "wagtailsettings:edit",
                        args=["website", "paymentsettings", failure.site_id],
                    )
                    if can_change
                    else "",
                }
                for failure in first.values()
            ]
        }


@hooks.register("before_delete_page")
def keep_event_with_money(request, page):
    if answer := _keep_events_with_money(request, [page]):
        return answer
    # Above the question. For a list of pages it is in confirm_bulk_delete.html.
    if request.method == "GET" and (warning := warning_before_deleting([page])):
        messages.warning(request, warning)


@hooks.register("before_bulk_action")
def keep_events_with_money(request, action_type, objects, action):
    if action_type == "delete" and issubclass(action.model, Page):
        return _keep_events_with_money(request, objects)


def _keep_events_with_money(request, pages):
    """The registrations go with the page: nobody could decide about the money or write a refund."""
    events = [page.title for page in ledger.events_with_money(pages)]
    if not events:
        return None
    message = ngettext(
        "The event %(events)s cannot be deleted: the club has received money for its registrations. "
        "If the event does not take place, cancel them and give the money back: when their payments "
        "are set to refunded, you can delete the page. To take the page off the site, unpublish it.",
        "These events cannot be deleted: %(events)s. The club has received money for their "
        "registrations. If an event does not take place, cancel them and give the money back: when "
        "their payments are set to refunded, you can delete the page. To take a page off the site, "
        "unpublish it.",
        len(events),
    )
    messages.error(request, message % {"events": ", ".join(events)})
    back = get_valid_next_url_from_request(request)
    return redirect(back or reverse("wagtailadmin_explore", args=[pages[0].get_parent().pk]))


@hooks.register("construct_homepage_panels")
def add_decisions(request, panels):
    panels += [
        DecisionsPanel(),
        MissingConditionsPanel(),
        BrokenPaymentsPanel(),
        MissingWebhookPanel(),
    ]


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
