from django.urls import path

from results import views

urlpatterns = [
    path("events/<uuid:event_id>/schedule.csv", views.schedule_csv, name="published-schedule-csv"),
    path("events/<uuid:event_id>/courts/", views.court_schedule, name="court-schedule"),
    path("events/<uuid:event_id>/matches/<int:fixture_id>/score/", views.score_match, name="score-match"),
    path("events/<uuid:event_id>/standings/", views.standings, name="event-standings"),
    path("events/<uuid:event_id>/scores.csv", views.scores_csv, name="event-scores-csv"),
    path("events/<uuid:event_id>/standings.csv", views.standings_csv, name="event-standings-csv"),
]
