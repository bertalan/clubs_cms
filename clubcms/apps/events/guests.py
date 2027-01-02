"""
The registration of a guest, who has no account to come back to.

It has a page of its own below the event. The address holds the number of the registration
with a signature, so nobody can write the one of somebody else. Who has the address can open
the page, pay and cancel: it shows no personal data. Stripe and PayPal get the address too, to
send the person back.
"""

from django.core import signing
from django.utils.translation import override

from apps.core.languages import address_in
from apps.events.models import EventRegistration
from apps.events.payment import (
    open_checkout,
    payment_settings_of,
    resume_bank_transfer,
    start_bank_transfer,
    ways_to_pay,
)
from apps.events.signals import send_registration_email

SIGNER = signing.Signer(salt="events.guest-registration")


def guest_url(registration, full=False, page="guest_registration"):
    """The address of the page, "" if the event has none."""
    event = registration.event
    base = address_in(registration.guest_language, event) if full else event.url
    args = [registration.pk, SIGNER.signature(registration.pk)]
    return base + event.reverse_subpage(page, args=args) if base else ""


def registration_of(pk, signature, event):
    """The guest registration of this address, in any language of the event, or None."""
    try:
        SIGNER.unsign(f"{pk}{SIGNER.sep}{signature}")
    except signing.BadSignature:
        return None
    return EventRegistration.objects.of_event(event).filter(pk=pk, user=None).first()


def offer_transfer(registration):
    """
    Give a guest the reference and the deadline of a bank transfer.

    Only if there is no other way to pay, so nothing to choose on the page.
    """
    if registration.user_id or not registration.awaits_payment:
        return
    payment_settings = payment_settings_of(registration.event)
    if payment_settings.available_providers == ["bank_transfer"]:
        start_bank_transfer(registration, payment_settings)


def start_payment(provider, registration, payment_settings, request):
    """
    The address where a guest goes on with what was chosen, "" if it does not work now.

    The caller has checked that the address of the page is signed.
    """
    providers, _too_late = ways_to_pay(registration, payment_settings)
    if provider not in providers:
        return ""
    if provider != "bank_transfer":
        return open_checkout(provider, registration, payment_settings, request)

    is_new = not registration.payment_reference
    if not resume_bank_transfer(registration) and not start_bank_transfer(
        registration, payment_settings
    ):
        return ""
    if is_new:  # The email at the registration did not have the reference.
        with override(registration.guest_language):
            send_registration_email(registration)
    return guest_url(registration)
