"""
The pages of Wagtail about accounts and groups, with the rules of staff_accounts.py: the lists
under Settings, Users and Groups, the bulk actions, and the parts that the list of the members
shares.
"""

from wagtail.admin.views.generic import CopyView
from wagtail.users.views import groups as wagtail_groups
from wagtail.users.views import users as wagtail_users
from wagtail.users.views.bulk_actions import AssignRoleBulkAction, SetActiveStateBulkAction

from apps.members import staff_accounts

ROLES = ("is_superuser", "is_staff", "groups", "user_permissions")
# The form of Wagtail has them in no order: its page names them one by one.
OTHER_FIELDS = (
    "username", "email", "first_name", "last_name", "password1", "password2", "is_active",
)  # fmt: skip


class KeepStaffAccountsMixin:
    """For a page that changes one account. Wagtail checks the permission before."""

    def run_before_hook(self):
        return (
            staff_accounts.refuse(self.request, self.get_object()) or super().run_before_hook()
        )


class DeleteAccountView(wagtail_users.DeleteView):
    def dispatch(self, request, *args, **kwargs):
        if request.user.has_perm(wagtail_users.delete_user_perm):
            # Before the check of Wagtail, which does not say who can do it.
            if answer := staff_accounts.refuse(request, self.get_object()):
                return answer
        return super().dispatch(request, *args, **kwargs)


class RolesMixin:
    """
    Only an administrator gives a role. For the others the form does not have those fields, so
    it also ignores them in what a browser sends.
    """

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if not self.request.user.is_superuser:
            for name in ROLES:
                form.fields.pop(name, None)
            form.order_fields(OTHER_FIELDS)
        return form


class CreateUserView(RolesMixin, wagtail_users.CreateView):
    pass


class EditUserView(KeepStaffAccountsMixin, RolesMixin, wagtail_users.EditView):
    pass


class CopyAccountView(KeepStaffAccountsMixin, RolesMixin, CopyView):
    pass


class UserViewSet(wagtail_users.UserViewSet):
    add_view_class = CreateUserView
    edit_view_class = EditUserView
    copy_view_class = CopyAccountView
    delete_view_class = DeleteAccountView


class KeepGroupsMixin:
    """For a page that makes, changes or deletes a group. Wagtail checks the permission before."""

    def run_before_hook(self):
        return staff_accounts.refuse_group(self.request) or super().run_before_hook()


class GroupIndexView(wagtail_groups.IndexView):
    def get_add_url(self):
        # Without the address there is no button.
        if staff_accounts.may_change_groups(self.request.user):
            return super().get_add_url()


class CreateGroupView(KeepGroupsMixin, wagtail_groups.CreateView):
    pass


class EditGroupView(KeepGroupsMixin, wagtail_groups.EditView):
    pass


class DeleteGroupView(KeepGroupsMixin, wagtail_groups.DeleteView):
    pass


class GroupViewSet(wagtail_groups.GroupViewSet):
    index_view_class = GroupIndexView
    add_view_class = CreateGroupView
    edit_view_class = EditGroupView
    delete_view_class = DeleteGroupView


class KeepStaffAccountsInBulkMixin:
    """The page lists the accounts that stay as they are, and who can change them."""

    def get_actionable_objects(self):
        objects, without_access = super().get_actionable_objects()
        refused = without_access["items_with_no_access"]
        kept = [
            person
            for person in [*objects, *refused]
            if staff_accounts.why_not(self.request.user, person)
        ]
        without_access["items_with_no_access"] = [each for each in refused if each not in kept]
        without_access["staff_accounts"] = kept
        return [each for each in objects if each not in kept], without_access


class SetActiveStateAction(KeepStaffAccountsInBulkMixin, SetActiveStateBulkAction):
    template_name = "admin/members/confirm_bulk_set_active_state.html"


class AssignRoleAction(AssignRoleBulkAction):
    template_name = "admin/members/confirm_bulk_assign_role.html"

    def check_perm(self, obj):
        return self.request.user.is_superuser
