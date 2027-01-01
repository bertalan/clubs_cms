"""
The files that staff download from the list of the registrations: the people of an event, for
the day, and the payments of a period, for the accountant.

They hold the personal data of many people. Each needs a permission of its own besides the one
to see the list, and the site writes down who made it and when.
"""

from django import forms
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.text import capfirst, slugify
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.log_actions import log

from apps.core.backups.forms import LinkedField
from apps.core.history import log_about_the_site
from apps.core.http import with_filters
from apps.core.spreadsheets import download
from apps.events import accounts
from apps.events.models import EventRegistration
from apps.events.utils import payment_state, person_of

PEOPLE_PERMISSION = "events.export_eventregistration"
PEOPLE_ACTION = "events.export_people"
PAYMENTS_PERMISSION = "events.export_payments"
PAYMENTS_ACTION = "events.export_payments"


class RegistrationsFileView(WagtailAdminTemplateMixin, TemplateView):
    """GET says what the file holds, POST makes it."""

    header_icon = "download"
    permission = None
    #: The view of the list, as the viewset makes it.
    index_view = None

    def dispatch(self, request, *args, **kwargs):
        self.list = self.index_view.view_class(**self.index_view.view_initkwargs)
        self.list.setup(request)
        if not (
            request.user.has_perm(self.permission)
            and self.list.user_has_any_permission(self.list.any_permission_required)
        ):
            return redirect("wagtailadmin_home")
        return super().dispatch(request, *args, **kwargs)

    @property
    def list_url(self):
        return reverse("eventregistrations:index")

    def get_breadcrumbs_items(self):
        name = capfirst(EventRegistration._meta.verbose_name_plural)
        return [
            *self.breadcrumbs_items,
            {"url": self.list_url, "label": name},
            {"url": "", "label": self.page_title},
        ]

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "list_url": self.list_url}

    def name_of(self, registration):
        return person_of(registration, self.request.user)


class PeopleExportView(RegistrationsFileView):
    """
    Who comes to an event, for the day. The address has the filters of the list.

    Nothing that the admin does not show already to who sees the list, and no contacts.
    """

    template_name = "events/admin/export_people.html"
    page_title = gettext_lazy("Export the people of an event")
    permission = PEOPLE_PERMISSION

    @property
    def list_url(self):
        return with_filters("eventregistrations:index", self.request)

    @cached_property
    def event(self):
        """The one chosen in the filters of the list, or None."""
        from apps.website.models import EventDetailPage

        filters = self.list.filters
        chosen = filters.form.cleaned_data.get("event") if filters.is_valid() else None
        return EventDetailPage.objects.filter(pk=chosen).first() if chosen else None

    def get_context_data(self, **kwargs):
        registrations = self.list.get_queryset()
        return {
            **super().get_context_data(**kwargs),
            "event": self.event,
            "total": registrations.count() if self.event else 0,
            "columns": people_headings(),
        }

    def post(self, request, *args, **kwargs):
        if not self.event:
            return self.get(request, *args, **kwargs)
        registrations = list(
            self.list.get_queryset().select_related("user", "passenger_member")
        )
        day = timezone.localdate(self.event.start_date)
        response = download(
            f"{slugify(self.event.title) or 'event'}-{day}",
            _("Registrations"),
            people_headings(),
            [self._row(registration) for registration in registrations],
        )
        log(
            self.event,
            PEOPLE_ACTION,
            user=request.user,
            data={"registrations": len(registrations)},
        )
        return response

    def _row(self, registration):
        return [
            self.name_of(registration),
            str(registration.get_status_display()),
            registration.seats,
            registration.guest_names,
            self._passenger(registration),
            payment_state(registration, registration.was_a_test),
            registration.payment_amount,
            registration.notes,
        ]

    def _passenger(self, registration):
        if not registration.has_passenger:
            return ""
        if registration.passenger_member:
            return registration.passenger_member.get_visible_name(viewer=self.request.user)
        first, last = registration.passenger_first_name, registration.passenger_last_name
        return f"{first} {last}".strip() or _("Yes")


def people_headings():
    def name_of(field):
        return capfirst(str(EventRegistration._meta.get_field(field).verbose_name))

    return [
        _("Name"),
        name_of("status"),
        _("People"),
        name_of("guest_names"),
        _("Passenger"),
        name_of("payment_status"),
        name_of("payment_amount"),
        name_of("notes"),
    ]


class PeriodForm(forms.Form):
    bound_field_class = LinkedField

    first = forms.DateField(
        label=gettext_lazy("From"),
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    last = forms.DateField(
        label=gettext_lazy("To"),
        help_text=gettext_lazy("This day is in the file too."),
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )

    def clean(self):
        values = super().clean()
        if values.get("first") and values.get("last") and values["last"] < values["first"]:
            self.add_error("last", _("The last day must not be before the first one."))
        return values


class PaymentsExportView(RegistrationsFileView):
    """
    The payments with the test keys are not in the file, and the page says how many they are in
    the chosen days. Who has not read it for these days reads it before the file comes.
    """

    template_name = "events/admin/export_payments.html"
    page_title = gettext_lazy("Export the payments")
    permission = PAYMENTS_PERMISSION

    def get_context_data(self, **kwargs):
        today = timezone.localdate()
        days = {"first": today.replace(month=1, day=1), "last": today}
        form = kwargs.setdefault("form", PeriodForm(initial=days))
        if form.is_bound:
            days = form.cleaned_data if form.is_valid() else None
        left_out = accounts.tests_between(**days) if days else 0
        return {
            **super().get_context_data(**kwargs),
            "columns": [str(name) for name in accounts.COLUMNS],
            "days": days,
            "left_out": left_out,
            "told": self._told(days, left_out) if left_out else "",
        }

    def _told(self, days, left_out):
        """What the page has said, for the next click: these days and this number."""
        return f"{days['first']}/{days['last']}/{left_out}"

    def post(self, request, *args, **kwargs):
        form = PeriodForm(request.POST)
        movements = []
        if form.is_valid():
            days = form.cleaned_data
            movements = accounts.movements_between(days["first"], days["last"])
        if not movements:
            return self.render_to_response(
                self.get_context_data(form=form, nothing=form.is_valid())
            )
        left_out = accounts.tests_between(**days)
        if left_out and request.POST.get("left_out") != self._told(days, left_out):
            return self.render_to_response(self.get_context_data(form=form, not_yet=True))
        response = download(
            f"payments-{days['first']}-{days['last']}",
            _("Payments"),
            [str(name) for name in accounts.COLUMNS],
            accounts.rows_for_the_file(movements),
        )
        # Last, so that the log has only the files that were made.
        log_about_the_site(
            PAYMENTS_ACTION,
            user=request.user,
            data={
                "payments": len(movements),
                "first": days["first"].isoformat(),
                "last": days["last"].isoformat(),
            },
        )
        return response
