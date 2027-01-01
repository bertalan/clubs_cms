"""Admin pages where staff decide about overdue payments and about payments to check."""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View
from wagtail.admin.auth import permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from apps.events import ledger
from apps.events.closing import note_for_staff
from apps.events.models import EventRegistration, LatePayment
from apps.events.payment import answer_doubt, ask_paypal_again, decide
from apps.events.staff import PERMISSION
from apps.events.transfers import cancel_overdue_registration, mark_payment_received
from apps.events.utils import person_of


@method_decorator(permission_required(PERMISSION), name="dispatch")
class TransferDecisionView(WagtailAdminTemplateMixin, View):
    """Mark a payment as received, or cancel the registration if it is overdue."""

    template_name = "events/admin/transfer_decision.html"
    page_title = gettext_lazy("Check the payment")
    header_icon = "calendar"

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get(self, request, pk):
        registration = get_object_or_404(
            EventRegistration.objects.select_related("event", "user"), pk=pk
        )
        return self.render_to_response(
            self.get_context_data(
                registration=registration,
                person=person_of(registration, request.user),
                why=note_for_staff(registration) if registration.is_overdue else "",
                index_url=self.index_url,
                part=ledger.real_money_of(registration),
                rest=ledger.rest_of(registration) if registration.chose_transfer else None,
            )
        )

    def post(self, request, pk):
        get_object_or_404(EventRegistration, pk=pk)
        decision = request.POST.get("decision")

        if "rest" in request.POST:
            decision, done = "received", self.rest_received(pk, request.POST["rest"])
        else:
            done = decision == "received" and mark_payment_received(pk)
        if done:
            messages.success(request, _("The registration is now paid."))
        elif decision == "cancel" and cancel_overdue_registration(pk):
            messages.success(request, _("The registration is cancelled."))
        else:
            messages.warning(
                request, _("Nothing changed: check the registration again.")
            )
            return redirect("events_transfer_decision", pk)
        return redirect(self.index_url)

    def rest_received(self, pk, rest):
        """The amount that the button said: it can be another one by now."""
        try:
            return mark_payment_received(pk, rest=Decimal(rest))
        except InvalidOperation:
            return False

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

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get(self, request):
        payments = LatePayment.objects.waiting().select_related("registration__user")
        for payment in payments:
            if payment.registration:
                payment.person = person_of(payment.registration, request.user)
                payment.can_get_a_place = (
                    payment.reason in ("no_place", "cancelled")
                    and not payment.registration.holds_seats
                )
        return self.render_to_response(
            self.get_context_data(
                payments=payments,
                in_doubt=any(payment.reason == "unverified" for payment in payments),
                closed=EventRegistration.objects.closed_by_the_site().count(),
            )
        )

    def post(self, request):
        pk = request.POST.get("payment", "")
        decision = request.POST.get("decision")
        if pk.isdigit() and decision == "ask":
            self.ask_again(request, pk)
        elif pk.isdigit() and self.save(pk, decision):
            messages.success(request, _("Your decision is saved."))
        else:
            self.too_late(request)
        return redirect("events_late_payments")

    def save(self, pk, decision):
        if decision in ("arrived", "not_arrived"):
            return answer_doubt(pk, arrived=decision == "arrived")
        return decide(pk, decision)

    def too_late(self, request):
        messages.warning(
            request,
            _(
                "Nothing changed: somebody else has already decided about this payment, or "
                "PayPal has answered."
            ),
        )

    def ask_again(self, request, pk):
        late = LatePayment.objects.waiting().filter(pk=pk, reason="unverified").first()
        outcome = ask_paypal_again(late) if late else "closed"
        if outcome == "paid":
            messages.success(request, _("PayPal confirms it: the payment has arrived."))
        elif outcome == "unpaid":
            messages.success(
                request,
                _("PayPal took no money for this order. The person can choose again how to pay."),
            )
        elif outcome == "closed":
            self.too_late(request)
        else:
            messages.warning(
                request,
                _(
                    "PayPal still gives no clear answer. Try again later, or look for the "
                    "payment on its site."
                ),
            )
