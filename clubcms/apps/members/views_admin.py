"""Admin pages about people: reset the two-step verification, delete accounts."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views.generic import TemplateView
from wagtail.admin.auth import permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.users.views.bulk_actions import DeleteBulkAction

from apps.core.mail import with_email_note
from apps.members import deletion, two_step
from apps.members.models import ClubUser, DeletionRequest
from apps.website.models import PartnerPage


class ResetTwoStepView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "admin/members/two_step_reset.html"
    page_title = gettext_lazy("Reset two-step verification")
    header_icon = "lock"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        self.person = get_object_or_404(ClubUser, pk=kwargs["user_id"])
        if self.person == request.user:
            # There the site asks for the password, or for the second step.
            return redirect("mfa_index")
        return super().dispatch(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "person": self.person}

    def post(self, request, *args, **kwargs):
        name = {"name": self.person.username}
        if two_step.reset(self.person, by=request.user):
            messages.success(
                request,
                _("Two-step verification of %(name)s was reset. The person gets an email.") % name,
            )
        else:
            messages.warning(
                request,
                _("Two-step verification of %(name)s was reset, but the email could not be sent: tell the person yourself.") % name,
            )
        return redirect("clubusers:edit", self.person.pk)


def delete_accounts(request, members, next_url):
    """
    For the pages of Wagtail that delete accounts, after their check of the permissions.
    Each account on its own: one that has to stay does not keep the others.
    """
    deleted = 0
    for member in members:
        name = member.get_visible_name(viewer=request.user)
        try:
            deletion.delete(member.pk, by=request.user)
        except deletion.NotDeleted as reason:
            messages.error(request, f"{name}: {reason}")
        else:
            deleted += 1
    if deleted:
        messages.success(
            request,
            ngettext(
                "%(count)d account was deleted.", "%(count)d accounts were deleted.", deleted
            )
            % {"count": deleted},
        )
    return redirect(next_url)


class DeleteAccountsBulkAction(DeleteBulkAction):
    def prepare_action(self, objects, objects_without_access):
        # Here and not in execute_action, which has one transaction around all of them.
        return delete_accounts(self.request, objects, self.next_url)


@method_decorator(permission_required(deletion.PERMISSION), name="dispatch")
class DeletionView(WagtailAdminTemplateMixin, TemplateView):
    """What happens if the staff confirm a request of a member, and the button to do it."""

    template_name = "admin/members/deletion.html"
    page_title = gettext_lazy("Delete an account")
    header_icon = "bin"

    def get(self, request, *args, **kwargs):
        self.request_to_delete = (
            DeletionRequest.objects.select_related("user")
            .filter(user_id=kwargs["user_id"])
            .first()
        )
        if self.request_to_delete is None:
            messages.info(
                request,
                _("There is nothing to delete: the member took the request back, or a colleague has already confirmed it."),
            )
            return redirect("wagtailadmin_home")
        return super().get(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        person = self.request_to_delete.user
        viewer = self.request.user
        coming = deletion.coming_registrations(person)
        help_sent, help_received = deletion.help_requests(person)
        is_open = {"status__in": deletion.OPEN_HELP}
        return {
            **super().get_context_data(**kwargs),
            "deletion_request": self.request_to_delete,
            "person": person,
            "name": person.get_visible_name(viewer=viewer),
            "can_edit": viewer.has_perm("members.change_clubuser"),
            "for_staff": deletion.is_for_staff(person),
            "coming": coming,
            "to_refund": deletion.paid(coming),
            "late_payments": deletion.late_payments(person).exists(),
            "passenger_in": deletion.as_passenger(person)
            .ending_since(timezone.now())
            .exclude(status="cancelled")
            .count(),
            "help_sent": help_sent.filter(**is_open).exists(),
            "help_received": help_received.filter(**is_open).exists(),
            "pending_requests": person.membership_requests.filter(status="pending").exists(),
            "partner_pages": PartnerPage.objects.filter(partner_owner=person),
        }

    def post(self, request, *args, user_id, **kwargs):
        try:
            was_told = deletion.confirm(user_id, by=request.user)
        except deletion.NotDeleted as reason:
            messages.error(request, str(reason))
            return redirect("members_deletion", user_id)
        if was_told:
            messages.success(
                request, with_email_note(_("The account was deleted. The person gets an email."))
            )
        else:
            messages.warning(
                request,
                _("The account was deleted, but the email to the person did not leave. The site does not have the address any more."),
            )
        return redirect("wagtailadmin_home")
