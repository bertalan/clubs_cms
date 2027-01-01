"""
Wagtail admin integration for the events app.

Registers EventRegistration via a Wagtail ModelViewSet with
list/filter/search capabilities for the Wagtail admin sidebar.
"""

import json

import django_filters
from django import forms
from django.core.validators import validate_email
from django.db import transaction
from django.shortcuts import redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format, number_format
from django.utils.functional import cached_property
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from wagtail.admin import messages
from wagtail.admin.filters import WagtailFilterSet
from wagtail.admin.forms import WagtailAdminModelForm
from wagtail.admin.panels import FieldPanel, TabbedInterface, ObjectList, Panel
from wagtail.admin.ui.tables import Column
from wagtail.admin.views import generic
from wagtail.admin.viewsets.model import ModelViewSet
from wagtail.admin.widgets import BooleanRadioSelect, Button
from wagtail.models import Page

from apps.core.http import with_filters
from apps.events import ledger
from apps.events.cancellations import after_change, cancel_registration
from apps.events.closing import is_same_time
from apps.events.models import EventRegistration
from apps.events.payment import close_open_checkout, tell_payment_arrived
from apps.events.utils import one_per_event, payment_state, person_of, seats_over_the_limit
from apps.events.views_export import (
    PAYMENTS_PERMISSION,
    PEOPLE_PERMISSION,
    PaymentsExportView,
    PeopleExportView,
)


# What the site itself changes, for example when a payment arrives. Each group stays whole:
# a status from the form with the ID of another payment would say something false.
SITE_FIELDS = [
    ["status", "closed_by_site_at"],
    [
        "payment_status",
        "payment_provider",
        "payment_amount",
        "paid_amount",
        "payment_reference",
        "payment_id",
        "payment_session_id",
        "payment_expires_at",
        "paid_on",
        "refunded_on",
    ],
]


def _as_text(registration, names):
    return {name: registration._meta.get_field(name).value_to_string(registration) for name in names}


# What staff write about a payment.
MONEY_FIELDS = {"payment_status", "payment_provider", "payment_amount"}
PAID_NOTHING = _(
    "The registration is paid, but with this amount the accountant finds no payment. Write how "
    "much the person has paid. If the place is for free, choose Free in Payment provider."
)

# What staff read when the payment that they write and the money in the book are not the same.
LESS_THAN_THE_PRICE = _(
    "The price is %(price)s €, but the site has %(amount)s € written down as received. If the "
    "rest has arrived too, set the payment to pending, save, and then set it to paid."
)
MORE_THAN_THE_PRICE = _(
    "The price is %(price)s €, but the site has %(amount)s € written down as received. If "
    "somebody wrote a wrong amount here, set the payment to pending, save, and then set it to "
    "paid. Money that came by card or PayPal stays until the club gives it back."
)
ONLY_THE_REST = _(
    "A part of the price had arrived before, so the site has written down only the rest: "
    "%(rest)s €."
)
TEST_IS_NO_MONEY = _(
    "The site has written down %(rest)s € as received: the payment made with the test keys does not "
    "count. If nobody has paid, set the payment to pending."
)
FOR_FREE = _(
    "The place is for free, so the site has written down no money. If the person has paid, choose "
    "how in Payment provider."
)
STILL_THERE = _(
    "The site still has %(amount)s € written down as received for this registration. Money that "
    "came by card or PayPal stays until the club gives it back: then set the payment to refunded."
)
NOTHING_TO_GIVE_BACK = _(
    "The site has no money written down for this registration, so it has written down no refund."
)
KEEPS_ITS_PROVIDER = _(
    "Money that came by card or PayPal keeps its provider and its ID. If the club gave it back "
    "and the person paid in another way, set the payment to refunded, save, and then set it to "
    "paid and choose the new way in Payment provider, or none for cash."
)
HAS_MONEY = _(
    "This registration cannot be deleted: the club has received %(amount)s € for it. You can cancel "
    "it in the field Status. If the club gives the money back, set the payment to refunded: then "
    "you can delete the registration."
)


