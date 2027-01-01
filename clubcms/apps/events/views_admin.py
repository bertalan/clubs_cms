"""Admin pages where staff decide about overdue payments and about payments to check."""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View
from wagtail.admin.auth import permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import answer_doubt, ask_paypal_again
from apps.events.staff import PERMISSION
from apps.events.transfers import cancel_overdue_registration, mark_payment_received


def person_of(registration, viewer):
    if registration.user:
        return registration.user.get_visible_name(viewer=viewer)
    guest = f"{registration.first_name} {registration.last_name}".strip()
    return guest or registration.email


@method_decorator(permission_required(PERMISSION), name="dispatch")
class TransferDecisionView(WagtailAdminTemplateMixin, View):
    """Mark a payment as received, or cancel the registration if it is overdue."""

    template_name = "events/admin/transfer_decision.html"
    page_title = gettext_lazy("Check the payment")
    header_icon = "calendar"

    def get(self, request, pk):
        registration = get_object_or_404(
            EventRegistration.objects.select_related("event", "user"), pk=pk
        )
        return self.render_to_response(
            self.get_context_data(
                registration=registration,
                person=person_of(registration, request.user),
                index_url=self.index_url,
            )
        )

    def post(self, request, pk):
        get_object_or_404(EventRegistration, pk=pk)
        decision = request.POST.get("decision")

        if decision == "received" and mark_payment_received(pk):
            messages.success(request, _("The registration is now paid."))
        elif decision == "cancel" and cancel_overdue_registration(pk):
            messages.success(request, _("The registration is cancelled."))
        else:
            messages.warning(
                request, _("Nothing changed: check the registration again.")
            )
            return redirect("events_transfer_decision", pk)
        return redirect(self.index_url)

    @property
    def index_url(self):
        return reverse("eventregistrations:index") + "?overdue=true"


@method_decorator(permission_required(PERMISSION), name="dispatch")
class LatePaymentsView(WagtailAdminTemplateMixin, View):
    """
    The payments without a place, or that PayPal did not confirm.

    Staff refund them at the provider and say it here. About a payment in doubt they ask
    PayPal again, or look on its site and say if it has arrived.
    """

    template_name = "events/admin/late_payments.html"
    page_title = gettext_lazy("Payments to check")
    header_icon = "warning"

    def get(self, request):
        payments = LatePayment.objects.waiting().select_related("registration__user")
        for payment in payments:
            if payment.registration:
                payment.person = person_of(payment.registration, request.user)
        return self.render_to_response(
            self.get_context_data(
                payments=payments,
                in_doubt=any(payment.reason == "unverified" for payment in payments),
            )
        )

    def post(self, request):
        pk = request.POST.get("payment", "")
        decision = request.POST.get("decision")
        if pk.isdigit() and decision == "ask":
            self.ask_again(request, pk)
        elif pk.isdigit() and decision in ("arrived", "not_arrived"):
            if answer_doubt(pk, arrived=decision == "arrived"):
                messages.success(request, _("Your decision is saved."))
            else:
                messages.warning(request, _("Nothing changed: check the payment again."))
        elif pk.isdigit() and decide(pk, decision):
            messages.success(request, _("Your decision is saved."))
        else:
            messages.warning(request, _("Nothing changed: check the payment again."))
        return redirect("events_late_payments")

    def ask_again(self, request, pk):
        late = LatePayment.objects.waiting().filter(pk=pk, reason="unverified").first()
        outcome = ask_paypal_again(late) if late else "unknown"
        if outcome == "paid":
            messages.success(request, _("PayPal confirms it: the payment has arrived."))
        elif outcome == "unpaid":
            messages.success(
                request,
                _("PayPal took no money for this order. The person can choose again how to pay."),
            )
        else:
            messages.warning(
                request,
                _(
                    "PayPal still gives no clear answer. Try again later, or look for the "
                    "payment on its site."
                ),
            )


def decide(pk, decision):
    """About money that has arrived. Returns False if somebody else has already decided."""
    if decision not in ("refunded", "kept"):
        return False
    with transaction.atomic():
        payment = LatePayment.objects.waiting().select_for_update().filter(pk=pk).first()
        if payment is None or payment.reason == "unverified":
            return False
        payment.decision = decision
        payment.decided_at = timezone.now()
        payment.save(update_fields=["decision", "decided_at"])
        if decision == "refunded":
            registrations = EventRegistration.objects.filter(pk=payment.registration_id)
            if payment.reason != "cancelled":
                # Not if the registration was paid with another payment.
                registrations = registrations.filter(
                    payment_session_id=payment.session_id, payment_id=payment.payment_id
                )
            registrations.update(payment_status="refunded")
    return True
