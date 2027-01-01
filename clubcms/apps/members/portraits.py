"""
The profile photo of a member: an image of the library, which goes when the member has no more
use for it.
"""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.translation import gettext as _
from wagtail.images import get_image_model

from apps.core.retention import forget_titles
from apps.website.models.uploads import other_uses


def only_here(member):
    """The photo, unless the site shows it elsewhere or staff put it in a collection."""
    photo = member.photo
    return photo if photo and not other_uses(photo, member) else None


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
