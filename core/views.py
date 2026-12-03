from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, connection
from django.db.models import F, Q
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.shortcuts import get_object_or_404, render

from accounts.models import Membership, Organization
from competitions.forms import AccessCodeForm
from competitions.models import Registration
from competitions.services import _verified_email
from people.models import Player
from venues.models import Court


def home(request):
    return render(
        request,
        "core/home.html",
        {"access_form": AccessCodeForm()},
    )


@login_required(login_url="account_login")
@require_GET
@never_cache
def player_home(request):
    registrations = Registration.objects.filter(
        player__linked_user=request.user,
        player__organization_id=F("event__organization_id"),
        player__status=Player.Status.ACTIVE,
        status__in=[Registration.Status.PENDING, Registration.Status.WAITLISTED, Registration.Status.CONFIRMED],
    ).select_related("event__organization")
    if not _verified_email(request.user):
        registrations = registrations.filter(
            Q(password_approval_requested=True, status__in=[Registration.Status.PENDING, Registration.Status.WAITLISTED])
            | Q(approved_password_account=request.user, status=Registration.Status.CONFIRMED)
        )
    return render(request, "core/player_home.html", {
        "registrations": registrations.order_by("-registered_at", "id"),
    })


@login_required
def staff_dashboard(request):
    organizations = Organization.objects.filter(
        memberships__user=request.user,
        memberships__status=Membership.Status.ACTIVE,
        memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    ).distinct()
    if not organizations.exists():
        raise Http404
    return render(
        request, "core/staff_dashboard.html", {"organizations": organizations}
    )


@login_required
def organization_dashboard(request, organization_id):
    organization = get_object_or_404(
        Organization.objects.filter(
            memberships__user=request.user,
            memberships__status=Membership.Status.ACTIVE,
            memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).distinct(),
        pk=organization_id,
    )
    return render(
        request,
        "core/organization_dashboard.html",
        {
            "organization": organization,
            "courts": Court.objects.filter(organization=organization),
            "players": Player.objects.filter(organization=organization),
            "is_owner": Membership.objects.filter(
                organization=organization,
                user=request.user,
                role=Membership.Role.OWNER,
                status=Membership.Status.ACTIVE,
            ).exists(),
        },
    )


@require_GET
@never_cache
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})
