"""The messages of the contact form in the Wagtail admin: to read, and to delete."""

from django.template.defaultfilters import linebreaksbr
from django.utils.translation import gettext, gettext_lazy as _
from wagtail.admin.ui.tables import BooleanColumn
from wagtail.admin.views.generic import InspectView
from wagtail.admin.viewsets.model import ModelViewSet
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.permissions import register_permission_policy

from apps.website.models.contact import ContactMessage


class ContactMessagePermissionPolicy(ModelPermissionPolicy):
    """Messages arrive only from the site. Who deletes them must be able to read them."""

    def user_has_permission(self, user, action):
        if action not in ("view", "delete"):
            return False
        return super().user_has_permission(user, "view") and super().user_has_permission(
            user, action
        )


register_permission_policy(
    ContactMessage, ContactMessagePermissionPolicy(ContactMessage), exact_class=True
)


class ContactMessageInspectView(InspectView):
    def get_message_display_value(self):
        return linebreaksbr(self.object.message)

    def get_email_sent_display_value(self):
        return gettext("Yes") if self.object.email_sent else gettext("No")


class ContactMessageViewSet(ModelViewSet):
    model = ContactMessage
    icon = "mail"
    menu_label = _("Contact messages")
    menu_order = 660
    add_to_admin_menu = True
    list_display = [
        "created_at",
        "name",
        "email",
        "subject",
        BooleanColumn("email_sent", label=_("Email sent"), sort_key="email_sent"),
    ]
    list_filter = ["email_sent"]
    search_fields = ["name", "email", "subject", "message"]
    ordering = ["-created_at"]
    exclude_form_fields = []
    copy_view_enabled = False
    inspect_view_enabled = True
    inspect_view_class = ContactMessageInspectView
    inspect_view_fields = ["created_at", "name", "email", "subject", "message", "email_sent"]
