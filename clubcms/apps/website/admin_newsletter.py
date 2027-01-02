"""
Wagtail admin ViewSets for newsletter management.

- NewsletterCategoryViewSet: manage newsletter categories.
- NewsletterSubscriptionViewSet: list/inspect/edit/export subscribers.
- SentNewsletterViewSet: compose, preview, schedule, and send campaigns.
"""

from django import forms as django_forms
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from wagtail.admin.forms import WagtailAdminModelForm
from wagtail.admin.panels import FieldPanel, MultiFieldPanel, ObjectList
from wagtail.admin.ui.tables import Column
from wagtail.admin.viewsets.model import ModelViewSet
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.permissions import register_permission_policy

from apps.core.admin_words import InspectView, ReadOnlyPanel, YesNoColumn
from apps.website.models.newsletter import (
    NewsletterCategory,
    NewsletterSubscription,
    SentNewsletter,
)
from apps.website.render_email import NEWSLETTER_IS_EMPTY, has_something_to_read


class NewsletterCategoryViewSet(ModelViewSet):
    """Manage newsletter categories."""

    model = NewsletterCategory
    icon = "tag"
    menu_label = _("Categories")
    menu_order = 50
    add_to_admin_menu = False
    list_display = ["name", "slug", YesNoColumn(NewsletterCategory, "is_default"), "sort_order"]
    search_fields = ["name"]
    ordering = ["sort_order", "name"]
    form_fields = ["name", "slug", "description", "is_default", "sort_order"]


class NewsletterSubscriptionPermissionPolicy(ModelPermissionPolicy):
    """An address enters the list only from the site, where its owner confirms it."""

    def user_has_permission(self, user, action):
        return action != "add" and super().user_has_permission(user, action)


register_permission_policy(
    NewsletterSubscription,
    NewsletterSubscriptionPermissionPolicy(NewsletterSubscription),
    exact_class=True,
)


class NewsletterSubscriptionForm(WagtailAdminModelForm):
    """Staff can switch a subscription off. On again, only its owner can."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.was_active = self.instance.is_active
        if not self.was_active:
            field = self.fields["is_active"]
            field.disabled = True  # also what a browser sends anyway does not count
            field.help_text = _(
                "Only the person can switch it on again: they must subscribe on the "
                "newsletter page and confirm."
            )

    def save(self, commit=True):
        if self.was_active and not self.instance.is_active:
            self.instance.unsubscribed_at = timezone.now()
        return super().save(commit)


class NewsletterSubscriptionViewSet(ModelViewSet):
    """Admin viewset for managing newsletter subscribers."""

    model = NewsletterSubscription
    icon = "user"
    menu_label = _("Subscribers")
    menu_order = 100
    add_to_admin_menu = False
    list_display = [
        "email",
        YesNoColumn(NewsletterSubscription, "is_active"),
        "confirmed_at",
        "confirm_by",
        "subscribed_at",
        "unsubscribed_at",
        "ip_address",
    ]
    list_filter = ["is_active"]
    search_fields = ["email"]
    ordering = ["-subscribed_at"]
    copy_view_enabled = False
    inspect_view_enabled = True
    inspect_view_class = InspectView
    edit_handler = ObjectList(
        [
            # Another address would need another confirmation.
            ReadOnlyPanel("email", read_only=True),
            ReadOnlyPanel("confirmed_at", read_only=True),
            ReadOnlyPanel("confirm_by", read_only=True),
            FieldPanel("is_active"),
            FieldPanel(
                "categories",
                widget=django_forms.CheckboxSelectMultiple,
            ),
        ],
        base_form_class=NewsletterSubscriptionForm,
    )
    list_export = [
        "email",
        "is_active",
        "confirmed_at",
        "confirm_by",
        "subscribed_at",
        "unsubscribed_at",
        "ip_address",
    ]
    export_headings = {
        "email": _("Email"),
        "is_active": _("Active"),
        "confirmed_at": _("Confirmed at"),
        "confirm_by": _("Confirm by"),
        "subscribed_at": _("Subscribed at"),
        "unsubscribed_at": _("Unsubscribed at"),
        "ip_address": _("IP address"),
    }


class PreviewColumn(Column):
    """Custom column that renders a Preview button for each newsletter."""

    def get_value(self, instance):
        url = reverse("newsletter_preview", args=[instance.pk])
        return format_html(
            '<a class="button button-small button-secondary" href="{}">'
            "{}</a>",
            url,
            _("Preview"),
        )


class SendActionColumn(Column):
    """Custom column that renders Send/Schedule/Sent badges."""

    def get_value(self, instance):
        if instance.status == "sent":
            return format_html(
                '<span style="color:var(--w-color-positive,green);">'
                "\u2714 {}</span>",
                _("Sent"),
            )
        if instance.status == "sending":
            return format_html("<span>{}</span>", _("Sending"))
        if instance.status == "scheduled":
            return format_html(
                '<span style="color:var(--w-color-info, #2563eb);">'
                "\u23F0 {}</span>",
                _("Scheduled"),
            )
        url = reverse("newsletter_send", args=[instance.pk])
        return format_html(
            '<a class="button button-small button-secondary" href="{}">'
            "{}</a>",
            url,
            _("Send"),
        )

    def get_cell_context_data(self, instance, parent_context):
        context = super().get_cell_context_data(instance, parent_context)
        if instance.status not in ("sending", "sent", "scheduled"):
            if not context["request"].user.has_perm("website.change_sentnewsletter"):
                context["value"] = self.empty_value_display
        return context


class SentNewsletterForm(WagtailAdminModelForm):
    def clean(self):
        cleaned = super().clean()
        # The worker looks for both.
        if cleaned.get("status") in ("scheduled", "sending") and "body" in cleaned:
            if not has_something_to_read(SentNewsletter(body=cleaned["body"])):
                self.add_error("status", NEWSLETTER_IS_EMPTY)
        return cleaned


class SentNewsletterViewSet(ModelViewSet):
    """Admin viewset for composing and tracking newsletters."""

    model = SentNewsletter
    icon = "doc-full"
    menu_label = _("Campaigns")
    menu_order = 200
    add_to_admin_menu = False
    list_display = [
        "subject",
        "category",
        "status",
        YesNoColumn(SentNewsletter, "is_public"),
        "recipient_count",
        "sent_at",
        "created_at",
        PreviewColumn("preview", label=_("Preview")),
        SendActionColumn("send", label=_("Action")),
    ]
    list_filter = ["status", "category", "is_public"]
    search_fields = ["subject"]
    ordering = ["-created_at"]
    inspect_view_enabled = True
    inspect_view_class = InspectView
    inspect_view_fields_exclude = ["news_key", "progress_at"]
    edit_handler = ObjectList(
        [
            FieldPanel("subject"),
            FieldPanel("category"),
            FieldPanel("body"),
            MultiFieldPanel(
                [
                    FieldPanel("is_public"),
                    FieldPanel("status"),
                    FieldPanel("scheduled_at"),
                ],
                heading=_("Publishing"),
            ),
        ],
        base_form_class=SentNewsletterForm,
    )
