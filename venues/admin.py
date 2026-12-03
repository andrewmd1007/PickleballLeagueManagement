from django.contrib import admin

from venues.models import Court


@admin.register(Court)
class CourtAdmin(admin.ModelAdmin):
    list_display = ("label", "organization", "is_active", "created_at")
    list_filter = ("organization", "is_active")
    search_fields = ("label", "organization__name")
    readonly_fields = ("created_at",)
