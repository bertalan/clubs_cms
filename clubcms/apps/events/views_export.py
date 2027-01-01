"""
The files that staff download from the list of the registrations: the payments of a period.

They hold the personal data of many people. Each needs a permission of its own besides the one
to see the list, and the site writes down who made it and when.
"""

from django import forms
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.log_actions import log

from apps.core.backups.forms import LinkedField
from apps.core.spreadsheets import download
from apps.events import accounts
from apps.events.models import EventRegistration
from apps.events.views_admin import person_of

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
    template_name = "events/admin/export_payments.html"
    page_title = gettext_lazy("Export the payments")
    permission = PAYMENTS_PERMISSION

    def get_context_data(self, **kwargs):
        today = timezone.localdate()
        kwargs.setdefault(
            "form", PeriodForm(initial={"first": today.replace(month=1, day=1), "last": today})
        )
        return {
            **super().get_context_data(**kwargs),
            "columns": [str(name) for name in accounts.COLUMNS],
        }

    def post(self, request, *args, **kwargs):
        form = PeriodForm(request.POST)
        rows = []
        if form.is_valid():
            days = form.cleaned_data
            rows = accounts.payments_between(days["first"], days["last"], self.name_of)
        if not rows:
            return self.render_to_response(
                self.get_context_data(form=form, nothing=form.is_valid())
            )
        response = download(
            f"payments-{days['first']}-{days['last']}",
            _("Payments"),
            [str(name) for name in accounts.COLUMNS],
            rows,
        )
        # Last, so that the log has only the files that were made.
        log(
            request.user,
            PAYMENTS_ACTION,
            user=request.user,
            data={
                "payments": len(rows),
                "first": days["first"].isoformat(),
                "last": days["last"].isoformat(),
            },
        )
        return response
