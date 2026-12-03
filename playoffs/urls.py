from django.urls import path

from playoffs import views

urlpatterns = [
    path("staff/events/<uuid:event_id>/playoffs/", views.manage, name="playoff-manage"),
    path("staff/events/<uuid:event_id>/playoffs/allocate/", views.allocate, name="playoff-allocate"),
    path("events/<uuid:event_id>/bracket/", views.bracket, name="playoff-bracket"),
]
