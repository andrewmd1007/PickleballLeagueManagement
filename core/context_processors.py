from accounts.models import Membership


def staff_navigation(request):
    user = request.user
    return {
        "can_access_staff_workspace": user.is_authenticated
        and user.organization_memberships.filter(
            status=Membership.Status.ACTIVE,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).exists(),
    }
