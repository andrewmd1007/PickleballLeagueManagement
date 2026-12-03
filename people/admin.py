from django.contrib import admin

from people.models import Player


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = (
        "display_name",
        "organization",
        "contact_email",
        "status",
        "created_at",
    )
    list_filter = ("organization", "status")
    search_fields = ("display_name", "contact_email", "contact_phone")
    readonly_fields = ("created_at", "updated_at")
