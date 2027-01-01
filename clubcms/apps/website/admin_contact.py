"""The messages of the contact form in the Wagtail admin: to read, and to delete."""

from django.template.defaultfilters import linebreaksbr
from django.utils.translation import gettext_lazy as _
from wagtail.admin.viewsets.model import ModelViewSet
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.permissions import register_permission_policy

from apps.core.admin_words import InspectView, YesNoColumn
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
        YesNoColumn(ContactMessage, "email_sent"),
    ]
    list_filter = ["email_sent"]
    search_fields = ["name", "email", "subject", "message"]
    ordering = ["-created_at"]
    exclude_form_fields = []
    copy_view_enabled = False
    inspect_view_enabled = True
    inspect_view_class = ContactMessageInspectView
    inspect_view_fields = ["created_at", "name", "email", "subject", "message", "email_sent"]
