import hmac
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import Membership, Organization, StaffInvitation, User
from accounts.tokens import digest_token, generate_invitation_token
from core.services import record_audit


@transaction.atomic
def revoke_membership(membership_id):
    membership = Membership.objects.select_related("organization").get(
        pk=membership_id
    )
    Organization.objects.select_for_update().get(pk=membership.organization_id)
    membership = Membership.objects.select_for_update().get(pk=membership_id)

    if membership.status == Membership.Status.REVOKED:
        return membership

    if membership.role == Membership.Role.OWNER:
        active_owners = Membership.objects.filter(
            organization_id=membership.organization_id,
            role=Membership.Role.OWNER,
            status=Membership.Status.ACTIVE,
        ).count()
        if active_owners <= 1:
            raise ValidationError("The final active owner cannot be revoked.")

    membership.status = Membership.Status.REVOKED
    membership.revoked_at = timezone.now()
    membership.save(update_fields=["status", "revoked_at"])
    return membership


@transaction.atomic
def create_staff_invitation(actor_membership_id, email):
    actor_membership = Membership.objects.select_related("organization").get(
        pk=actor_membership_id
    )
    Organization.objects.select_for_update().get(pk=actor_membership.organization_id)
    actor_membership = Membership.objects.select_for_update().get(
        pk=actor_membership_id
    )
    if (
        actor_membership.status != Membership.Status.ACTIVE
        or actor_membership.role != Membership.Role.OWNER
    ):
        raise ValidationError("Only an active organization owner can invite staff.")

    normalized_email = User.objects.normalize_email(email).strip().lower()
    if Membership.objects.filter(
        organization_id=actor_membership.organization_id,
        user__email__iexact=normalized_email,
        status=Membership.Status.ACTIVE,
    ).exists():
        raise ValidationError("This person is already an active organization member.")
    pending_invitation = StaffInvitation.objects.select_for_update().filter(
        organization_id=actor_membership.organization_id,
        email__iexact=normalized_email,
        status=StaffInvitation.Status.PENDING,
    ).first()
    if pending_invitation and pending_invitation.expires_at <= timezone.now():
        pending_invitation.status = StaffInvitation.Status.REVOKED
        pending_invitation.revoked_at = timezone.now()
        pending_invitation.save(update_fields=["status", "revoked_at"])
        pending_invitation = None
    if pending_invitation:
        raise ValidationError("A pending invitation already exists for this email.")

    raw_token = generate_invitation_token()
    invitation = StaffInvitation.objects.create(
        organization_id=actor_membership.organization_id,
        email=normalized_email,
        role=Membership.Role.ADMIN,
        token_hash=digest_token(raw_token),
        expires_at=timezone.now() + timedelta(days=7),
        invited_by=actor_membership.user,
    )
    record_audit(
        organization_id=invitation.organization_id,
        actor_id=actor_membership.user_id,
        action="staff_invitation.created",
        entity_type="staff_invitation",
        entity_id=invitation.id,
    )
    return invitation, raw_token


@transaction.atomic
def accept_staff_invitation(invitation_id, raw_token, user):
    invitation = StaffInvitation.objects.select_related("organization").get(
        pk=invitation_id
    )
    Organization.objects.select_for_update().get(pk=invitation.organization_id)
    invitation = StaffInvitation.objects.select_for_update().get(pk=invitation_id)

    if not user.is_authenticated or not user.is_active:
        raise ValidationError("Sign in with an active account to accept this invitation.")
    if invitation.status != StaffInvitation.Status.PENDING:
        raise ValidationError("This staff invitation is no longer active.")
    if invitation.expires_at <= timezone.now():
        raise ValidationError("This staff invitation has expired.")
    if not hmac.compare_digest(invitation.token_hash, digest_token(raw_token)):
        raise ValidationError("This staff invitation is invalid.")
    if user.email.casefold() != invitation.email.casefold():
        raise ValidationError("Sign in with the email address that received this invite.")
    if not EmailAddress.objects.filter(
        user=user, email__iexact=invitation.email, verified=True
    ).exists():
        raise ValidationError("Verify the invited email address before accepting.")
    if Membership.objects.filter(
        organization=invitation.organization, user=user
    ).exists():
        raise ValidationError("This account already has an organization membership.")

    membership = Membership.objects.create(
        organization=invitation.organization,
        user=user,
        role=invitation.role,
    )
    invitation.status = StaffInvitation.Status.ACCEPTED
    invitation.accepted_by = user
    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["status", "accepted_by", "accepted_at"])
    record_audit(
        organization_id=invitation.organization_id,
        actor_id=user.id,
        action="staff_invitation.accepted",
        entity_type="staff_invitation",
        entity_id=invitation.id,
    )
    return membership


@transaction.atomic
def revoke_staff_invitation(actor_membership_id, invitation_id):
    actor_membership = Membership.objects.select_related("organization").get(
        pk=actor_membership_id
    )
    Organization.objects.select_for_update().get(pk=actor_membership.organization_id)
    actor_membership = Membership.objects.select_for_update().get(
        pk=actor_membership_id
    )
    invitation = StaffInvitation.objects.select_for_update().get(
        pk=invitation_id,
        organization_id=actor_membership.organization_id,
    )
    if (
        actor_membership.status != Membership.Status.ACTIVE
        or actor_membership.role != Membership.Role.OWNER
    ):
        raise ValidationError("Only an active organization owner can revoke invites.")
    if invitation.status != StaffInvitation.Status.PENDING:
        raise ValidationError("Only a pending staff invitation can be revoked.")

    invitation.status = StaffInvitation.Status.REVOKED
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["status", "revoked_at"])
    record_audit(
        organization_id=invitation.organization_id,
        actor_id=actor_membership.user_id,
        action="staff_invitation.revoked",
        entity_type="staff_invitation",
        entity_id=invitation.id,
    )
    return invitation


@transaction.atomic
def revoke_staff_membership(actor_membership_id, target_membership_id):
    actor = Membership.objects.select_related("organization").get(
        pk=actor_membership_id
    )
    Organization.objects.select_for_update().get(pk=actor.organization_id)
    actor = Membership.objects.select_for_update().get(pk=actor_membership_id)
    target = Membership.objects.select_for_update().get(
        pk=target_membership_id,
        organization_id=actor.organization_id,
    )
    if actor.status != Membership.Status.ACTIVE or actor.role != Membership.Role.OWNER:
        raise ValidationError("Only an active organization owner can revoke staff.")
    if target.status == Membership.Status.REVOKED:
        return target
    membership = revoke_membership(target.id)
    record_audit(
        organization_id=actor.organization_id,
        actor_id=actor.user_id,
        action="staff_membership.revoked",
        entity_type="membership",
        entity_id=membership.id,
    )
    return membership
