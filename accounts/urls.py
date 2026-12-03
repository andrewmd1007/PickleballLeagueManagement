from django.urls import path

from accounts import views

urlpatterns = [
    path(
        "staff/organizations/<uuid:organization_id>/staff/",
        views.manage_staff,
        name="manage-staff",
    ),
    path(
        "staff/organizations/<uuid:organization_id>/staff/<uuid:membership_id>/revoke/",
        views.revoke_membership_view,
        name="revoke-staff-membership",
    ),
    path(
        "staff/organizations/<uuid:organization_id>/invitations/<uuid:invitation_id>/revoke/",
        views.revoke_invitation,
        name="revoke-staff-invitation",
    ),
    path(
        "staff/invitations/<uuid:invitation_id>/",
        views.accept_staff_invitation_view,
        name="staff-invitation-accept",
    ),
]
