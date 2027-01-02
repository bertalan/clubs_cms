"""
The profile photo of a member: an image of the library, which goes when the member has no more
use for it.
"""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _
from wagtail.images import get_image_model

from apps.core.retention import forget_titles
from apps.website.models.uploads import other_uses


# ``clean_photo`` gives such a name to what a member sends. A file of the library of the staff
# keeps its own, and nobody knows if the draft of a page uses it.
RANDOM_NAME = r"/[0-9a-f]{32}\.[a-z]+$"


def _sent_by(member):
    """The images that the member sent from the pages of the site, also in the past."""
    return get_image_model().objects.filter(uploaded_by_user=member, file__regex=RANDOM_NAME)


def only_here(member):
    """
    The photo, if the member sent it. None for one of the library of the staff, and for one
    that the site shows elsewhere or that staff put in a collection.
    """
    photo = _sent_by(member).filter(pk=member.photo_id).first()
    return photo if photo and not other_uses(photo, member) else None


def all_of(member):
    """What may go with the account: the photo, whoever added it, and what the member sent."""
    mine = Q(pk=member.photo_id) | Q(pk__in=_sent_by(member))
    return list(get_image_model().objects.filter(mine))


def delete_unused(photos):
    """After the deletion of the account, which was a use of them."""
    for photo in photos:
        if not other_uses(photo):
            delete(photo)


def delete(photo):
    """With its file, its smaller copies and its title in the logs."""
    if photo:
        forget_titles(type(photo).objects.filter(pk=photo.pk))
        photo.delete()


def change(member, file=None):
    """
    Give the member this photo, already clean, or none. The old one is deleted.

    The title names nobody: staff read it in the library of the images.
    """
    with transaction.atomic():
        # Two photos at the same time: the second finds the first, and deletes it.
        stored = get_user_model().objects.select_for_update().get(pk=member.pk)
        old = only_here(stored)
        member.photo = file and get_image_model().objects.create(
            title=_("Profile photo"), file=file, uploaded_by_user=member
        )
        member.save(update_fields=["photo"])
        delete(old)
