"""
Wagtail hooks for the members app.

Registers the ClubUser and MembershipRequest ModelViewSets with the Wagtail admin.
"""

from django.http import HttpResponseRedirect
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST
from wagtail import hooks
from wagtail.admin.auth import permission_required
from wagtail.admin.ui.components import Component
from wagtail.admin.utils import get_valid_next_url_from_request
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.log_actions import LogFormatter
from wagtail.permissions import policy_registry

from apps.members import deletion, retention, two_step, views_list
from apps.members.admin import clubuser_viewset, membership_request_viewset
from apps.members.models import ClubUser, DeletionRequest, MembershipRequest
from apps.members.staff_accounts import refuse, why_not
from apps.members.views_admin import (
    DeleteAccountsBulkAction,
    DeletionView,
    ResetTwoStepView,
    delete_accounts,
)
from apps.members.views_users import AssignRoleAction, SetActiveStateAction


@hooks.register("register_admin_viewset")
def register_clubuser_viewset():
    return clubuser_viewset


@hooks.register("register_admin_viewset")
def register_membership_request_viewset():
    return membership_request_viewset


# ---------------------------------------------------------------------------
# Custom Admin Views for Card Actions
#
# register_admin_urls only checks that the user can enter the admin: every view
# needs its own permission, checked before the record is looked up.
# ---------------------------------------------------------------------------


def _user_edit_redirect(user_id):
    """Helper to redirect to user edit page with membership tab."""
    return HttpResponseRedirect(
        reverse("clubusers:edit", args=[user_id]) + "#tab-iscrizione"
    )


def _why_no_period(request, user):
    """Why "Renew" and "Issue" must add nothing now, or None. The row must be locked."""
    if waiting := user.request_before_renewal:
        return waiting.reason_to_decide_first
    if request.POST.get("shown") != user.card_as_shown:
        return _(
            "Nothing was added: the membership changed after you opened the page, for "
            "example with a double click. Check the expiry date below before you try again."
        )
    return None


@require_POST
@permission_required("members.change_clubuser")
@transaction.atomic
def issue_card_view(request, user_id):
    """Admin action to issue a membership card."""
    # The lock of ClubUser.ask_for(): no request arrives in the meantime
    user = get_object_or_404(ClubUser.objects.select_for_update(), pk=user_id)
    if answer := refuse(request, user):
        return answer
    force_new = request.POST.get("force_new") == "1"

    if reason := _why_no_period(request, user):
        messages.warning(request, reason)
        return _user_edit_redirect(user_id)

    if user.issue_card(force_new=force_new):
        messages.success(
            request,
            _("Card issued successfully: %(card)s") % {"card": user.card_number}
        )
    else:
        messages.warning(
            request,
            _("User already has an active card: %(card)s") % {"card": user.card_number}
        )
    
    return _user_edit_redirect(user_id)


@require_POST
@permission_required("members.change_clubuser")
@transaction.atomic
def renew_card_view(request, user_id):
    """Admin action to renew a membership card."""
    user = get_object_or_404(ClubUser.objects.select_for_update(), pk=user_id)
    if answer := refuse(request, user):
        return answer

    if user.card_status == "terminated":
        # A later expiry date alone would not make the member valid.
        closed, advice = (
            _("This card is permanently terminated."),
            _("To restore membership, issue a new card."),
        )
        messages.error(request, f"{closed} {advice}")
        return _user_edit_redirect(user_id)

    if reason := _why_no_period(request, user):
        messages.warning(request, reason)
        return _user_edit_redirect(user_id)

    if user.renew_card():
        messages.success(
            request,
            _("Card renewed. New expiry date: %(expiry)s")
            % {"expiry": date_format(user.membership_expiry)}
        )
    else:
        messages.error(
            request,
            _("Cannot renew: user has no card number.")
        )
    
    return _user_edit_redirect(user_id)


@require_POST
@permission_required("members.change_clubuser")
@transaction.atomic
def suspend_card_view(request, user_id):
    """Admin action to suspend a membership card temporarily."""
    # The lock waits for a colleague who is closing the card now
    user = get_object_or_404(ClubUser.objects.select_for_update(), pk=user_id)
    if answer := refuse(request, user):
        return answer
    reason = request.POST.get("reason", "")
    
    if not user.card_number:
        messages.warning(request, _("This user does not have a card to suspend."))
    elif user.card_status == "suspended":
        messages.warning(request, _("This card is already suspended."))
    elif user.card_status == "terminated":
        messages.warning(request, _("Cannot suspend a terminated card."))
    else:
        user.card_status = "suspended"
        user.card_status_reason = reason
        user.card_status_changed = timezone.now()
        user.save(update_fields=["card_status", "card_status_reason", "card_status_changed"])
        messages.success(
            request,
            _("Card %(card)s has been suspended.") % {"card": user.card_number}
        )
    
    return _user_edit_redirect(user_id)


