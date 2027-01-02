"""
Wagtail admin integration for the members app.

Registers ClubUser via a Wagtail ModelViewSet with full list/filter/search
capabilities, accessible from the Wagtail admin sidebar through wagtail_hooks.
"""

import allauth.mfa.admin  # noqa: F401  (registers Authenticator, removed below)
from allauth.mfa.models import Authenticator
from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin
from django.contrib.auth.models import Group
from django.core.validators import EMPTY_VALUES
from django.db import transaction
from django.urls import path
from django.utils.translation import gettext_lazy as _
from wagtail.admin.forms import WagtailAdminModelForm
from wagtail.admin.panels import FieldPanel, MultiFieldPanel, TabbedInterface, ObjectList
from wagtail.admin.views.generic import EditView
from wagtail.admin.viewsets.model import ModelViewSet

from apps.core.admin_words import InspectView, ReadOnlyPanel, YesNoColumn
from apps.core.forms_helpers import SaveOwnFieldsMixin
from apps.core.positions import clean_position
from apps.members import portraits
from apps.members.models import ClubUser, MembershipRequest
from apps.members.panels import (
    CardActionsPanel,
    DisplayPanel,
    RequestActionsPanel,
    TwoStepPanel,
)
from apps.members.staff_accounts import may_change_groups
from apps.members.views_list import MemberExportView, MemberIndexView
from apps.members.views_users import (
    CopyAccountView,
    DeleteAccountView,
    KeepStaffAccountsMixin,
)


TOWN_IS_MISSING = _(
    "Who offers help needs a town: without it the member is neither in the list of the helpers "
    "nor on the map."
)


class MemberForm(SaveOwnFieldsMixin, WagtailAdminModelForm):
    """
    Writes only what this person changed on the page. Almost every field also belongs to
    somebody else: the member changes the profile and the privacy choices, an approval adds
    a product, and a page of the admin can stay open for hours. In a list, such as the
    products, each choice counts alone: what the page did not show stays.
    """

    #: The fields as the page showed them, by name. Wagtail adds it to the page.
    shown = forms.JSONField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["shown"] = {
            name: self._as_shown(name, self.initial.get(name)) for name in self._own_fields()
        }

    def _own_fields(self):
        return [name for name in self.fields if name != "shown"]

    def _as_shown(self, name, value):
        value = self.fields[name].prepare_value(value)
        if isinstance(value, list):
            return sorted(str(item) for item in value)
        # A browser sends the line breaks of a text in another way.
        return "" if value in EMPTY_VALUES else str(value).replace("\r\n", "\n")

    def clean(self):
        cleaned = super().clean()
        shown = cleaned.get("shown") or {}
        if self.instance.pk:
            for name in self._own_fields():
                if name in cleaned and self._as_shown(name, cleaned[name]) == shown.get(name):
                    del cleaned[name]
        self._ask_for_the_town(cleaned)
        if "aid_coordinates" in cleaned:  # this person changed them
            try:
                clean_position(self, "aid_coordinates")
            except forms.ValidationError as error:
                self.add_error("aid_coordinates", error)
        return cleaned

    def _ask_for_the_town(self, cleaned):
        """As ``AidAvailabilityForm`` does, if this person changed one of the two."""
        names = ["aid_available", "aid_location_city"]
        if not cleaned.keys() & set(names):
            return
        available, town = (cleaned.get(name, getattr(self.instance, name)) for name in names)
        if available and not town and not self.has_error("aid_location_city"):
            self.add_error("aid_location_city", TOWN_IS_MISSING)

    def save(self, commit=True):
        """The photo that the member added goes with its file when staff take another, or none."""
        if not commit or not self.instance.pk or "photo" not in self.cleaned_data:
            return super().save(commit)
        with transaction.atomic():
            # As in portraits.change: the member may be changing it at the same moment.
            stored = ClubUser.objects.select_for_update().get(pk=self.instance.pk)
            old = portraits.only_here(stored)
            member = super().save()
            if old and old.pk != member.photo_id:
                portraits.delete(old)
        return member

    def _save_m2m(self):
        shown = self.cleaned_data.get("shown") or {}
        for name in [name for name in self._own_fields() if isinstance(shown.get(name), list)]:
            if name not in self.cleaned_data:
                continue
            chosen = {str(item.pk): item for item in self.cleaned_data.pop(name)}
            saved = getattr(self.instance, name)
            saved.add(*(item for pk, item in chosen.items() if pk not in shown[name]))
            taken_away = set(shown[name]) - set(chosen)
            saved.remove(*(item for item in saved.all() if str(item.pk) in taken_away))
        super()._save_m2m()


