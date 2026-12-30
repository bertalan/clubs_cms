"""
Wagtail admin integration for the events app.

Registers EventRegistration via a Wagtail ModelViewSet with
list/filter/search capabilities for the Wagtail admin sidebar.
"""

import django_filters
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from wagtail.admin.filters import WagtailFilterSet
from wagtail.admin.panels import FieldPanel, TabbedInterface, ObjectList
from wagtail.admin.ui.tables import Column
from wagtail.admin.views import generic
from wagtail.admin.viewsets.model import ModelViewSet
from wagtail.admin.widgets import BooleanRadioSelect, Button

from apps.events.models import EventRegistration


class EventRegistrationFilterSet(WagtailFilterSet):
    overdue = django_filters.BooleanFilter(
        label=_("Overdue bank transfer"),
        method="filter_overdue",
        widget=BooleanRadioSelect,
    )

    class Meta:
        model = EventRegistration
        fields = ["status", "payment_status", "payment_provider"]

    def filter_overdue(self, queryset, name, value):
        overdue = EventRegistration.objects.overdue()
        return queryset.filter(pk__in=overdue) if value else queryset.exclude(pk__in=overdue)


def transfer_buttons(registration):
    """The way to the page of the decision, for views that change registrations."""
    if not (registration.awaits_transfer or registration.is_overdue):
        return []
    return [
        Button(
            _("Check the bank transfer"),
            url=reverse("events_transfer_decision", args=[registration.pk]),
            icon_name="tick-inverse",
            priority=5,
        )
    ]


class RegistrationIndexView(generic.IndexView):
    def get_list_more_buttons(self, instance):
        buttons = super().get_list_more_buttons(instance)
        if self.user_has_permission("change"):
            buttons = transfer_buttons(instance) + buttons
        return buttons


class RegistrationEditView(generic.EditView):
    @cached_property
    def header_more_buttons(self):
        return transfer_buttons(self.object) + super().header_more_buttons


class EventRegistrationViewSet(ModelViewSet):
    """
    Wagtail ModelViewSet for managing EventRegistration instances.

    Provides list, inspect, and edit views within the Wagtail admin.
    """

    model = EventRegistration
    index_view_class = RegistrationIndexView
    edit_view_class = RegistrationEditView
    filterset_class = EventRegistrationFilterSet
    icon = "calendar"
    menu_label = _("Registrations")
    menu_order = 250
    add_to_admin_menu = True
    inspect_view_enabled = True
    list_per_page = 30
    exclude_form_fields = []

    list_display = [
        "event",
        "user",
        Column("seats", label=_("People")),
        "status",
        "payment_status",
        "payment_provider",
        "registered_at",
    ]
    search_fields = [
        "user__username",
        "user__email",
        "user__first_name",
        "email",
        "first_name",
        "last_name",
        "payment_reference",
    ]
    ordering = ["-registered_at"]

    registration_panels = [
        FieldPanel("event"),
        FieldPanel("user"),
        FieldPanel("status"),
        FieldPanel("guests"),
        FieldPanel("guest_names"),
        FieldPanel("notes"),
    ]

    payment_panels = [
        FieldPanel("payment_status"),
        FieldPanel("payment_provider"),
        FieldPanel("payment_amount"),
        FieldPanel("payment_reference"),
        FieldPanel("payment_id"),
        FieldPanel("payment_session_id"),
        FieldPanel("payment_expires_at"),
    ]

    guest_panels = [
        FieldPanel("first_name"),
        FieldPanel("last_name"),
        FieldPanel("email"),
    ]

    passenger_panels = [
        FieldPanel("has_passenger"),
        FieldPanel("passenger_is_member"),
        FieldPanel("passenger_member"),
        FieldPanel("passenger_first_name"),
        FieldPanel("passenger_last_name"),
        FieldPanel("passenger_email"),
        FieldPanel("passenger_phone"),
        FieldPanel("passenger_fiscal_code"),
        FieldPanel("passenger_birth_date"),
        FieldPanel("passenger_emergency_contact"),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(registration_panels, heading=_("Registration")),
            ObjectList(payment_panels, heading=_("Payment")),
            ObjectList(guest_panels, heading=_("Guest info")),
            ObjectList(passenger_panels, heading=_("Passenger")),
        ]
    )


event_registration_viewset = EventRegistrationViewSet("eventregistrations")