@require_POST
@permission_required("members.change_clubuser")
@transaction.atomic
def reactivate_card_view(request, user_id):
    """Admin action to reactivate a suspended membership card."""
    user = get_object_or_404(ClubUser.objects.select_for_update(), pk=user_id)
    if answer := refuse(request, user):
        return answer
    
    if not user.card_number:
        messages.warning(request, _("This user does not have a card."))
    elif user.card_status == "active":
        messages.warning(request, _("This card is already active."))
    elif user.card_status == "terminated":
        messages.warning(request, _("Cannot reactivate a terminated card. Issue a new card instead."))
    else:
        user.card_status = "active"
        user.card_status_reason = ""
        user.card_status_changed = timezone.now()
        user.save(update_fields=["card_status", "card_status_reason", "card_status_changed"])
        messages.success(
            request,
            _("Card %(card)s has been reactivated.") % {"card": user.card_number}
        )
    
    return _user_edit_redirect(user_id)


@require_POST
@permission_required("members.change_clubuser")
@transaction.atomic
def terminate_card_view(request, user_id):
    """Admin action to terminate a membership card permanently."""
    user = get_object_or_404(ClubUser.objects.select_for_update(), pk=user_id)
    if answer := refuse(request, user):
        return answer
    reason = request.POST.get("reason", "")
    
    if not user.card_number:
        messages.warning(request, _("This user does not have a card to terminate."))
    elif user.card_status == "terminated":
        messages.warning(request, _("This card is already terminated."))
    else:
        user.card_status = "terminated"
        user.card_status_reason = reason
        user.card_status_changed = timezone.now()
        user.save(update_fields=["card_status", "card_status_reason", "card_status_changed"])
        messages.success(
            request,
            _("Card %(card)s has been terminated.") % {"card": user.card_number}
        )
    
    return _user_edit_redirect(user_id)


@require_POST
@permission_required("members.change_membershiprequest")
def approve_request_view(request, request_id):
    """Admin action to approve a membership request."""
    membership_request = get_object_or_404(MembershipRequest, pk=request_id)
    
    if reason := why_not(request.user, membership_request.user):
        messages.error(request, reason)
    elif membership_request.approve(admin_user=request.user):
        messages.success(
            request,
            _("Request approved. Card: %(card)s") % {"card": membership_request.user.card_number}
        )
    else:
        messages.warning(
            request,
            _("Request could not be approved (status: %(status)s)") % {
                "status": membership_request.get_status_display()
            }
        )
    
    return HttpResponseRedirect(
        reverse("membership_requests:edit", args=[request_id])
    )


@require_POST
@permission_required("members.change_membershiprequest")
def reject_request_view(request, request_id):
    """Admin action to reject a membership request."""
    membership_request = get_object_or_404(MembershipRequest, pk=request_id)
    reason = request.POST.get("reason", "")
    
    if membership_request.reject(admin_user=request.user, reason=reason):
        messages.success(request, _("Request rejected."))
    else:
        messages.warning(
            request,
            _("Request could not be rejected (status: %(status)s)") % {
                "status": membership_request.get_status_display()
            }
        )
    
    return HttpResponseRedirect(
        reverse("membership_requests:edit", args=[request_id])
    )


@hooks.register("register_admin_urls")
def register_card_action_urls():
    return [
        path(
            "members/issue-card/<int:user_id>/",
            issue_card_view,
            name="members_issue_card"
        ),
        path(
            "members/renew-card/<int:user_id>/",
            renew_card_view,
            name="members_renew_card"
        ),
        path(
            "members/suspend-card/<int:user_id>/",
            suspend_card_view,
            name="members_suspend_card"
        ),
        path(
            "members/reactivate-card/<int:user_id>/",
            reactivate_card_view,
            name="members_reactivate_card"
        ),
        path(
            "members/terminate-card/<int:user_id>/",
            terminate_card_view,
            name="members_terminate_card"
        ),
        path(
            "members/approve-request/<int:request_id>/",
            approve_request_view,
            name="members_approve_request"
        ),
        path(
            "members/reject-request/<int:request_id>/",
            reject_request_view,
            name="members_reject_request"
        ),
        path(
            "members/reset-two-step/<int:user_id>/",
            ResetTwoStepView.as_view(),
            name="members_reset_two_step"
        ),
        path(
            "members/deletion/<int:user_id>/",
            DeletionView.as_view(),
            name="members_deletion",
        ),
    ]