class MemberEditView(KeepStaffAccountsMixin, EditView):
    pass


class ClubUserViewSet(ModelViewSet):
    """
    Wagtail ModelViewSet for managing ClubUser instances.

    Provides list, create, edit, and delete views within the
    Wagtail admin interface.
    """

    model = ClubUser
    index_view_class = MemberIndexView
    edit_view_class = MemberEditView
    copy_view_class = CopyAccountView
    # With the hook in wagtail_hooks.py and the rules about who can delete whom.
    delete_view_class = DeleteAccountView
    delete_template_name = "wagtailusers/users/members/clubuser/confirm_delete.html"
    edit_template_name = "admin/members/clubuser_edit.html"
    icon = "user"
    menu_label = _("Members")
    menu_order = 200
    add_to_admin_menu = True
    inspect_view_enabled = True
    inspect_view_class = InspectView
    # The password is a hash that staff must not read; the code is only of use in
    # the address of the profile, linked from the directory; the number is only a part
    # of the address of the calendar; the last one is a note for a job of the worker.
    inspect_view_fields_exclude = [
        "password", "profile_code", "calendar_version", "aid_question_due",
    ]  # fmt: skip
    list_per_page = 30
    exclude_form_fields = []

    list_display = [
        "username",
        "first_name",
        "last_name",
        "card_number",
        "membership_expiry",
        YesNoColumn(ClubUser, "is_active"),
    ]
    list_filter = [
        "is_active",
        "show_in_directory",
        "public_profile",
        "aid_available",
        "digest_frequency",
    ]
    search_fields = [
        "username",
        "first_name",
        "last_name",
        "email",
        "card_number",
        "city",
    ]
    ordering = ["last_name", "first_name"]

    personal_panels = [
        FieldPanel("username"),
        FieldPanel("email"),
        FieldPanel("first_name"),
        FieldPanel("last_name"),
        FieldPanel("display_name"),
        FieldPanel("phone"),
        FieldPanel("mobile"),
        # Here and below, not in the model: the help of a field there is a migration.
        FieldPanel(
            "photo",
            help_text=_(
                "Shown in the member directory and on the helper page, if the member has turned "
                "them on. The public profile shows only a photo that the member added. The member "
                "can change it or remove it."
            ),
        ),
        FieldPanel("bio"),
        DisplayPanel("adult_declared_on"),
        TwoStepPanel(heading=_("Two-step verification")),
    ]

    address_panels = [
        FieldPanel("address"),
        FieldPanel("city"),
        FieldPanel("province"),
        FieldPanel("postal_code"),
        FieldPanel("country"),
    ]

    # CardActionsPanel already shows card number, member since date,
    # expiry and card status: no read-only duplicates of those fields.
    membership_panels = [
        CardActionsPanel(),
        ReadOnlyPanel("delete_on", read_only=True),
        ReadOnlyPanel("delete_email_sent_on", read_only=True),
        FieldPanel("is_active"),
        FieldPanel("products"),
    ]

    privacy_panels = [
        FieldPanel("show_in_directory"),
        FieldPanel(
            "public_profile",
            help_text=_(
                "If on, anyone can open the member's profile page without logging in. It shows "
                "the display name, the photo that the member added, city and province, bio, the "
                "member since date and whether the membership is active."
            ),
        ),
        FieldPanel("show_real_name_to_members"),
    ]

    notification_panels = [
        FieldPanel("email_notifications"),
        FieldPanel("push_notifications"),
        FieldPanel("news_updates"),
        FieldPanel("event_updates"),
        FieldPanel("event_reminders"),
        FieldPanel("membership_alerts"),
        FieldPanel("partner_updates"),
        FieldPanel("aid_requests"),
        FieldPanel("partner_events"),
        FieldPanel("partner_event_comments"),
        FieldPanel("digest_frequency"),
        FieldPanel("email_language"),
    ]

    aid_panels = [
        FieldPanel("aid_available"),
        DisplayPanel("aid_open_since"),
        ReadOnlyPanel("aid_question_sent_on", read_only=True),
        FieldPanel("aid_radius_km"),
        FieldPanel("aid_location_city"),
        FieldPanel("aid_coordinates"),
        FieldPanel("aid_notes"),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(personal_panels, heading=_("Personal")),
            ObjectList(address_panels, heading=_("Address")),
            ObjectList(membership_panels, heading=_("Membership")),
            ObjectList(privacy_panels, heading=_("Privacy")),
            ObjectList(notification_panels, heading=_("Notifications")),
            ObjectList(aid_panels, heading=_("Mutual Aid")),
        ],
        base_form_class=MemberForm,
    )

    def get_urlpatterns(self):
        export = self.construct_view(MemberExportView, index_view=self.index_view)
        return [*super().get_urlpatterns(), path("export/", export, name="export")]


