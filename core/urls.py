from django.urls import path

from core import views
from people.views import merge_duplicate

urlpatterns = [
    path("", views.home, name="home"),
    path("players/", views.player_home, name="player-home"),
    path("healthz/", views.health, name="health"),
    path("staff/organizations/<uuid:organization_id>/directory/merge/", merge_duplicate, name="directory-merge"),
    path("staff/", views.staff_dashboard, name="staff-dashboard"),
    path(
        "staff/organizations/<uuid:organization_id>/",
        views.organization_dashboard,
        name="organization-dashboard",
    ),
]