# ---------------------------------------------------------------------------
# Two-step verification
# ---------------------------------------------------------------------------


class TwoStepSoonPanel(Component):
    """Before the day in STAFF_TWO_STEP, for who still has to set it up."""

    template_name = "admin/members/two_step_soon.html"
    order = 30

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        missing = (
            two_step.may_be_required(user)
            and not two_step.is_required(user)
            and not two_step.is_on(user)
        )
        return {"day": two_step.required_from() if missing else None}


@hooks.register("construct_homepage_panels")
def add_two_step_soon(request, panels):
    panels.append(TwoStepSoonPanel())


# ---------------------------------------------------------------------------
# Deletion of accounts
# ---------------------------------------------------------------------------


@hooks.register("before_delete_user")
def delete_account(request, user):
    """In the list of members and in the one of Wagtail, under Settings, Users."""
    if request.method == "POST":
        listing = reverse(f"{request.resolver_match.namespace}:index")
        next_url = get_valid_next_url_from_request(request) or listing
        return delete_accounts(request, [user], next_url)


# After the actions of Wagtail with the same names, so they take their place.
for action in (DeleteAccountsBulkAction, SetActiveStateAction, AssignRoleAction):
    hooks.register("register_bulk_action", action, order=1)


class DeletionRequestsPanel(Component):
    """For who can confirm: the email about it can get lost."""

    template_name = "admin/members/deletion_requests.html"
    order = 50

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        if not user.has_perm(deletion.PERMISSION):
            return {}
        return {
            "deletion_requests": [
                {
                    "pk": request.user_id,
                    "name": request.user.get_visible_name(viewer=user),
                    "day": request.asked_at,
                }
                for request in DeletionRequest.objects.select_related("user")
            ]
        }


@hooks.register("construct_homepage_panels")
def add_deletion_requests(request, panels):
    panels.append(DeletionRequestsPanel())


# ---------------------------------------------------------------------------
# Former members
# ---------------------------------------------------------------------------


class FormerMembersPanel(Component):
    """Who is about to be deleted, and when, for who manages the members."""

    template_name = "admin/members/former_members.html"
    order = 55

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        policy = policy_registry.get_by_type(ClubUser)
        if not policy.user_has_any_permission(user, ["view", "change", "delete"]):
            return {}
        return {
            "former_members": [
                {
                    "pk": member.pk,
                    "name": member.get_visible_name(viewer=user),
                    "day": member.delete_on,
                    "never_a_member": not (member.membership_expiry or member.card_number),
                    "was_told": bool(member.delete_email_sent_on),
                }
                for member in ClubUser.objects.filter(delete_on__isnull=False).order_by(
                    "delete_on", "last_name", "first_name"
                )
            ]
        }


@hooks.register("construct_homepage_panels")
def add_former_members(request, panels):
    panels.append(FormerMembersPanel())


@hooks.register("register_log_actions")
def register_member_log(actions):
    @actions.register_action(two_step.RESET_ACTION)
    class ResetTwoStepFormatter(LogFormatter):
        label = _("Reset two-step verification")

        def format_message(self, log_entry):
            return _("Two-step verification reset")

    @actions.register_action(retention.DELETE_ACTION)
    class DeleteFormatter(LogFormatter):
        label = _("Delete an account")

        def format_message(self, log_entry):
            # As text: a language would write the number 1200 with a separator.
            return gettext("Deleted the account %(number)s") % {
                "number": str(log_entry.data["account"])
            }

    @actions.register_action(views_list.ACTION)
    class ExportFormatter(LogFormatter):
        label = _("Export the list of members")

        def format_message(self, log_entry):
            total = log_entry.data["members"]
            return ngettext(
                "Exported the list of members: %(total)s person",
                "Exported the list of members: %(total)s people",
                total,
            ) % {"total": total}