clubuser_viewset = ClubUserViewSet("clubusers")


class MembershipRequestForm(SaveOwnFieldsMixin, WagtailAdminModelForm):
    """
    Writes only the response, and only if this person changed it: a colleague may decide
    while the page is open, and the reason of a refusal goes in the same column.
    """

    #: The response as the page showed it. Wagtail adds it to the page.
    admin_notes_shown = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["admin_notes_shown"] = self.instance.admin_notes

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("admin_notes") == cleaned.get("admin_notes_shown"):
            cleaned.pop("admin_notes", None)
        return cleaned


class MembershipRequestViewSet(ModelViewSet):
    """
    Wagtail ModelViewSet for managing membership requests.

    Allows admins to view, approve, and reject membership requests. Only a member makes one:
    staff who give a card without a request have "Issue Card" on the page of the member.
    """

    model = MembershipRequest
    copy_view_enabled = False
    edit_template_name = "admin/members/membershiprequest_edit.html"
    icon = "form"
    menu_label = _("Membership Requests")
    menu_order = 210
    add_to_admin_menu = True
    inspect_view_enabled = True
    inspect_view_class = InspectView
    list_per_page = 30

    list_display = [
        "user",
        "product",
        "status",
        "created_at",
        "processed_at",
    ]
    list_filter = [
        "status",
        "product",
    ]
    search_fields = [
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__email",
        "product__name",
        "notes",
    ]
    ordering = ["-created_at"]

    edit_handler = ObjectList(
        [
            RequestActionsPanel(),
            MultiFieldPanel(
                [
                    ReadOnlyPanel("notes", read_only=True),
                    FieldPanel("admin_notes"),
                ],
                heading=_("Notes"),
            ),
            MultiFieldPanel(
                [
                    ReadOnlyPanel("created_at", read_only=True),
                    ReadOnlyPanel("processed_at", read_only=True),
                    ReadOnlyPanel("processed_by", read_only=True),
                ],
                heading=_("Processing info"),
            ),
        ],
        base_form_class=MembershipRequestForm,
    )

    def get_common_view_kwargs(self, **kwargs):
        # Without the name of the page the list has no button for it.
        return super().get_common_view_kwargs(**{"add_url_name": None, **kwargs})

    def get_urlpatterns(self):
        return [each for each in super().get_urlpatterns() if each.name != "add"]


membership_request_viewset = MembershipRequestViewSet("membership_requests")


# allauth lists there the secrets of the accounts. A reset has its own page, which tells
# the person: see ResetTwoStepView.
admin.site.unregister(Authenticator)
admin.site.unregister(Group)


@admin.register(Group)
class KeptGroupAdmin(GroupAdmin):
    """The same rule as in the pages of Wagtail. Whoever has the permission still reads them."""

    def has_add_permission(self, request):
        return may_change_groups(request.user) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return may_change_groups(request.user) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return may_change_groups(request.user) and super().has_delete_permission(request, obj)
