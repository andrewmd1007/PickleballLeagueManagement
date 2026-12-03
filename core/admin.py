from django.contrib import admin

from core.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "organization", "event", "actor", "action"]
    list_filter = ["organization", "action"]
    search_fields = ["entity_type", "entity_id", "action"]
    readonly_fields = [
        "id",
        "organization",
        "event",
        "actor",
        "action",
        "entity_type",
        "entity_id",
        "details",
        "created_at",
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
