"""
Signals for the members app.

Post-save signal on ClubUser:
- Auto-generates card_number when membership_date is set and card_number is empty.

Signals of allauth about two-step verification: a session that gives the second step
gets a new key, and does not have to give it again.
"""

from allauth.mfa.signals import (
    authenticator_added,
    authenticator_reset,
    authenticator_used,
)
from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender="members.ClubUser")
def handle_clubuser_post_save(sender, instance, created, **kwargs):
    """
    Auto-generate the card number after save.

    Generates a card_number if membership_date is set but card_number is
    empty, in the year of that date.

    Uses update() to avoid triggering recursive post_save signals.
    """
    from apps.members.utils import generate_card_number

    if instance.membership_date and not instance.card_number:
        # Update the instance in memory too, so callers see the new number.
        instance.card_number = generate_card_number(
            instance.membership_date.year
        )
        sender.objects.filter(pk=instance.pk).update(
            card_number=instance.card_number
        )


@receiver(authenticator_added)
def handle_authenticator_added(sender, request, authenticator, **kwargs):
    from apps.members import two_step

    if authenticator.type != two_step.RECOVERY_CODES:
        two_step.accept_new_method(request, authenticator)


@receiver(authenticator_reset)
def handle_authenticator_reset(sender, request, authenticator, **kwargs):
    from apps.members import two_step

    two_step.accept_new_recovery_codes(request, authenticator)


@receiver(authenticator_used)
def handle_authenticator_used(sender, request, reauthenticated, **kwargs):
    # At login Django changes the key by itself.
    if reauthenticated:
        request.session.cycle_key()
