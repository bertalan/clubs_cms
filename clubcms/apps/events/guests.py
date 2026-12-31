"""
The registration of a guest, who has no account to come back to.

It has a page of its own below the event. The address holds the number of the registration
with a signature, so nobody can write the one of somebody else. Who has the address can open
the page: it shows no personal data.
"""

from datetime import timedelta

from django.core import signing
from django.utils import timezone

from apps.events.models import EventRegistration
from apps.events.payment import start_bank_transfer

SIGNER = signing.Signer(salt="events.guest-registration")


def guest_url(registration, full=False):
    """The address of the page, "" if the event has none."""
    event = registration.event
    base = event.full_url if full else event.url
    args = [registration.pk, SIGNER.signature(registration.pk)]
    return base + event.reverse_subpage("guest_registration", args=args) if base else ""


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

    Cards and PayPal bring the person back to a page for members, so a guest has nothing to
    choose. The day before the event it is too late for a transfer.
    """
    from wagtail.models import Site

    from apps.website.models.settings import PaymentSettings

    if registration.user_id or not registration.awaits_payment:
        return
    if registration.event.original.start_date - timezone.now() < timedelta(days=1):
        return
    payment_settings = PaymentSettings.for_site(Site.objects.get(is_default_site=True))
    if payment_settings.bank_transfer_enabled:
        start_bank_transfer(registration, payment_settings)