class RegistrationForm(WagtailAdminModelForm):
    """Remembers what the page showed, to notice what the site writes while it is open."""

    seen = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            names = [name for group in SITE_FIELDS for name in group]
            self.initial["seen"] = json.dumps(_as_text(self.instance, names))
        for name in {"user", "passenger_member"} & self.fields.keys():
            self.fields[name].label_from_instance = self._label_of_member

    def _label_of_member(self, member):
        """Two members can have the same name, and the number of the card is of one only."""
        name = member.get_visible_name(viewer=self.for_user)
        if member.card_number:
            return f"{name} ({member.card_number})"
        day = date_format(timezone.localdate(member.date_joined), "SHORT_DATE_FORMAT")
        return _("%(name)s (no card, registered on %(day)s)") % {"name": name, "day": day}

    def clean(self):
        cleaned = super().clean()
        amount = cleaned.get("payment_amount")
        # An old one may be wrong: it must not stop who changes something else.
        touched = self.instance._state.adding or MONEY_FIELDS & set(self.changed_data)
        if (
            touched
            and cleaned.get("payment_status") == "paid"
            and cleaned.get("payment_provider") != "free"
            and amount is not None
            and amount <= 0
            and not self.instance.received_amount
        ):
            self.add_error("payment_amount", PAID_NOTHING)
        return cleaned

    def _clean_address(self, name):
        address = self.cleaned_data[name]
        # An old one may be wrong: it must not stop who changes something else.
        if address and name in self.changed_data:
            validate_email(address)
        return address

    def clean_email(self):
        return self._clean_address("email")

    def clean_passenger_email(self):
        return self._clean_address("passenger_email")

    def keep_what_the_site_wrote(self, stored):
        """Put back the groups that changed since the page was opened. Returns if any did."""
        try:
            seen = dict(json.loads(self.cleaned_data.get("seen") or "{}"))
        except (TypeError, ValueError):
            return False
        changed = False
        for group in SITE_FIELDS:
            if any(seen.get(name, now) != now for name, now in _as_text(stored, group).items()):
                changed = True
                for name in group:
                    setattr(self.instance, name, getattr(stored, name))
        return changed

    def write_down_the_payment(self, stored):
        """In the book of the money too. Returns what staff have added to it, or None."""
        self.forget_the_open_order(stored)
        self.write_down_the_day(stored.payment_status)
        return ledger.staff_changed(stored, self.instance)

    def forget_the_open_order(self, stored):
        """
        Staff mark as paid what arrived in another way, for example in cash.

        If the provider takes money for the order too, that is a second payment.
        """
        paid_by_hand = (
            stored.payment_status in ("pending", "expired")
            and self.instance.payment_status == "paid"
        )
        if paid_by_hand and self.instance.payment_session_id == stored.payment_session_id:
            self.instance.payment_session_id = ""

    def write_down_the_day(self, was):
        """Staff say that the money came, or went back: today, if they write no other day."""
        registration, status = self.instance, self.instance.payment_status
        if status in ("pending", "expired") and was in ("paid", "refunded"):
            # It was a mistake: the next payment has a day of its own.
            registration.paid_on = registration.refunded_on = None
        name = {"paid": "paid_on", "refunded": "refunded_on"}.get(status)
        if name and status != was and not getattr(registration, name):
            setattr(registration, name, timezone.localdate())

    def save(self, commit=True):
        if not self.instance._state.adding:
            return super().save(commit)
        self.write_down_the_day(was="")
        with transaction.atomic():
            registration = super().save(commit)
            if commit and registration.payment_status == "paid":
                ledger.paid_by_hand(registration)
        return registration


def events_to_choose():
    """The events that somebody registered for, latest first, and each only once."""
    from apps.website.models import EventDetailPage

    pages = EventDetailPage.objects.filter(pk__in=EventRegistration.objects.values("event"))
    return [
        (page.pk, f"{page.title}, {date_format(timezone.localtime(page.start_date))}")
        for page in one_per_event(pages.order_by("-start_date"), get_language())
    ]


