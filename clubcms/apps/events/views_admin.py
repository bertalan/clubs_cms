"""Admin page where staff decide about a bank transfer."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View
from wagtail.admin.auth import permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from apps.events.models import EventRegistration
from apps.events.transfers import cancel_overdue_registration, mark_transfer_received


@method_decorator(permission_required("events.change_eventregistration"), name="dispatch")
class TransferDecisionView(WagtailAdminTemplateMixin, View):
    """Mark a bank transfer as received, or cancel the registration if it is overdue."""

    template_name = "events/admin/transfer_decision.html"
    page_title = gettext_lazy("Check the bank transfer")
    header_icon = "calendar"

    def get(self, request, pk):
        registration = get_object_or_404(
            EventRegistration.objects.select_related("event", "user"), pk=pk
        )
        user = registration.user
        if user:
            person = user.get_visible_name(viewer=request.user)
        else:
            person = f"{registration.first_name} {registration.last_name}".strip()
        return self.render_to_response(
            self.get_context_data(
                registration=registration,
                person=person or registration.email,
                index_url=self.index_url,
            )
        )

    def post(self, request, pk):
        get_object_or_404(EventRegistration, pk=pk)
        decision = request.POST.get("decision")

        if decision == "received" and mark_transfer_received(pk):
            messages.success(request, _("The registration is now paid."))
        elif decision == "cancel" and cancel_overdue_registration(pk):
            messages.success(
                request,
                _("The registration is cancelled and its places are free."),
            )
        else:
            messages.warning(
                request, _("Nothing changed: check the registration again.")
            )
            return redirect("events_transfer_decision", pk)
        return redirect(self.index_url)

    @property
    def index_url(self):
        return reverse("eventregistrations:index") + "?overdue=true"
