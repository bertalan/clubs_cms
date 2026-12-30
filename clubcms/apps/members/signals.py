"""
Signals for the members app.

Post-save signal on ClubUser:
- Auto-generates card_number (YYYY-NNNN format) when membership_date
  is set and card_number is empty.
"""

from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender="members.ClubUser")
def handle_clubuser_post_save(sender, instance, created, **kwargs):
    """
    Auto-generate the card number after save.

    Generates a card_number if membership_date is set but card_number is
    empty. Uses YYYY-NNNN format via utils.generate_card_number().

    Uses update() to avoid triggering recursive post_save signals.
    """
    from apps.members.utils import generate_card_number

    if instance.membership_date and not instance.card_number:
        # Update the instance in memory too, so callers see the new number.
        instance.card_number = generate_card_number(instance)
        sender.objects.filter(pk=instance.pk).update(
            card_number=instance.card_number
        )