class EventRegistrationFilterSet(WagtailFilterSet):
    event = django_filters.ChoiceFilter(
        label=_("Event"), choices=events_to_choose, method="filter_event"
    )
    overdue = django_filters.BooleanFilter(
        label=_("Overdue payment"),
        method="filter_overdue",
        widget=BooleanRadioSelect,
    )
    closed_by_site = django_filters.BooleanFilter(
        label=_("Cancelled by the site"),
        method="filter_closed_by_site",
        widget=BooleanRadioSelect,
    )

    test_payment = django_filters.BooleanFilter(
        label=_("Test payment"),
        method="filter_test_payment",
        widget=BooleanRadioSelect,
    )

    class Meta:
        model = EventRegistration
        fields = ["status", "payment_status", "payment_provider"]

    def filter_event(self, queryset, name, value):
        """Who registered from the page in another language is there too."""
        chosen = Page.objects.filter(pk=value).values("translation_key")
        return queryset.filter(event__translation_key__in=chosen)

    def filter_overdue(self, queryset, name, value):
        overdue = EventRegistration.objects.overdue()
        return queryset.filter(pk__in=overdue) if value else queryset.exclude(pk__in=overdue)

    def filter_closed_by_site(self, queryset, name, value):
        closed = EventRegistration.objects.closed_by_the_site()
        return queryset.filter(pk__in=closed) if value else queryset.exclude(pk__in=closed)

    def filter_test_payment(self, queryset, name, value):
        tests = EventRegistration.objects.paid_as_a_test()
        return queryset.filter(pk__in=tests) if value else queryset.exclude(pk__in=tests)


class StatusColumn(Column):
    """The status, and if it was the site that closed the registration."""

    cell_template_name = "events/admin/status_cell.html"


class PersonColumn(Column):
    """Who made the registration, also without an account."""

    cell_template_name = "events/admin/person_cell.html"

    def get_cell_context_data(self, instance, parent_context):
        context = super().get_cell_context_data(instance, parent_context)
        return {**context, "value": person_of(instance, parent_context["request"].user)}


class PeopleColumn(Column):
    """How many people, and the names of the guests."""

    cell_template_name = "events/admin/people_cell.html"


class AcceptedConditionsPanel(Panel):
    """Which conditions of sale the person accepted, and when. Nobody can change it."""

    class BoundPanel(Panel.BoundPanel):
        template_name = "events/admin/accepted_conditions.html"

        def is_shown(self):
            return self.instance.conditions_id is not None


class ReadOnlyPanel(FieldPanel):
    """For ``read_only``: nothing where there is no value, and not the word "None"."""

    def format_value_for_display(self, value):
        return "" if value is None else super().format_value_for_display(value)


class TestPaymentPanel(Panel):
    class BoundPanel(Panel.BoundPanel):
        template_name = "events/admin/test_payment.html"

        def is_shown(self):
            return self.instance.is_test_payment


def transfer_buttons(registration):
    """The way to the page of the decision, for views that change registrations."""
    if not (registration.awaits_transfer or registration.is_overdue):
        return []
    return [
        Button(
            _("Check the payment"),
            url=reverse("events_transfer_decision", args=[registration.pk]),
            icon_name="tick-inverse",
            priority=5,
        )
    ]


class RegistrationInspectView(generic.InspectView):
    def get_payment_status_display_value(self):
        return payment_state(self.object, self.object.is_test_payment)


