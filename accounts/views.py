from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.forms import InvitationAcceptanceForm, StaffInvitationForm
from accounts.models import Membership, Organization, StaffInvitation
from accounts.services import (
    accept_staff_invitation,
    create_staff_invitation,
    revoke_staff_invitation,
    revoke_staff_membership,
)


def _owner_membership(user, organization_id):
    try:
        return Membership.objects.get(
            organization_id=organization_id,
            user=user,
            role=Membership.Role.OWNER,
            status=Membership.Status.ACTIVE,
        )
    except Membership.DoesNotExist as exc:
        raise Http404 from exc


@login_required
def manage_staff(request, organization_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        memberships__user=request.user,
        memberships__role=Membership.Role.OWNER,
        memberships__status=Membership.Status.ACTIVE,
    )
    form = StaffInvitationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            invitation, raw_token = create_staff_invitation(
                _owner_membership(request.user, organization.id).id,
                form.cleaned_data["email"],
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
        else:
            invite_url = (
                request.build_absolute_uri(
                    reverse(
                        "staff-invitation-accept",
                        kwargs={"invitation_id": invitation.id},
                    )
                )
                + f"#{raw_token}"
            )
            send_mail(
                subject=f"Staff invitation — {organization.name}",
                message=(
                    f"You have been invited to help administer {organization.name}.\n\n"
                    f"Open this secure invitation link: {invite_url}\n\n"
                    "This link expires in seven days and can be used once."
                ),
                from_email=None,
                recipient_list=[invitation.email],
                fail_silently=False,
            )
            messages.success(request, f"Invitation sent to {invitation.email}.")
            return redirect(
                "organization-dashboard", organization_id=organization.id
            )

    return render(
        request,
        "accounts/manage_staff.html",
        {
            "organization": organization,
            "form": form,
            "memberships": Membership.objects.filter(
                organization=organization,
                status=Membership.Status.ACTIVE,
            ).select_related("user"),
            "invitations": StaffInvitation.objects.filter(
                organization=organization,
                status=StaffInvitation.Status.PENDING,
            ),
        },
    )


@login_required
@require_POST
def revoke_invitation(request, organization_id, invitation_id):
    membership = _owner_membership(request.user, organization_id)
    try:
        revoke_staff_invitation(membership.id, invitation_id)
    except StaffInvitation.DoesNotExist as exc:
        raise Http404 from exc
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "The staff invitation was revoked.")
    return redirect("manage-staff", organization_id=organization_id)


@login_required
@require_POST
def revoke_membership_view(request, organization_id, membership_id):
    actor = _owner_membership(request.user, organization_id)
    try:
        revoke_staff_membership(actor.id, membership_id)
    except Membership.DoesNotExist as exc:
        raise Http404 from exc
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Staff access was revoked.")
    return redirect("manage-staff", organization_id=organization_id)


def accept_staff_invitation_view(request, invitation_id):
    invitation = get_object_or_404(StaffInvitation, pk=invitation_id)
    form = InvitationAcceptanceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not request.user.is_authenticated:
            form.add_error(None, "Sign in with the invited email before accepting.")
        else:
            try:
                accept_staff_invitation(
                    invitation.id,
                    form.cleaned_data["token"],
                    request.user,
                )
            except ValidationError as exc:
                form.add_error(None, exc.message)
            else:
                return redirect("staff-dashboard")
    return render(
        request,
        "accounts/invitation_accept.html",
        {
            "form": form,
            "invitation": invitation,
            "is_authenticated": request.user.is_authenticated,
            "login_url": reverse("account_login")
            + "?next="
            + reverse(
                "staff-invitation-accept",
                kwargs={"invitation_id": invitation.id},
            ),
        },
    )
