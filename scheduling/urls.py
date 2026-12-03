from django.urls import path

from scheduling import views


urlpatterns = [
    path("staff/events/<uuid:event_id>/schedule/", views.manage, name="schedule-manage"),
    path("staff/events/<uuid:event_id>/schedule/sessions/new/", views.session_form, name="schedule-session-add"),
    path("staff/events/<uuid:event_id>/schedule/sessions/<int:session_id>/", views.session_form, name="schedule-session-edit"),
    path("staff/events/<uuid:event_id>/schedule/sessions/<int:session_id>/cancel/", views.cancel_session, name="schedule-session-cancel"),
    path("staff/events/<uuid:event_id>/schedule/preview/", views.preview, name="schedule-preview"),
    path("staff/events/<uuid:event_id>/schedule/<int:version_id>/publish/", views.publish, name="schedule-publish"),
    path("staff/events/<uuid:event_id>/schedule/matches/<int:match_id>/move/", views.reschedule, name="schedule-match-move"),
]
