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
    list_display = ["user", "show_phone_on_aid", "show_email_on_aid", "show_exact_location"]
    search_fields = ["user__username", "user__email"]