class RegistrationIndexView(generic.IndexView):
    def get_base_queryset(self):
        return super().get_base_queryset().with_test_mark().select_related("event", "user")

    @cached_property
    def header_more_buttons(self):
        buttons = list(super().header_more_buttons)
        if self.request.user.has_perm(PEOPLE_PERMISSION):
            url = with_filters("eventregistrations:people", self.request)
            buttons.append(
                Button(
                    _("Export the people of an event"), url=url, icon_name="download", priority=90
                )
            )
        if self.request.user.has_perm(PAYMENTS_PERMISSION):
            url = reverse("eventregistrations:payments")
            buttons.append(
                Button(_("Export the payments"), url=url, icon_name="download", priority=91)
            )
        return buttons

    def get_list_more_buttons(self, instance):
        buttons = super().get_list_more_buttons(instance)
        if self.user_has_permission("change"):
            buttons = transfer_buttons(instance) + buttons
        return buttons


class RegistrationEditView(generic.EditView):
    @cached_property
    def header_more_buttons(self):
        return transfer_buttons(self.object) + super().header_more_buttons

    def form_valid(self, form):
        with transaction.atomic():
            # The form has already changed the object of the view.
            before = EventRegistration.objects.select_for_update().get(pk=self.object.pk)
            old_page = form.keep_what_the_site_wrote(before)
            if before.status != self.object.status:
                self.object.closed_by_site_at = None
            if not old_page and (
                before.payment_status != "pending" == self.object.payment_status
                and not self.object.chose_transfer
                and is_same_time(before.payment_expires_at, self.object.payment_expires_at)
            ):
                # The old deadline can be over. The hourly job gives new days and tells the person,
                # unless staff write at once that the payment is complete.
                self.object.payment_expires_at = None
            had = ledger.own_money_of(before)
            written = form.write_down_the_payment(before)
            response = super().form_valid(form)
            if before.stripe_page != self.object.stripe_page:
                close_open_checkout(before)
        if old_page:
            messages.warning(
                self.request,
                _(
                    "The status or the payment changed while this page was open. The new "
                    "values stay, and your other changes are saved. Open the registration "
                    "again to check it."
                ),
            )
        after = self.object
        after_change(before, after)
        if before.payment_status != "paid" == after.payment_status:
            tell_payment_arrived(after)
        if not old_page and set(form.changed_data) & set(SITE_FIELDS[1]):
            self._tell_about_the_money(before.payment_status, form, had, written)
        if after.holds_seats and not (before.holds_seats and before.seats >= after.seats):
            self._warn_if_too_many(after.event)
        return response

    def _tell_about_the_money(self, was, form, had, written):
        """
        Staff change what the site says about a payment. The money is what the book has: ``had``
        before, and ``written`` is what staff have added now.
        """
        after = self.object
        now = after.payment_status
        price, received = after.payment_amount, after.received_amount
        free = after.payment_provider == "free"
        texts = []
        by_card = after.payment_session_id and after.payment_provider in ledger.ONLINE
        if by_card and received and (
            form.cleaned_data["payment_provider"] != after.payment_provider
            or form.cleaned_data["payment_id"] not in ("", after.payment_id)
        ):
            texts.append(KEEPS_ITS_PROVIDER)
        if now == "paid" and not free and received != price:
            texts.append(LESS_THAN_THE_PRICE if received < price else MORE_THAN_THE_PRICE)
        elif now == "paid" != was and written and written < price:
            texts.append(ONLY_THE_REST)
        elif now == "paid" != was and free and price and not received:
            texts.append(FOR_FREE)
        elif now == "refunded" != was and had <= 0 and not received:
            texts.append(NOTHING_TO_GIVE_BACK)
        elif (now != "paid" or free) and received > 0:
            texts.append(STILL_THERE)
        values = {
            "amount": number_format(received, decimal_pos=2),
            "price": number_format(price, decimal_pos=2),
            "rest": number_format(written or 0, decimal_pos=2),
        }
        if written and ledger.has_a_test(after):
            texts.append(TEST_IS_NO_MONEY)
        for text in texts:
            messages.warning(self.request, text % values)

    def _warn_if_too_many(self, event):
        over = seats_over_the_limit(event)
        if over:
            messages.warning(
                self.request,
                _("Now the event has more people than places: %(people)s people, %(places)s places.")
                % over,
            )


