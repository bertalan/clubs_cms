"""
Who may change the account of whom.

Members and staff are rows of the same table, with different rules. Every page that writes the
account of somebody else checks the permission, and then asks ``why_not``. Every page that
writes a group asks ``refuse_group``.
"""

from django.contrib import messages
from django.contrib.auth.models import Permission
from django.db.models import Q
from django.shortcuts import redirect
from django.utils.translation import gettext as _


def is_staff_account(person):
    """
    Whoever works in the admin. Also with an account that is not active: it can become active
    again, and ``has_perm()`` always says no about it.
    """
    if person.is_superuser or person.is_staff:
        return True
    return Permission.objects.filter(
        Q(user=person) | Q(group__user=person),
        content_type__app_label="wagtailadmin",
        codename="access_admin",
    ).exists()


def why_not(editor, person):
    """Why this editor cannot change that account, as a sentence for them, or None."""
    if editor.is_superuser or not is_staff_account(person):
        return None
    if editor == person:
        return _(
            "Your account can open the admin, so here only an administrator can change it. "
            "You find your own data under Account, in the menu with your name."
        )
    return _("This account can open the admin, so only an administrator can change it.")


def refuse(request, person):
    """The answer of a page that cannot change this account, or None if it can."""
    if reason := why_not(request.user, person):
        messages.error(request, reason)
        return redirect("clubusers:inspect", person.pk)


def may_change_groups(editor):
    """A group gives its rights to all its people, so a change to it is a role for each of them."""
    return editor.is_superuser


def refuse_group(request):
    """The answer of a page that makes, changes or deletes a group, or None if it can."""
    if not may_change_groups(request.user):
        messages.error(
            request,
            _(
                "Only an administrator can change a group, because all its people get what "
                "the group may do."
            ),
        )
        return redirect("wagtailusers_groups:index")
