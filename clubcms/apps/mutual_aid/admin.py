from django.contrib import admin

from apps.mutual_aid.models import AidPrivacySettings, AidRequest


@admin.register(AidRequest)
class AidRequestAdmin(admin.ModelAdmin):
    list_display = [
        "requester_name", "helper", "area", "issue_type", "urgency", "status", "emails",
        "created_at",
    ]
    list_filter = ["status", "emails", "urgency", "issue_type"]
    search_fields = ["requester_name", "description"]
    readonly_fields = ["id", "emails", "created_at", "updated_at"]


@admin.register(AidPrivacySettings)
class AidPrivacySettingsAdmin(admin.ModelAdmin):
    """To read or delete: only the member chooses what the others see, on their own page."""

    list_display = ["user", "show_phone_on_aid", "show_email_on_aid", "show_exact_location"]
    search_fields = ["user__username", "user__email"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