class RegistrationDeleteView(generic.DeleteView):
    def get(self, request, *args, **kwargs):
        return self._stays() or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        return self._stays() or super().post(request, *args, **kwargs)

    def _stays(self):
        """With real money: afterwards nobody could decide about it or write down a refund."""
        money = ledger.real_money_of(self.object)
        if money <= 0:
            return None
        messages.error(self.request, HAS_MONEY % {"amount": number_format(money, decimal_pos=2)})
        if self.user_has_permission("change"):
            return redirect("eventregistrations:edit", self.object.pk)
        return redirect("eventregistrations:index")

    @property
    def confirmation_message(self):
        message = super().confirmation_message
        if (
            self.object.status == "cancelled"
            or self.object.event.original.start_date <= timezone.now()
        ):
            return message
        return "{} {}".format(
            message, _("The person gets a message and the places go to the waiting list.")
        )

    def delete_action(self):
        cancel_registration(self.object.pk)
        self.object.refresh_from_db()
        super().delete_action()


class EventRegistrationViewSet(ModelViewSet):
    """
    Wagtail ModelViewSet for managing EventRegistration instances.

    Provides list, inspect, and edit views within the Wagtail admin.
    """

    model = EventRegistration
    index_view_class = RegistrationIndexView
    edit_view_class = RegistrationEditView
    inspect_view_class = RegistrationInspectView
    delete_view_class = RegistrationDeleteView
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
        PersonColumn("user", label=_("Name"), sort_key="user"),
        PeopleColumn("seats", label=_("People")),
        StatusColumn(
            "status", label=_("Status"), accessor="get_status_display", sort_key="status"
        ),
        Column(
            "payment_status",
            label=_("Payment status"),
            accessor=lambda registration: payment_state(registration, registration.was_a_test),
            sort_key="payment_status",
        ),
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
        FieldPanel(
            "status",
            help_text=_(
                "If you cancel the registration, the person gets a message and the "
                "places go to the waiting list."
            ),
        ),
        FieldPanel("guests"),
        FieldPanel("guest_names"),
        FieldPanel("notes"),
    ]

    payment_panels = [
        TestPaymentPanel(),
        FieldPanel("payment_status"),
        FieldPanel("payment_provider"),
        FieldPanel(
            "payment_amount",
            help_text=_(
                "For all the people of the registration, in euro. For a place for free write 0, "
                "and choose Free in Payment provider."
            ),
        ),
        ReadOnlyPanel("paid_amount", read_only=True),
        FieldPanel("paid_on"),
        FieldPanel("refunded_on"),
        FieldPanel("payment_reference"),
        FieldPanel("payment_id"),
        FieldPanel("payment_session_id"),
        FieldPanel(
            "payment_expires_at",
            help_text=_(
                "Until when the person can pay. After that the site cancels the registration by "
                "itself, or asks you to decide: for a bank transfer, for a registration that you "
                "have confirmed, and if it is not certain that the person knew it and could pay. "
                "To give more time, write a later day: the site tells the person."
            ),
        ),
        ReadOnlyPanel("closed_by_site_at", read_only=True),
        AcceptedConditionsPanel(heading=_("Accepted conditions of sale")),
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
        FieldPanel("passenger_emergency_contact"),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(registration_panels, heading=_("Registration")),
            ObjectList(payment_panels, heading=_("Payment")),
            ObjectList(guest_panels, heading=_("Guest info")),
            ObjectList(passenger_panels, heading=_("Passenger")),
        ],
        base_form_class=RegistrationForm,
    )

    def get_urlpatterns(self):
        people = self.construct_view(PeopleExportView, index_view=self.index_view)
        payments = self.construct_view(PaymentsExportView, index_view=self.index_view)
        return [
            *super().get_urlpatterns(),
            path("people/", people, name="people"),
            path("payments/", payments, name="payments"),
        ]


event_registration_viewset = EventRegistrationViewSet("eventregistrations")
