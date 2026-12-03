from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404

from accounts.models import Membership, Organization
from core.services import record_audit
from people.models import Player


def staff_organization(actor, organization_id):
    return get_object_or_404(
        Organization,
        pk=organization_id,
        memberships__user=actor,
        memberships__status=Membership.Status.ACTIVE,
        memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    )


@transaction.atomic
def merge_unused_duplicate(actor, organization_id, keep_id, retire_id, reason):
    organization = staff_organization(actor, organization_id)
    Organization.objects.select_for_update().get(pk=organization.id)
    staff_organization(actor, organization_id)
    if keep_id == retire_id:
        raise ValidationError("Choose two distinct directory profiles.")
    profiles = {
        player.id: player
        for player in Player.objects.select_for_update().filter(
            organization=organization, status=Player.Status.ACTIVE, id__in=[keep_id, retire_id],
        ).order_by("id")
    }
    if len(profiles) != 2:
        raise ValidationError("Choose active profiles from this organization.")
    keep, retire = profiles[keep_id], profiles[retire_id]
    reason = reason.strip()
    if not reason or len(reason) > 500:
        raise ValidationError("Record a merge reason of up to 500 characters.")
    if retire.linked_user_id or any([
        retire.event_registrations.exists(),
        retire.event_teams.exists(),
        retire.matchparticipant_set.exists(),
        retire.claim_requests.exists(),
        retire.claim_invitations.exists(),
    ]):
        raise ValidationError("Keep both profiles when the duplicate has an account or competition history.")
    same_email = bool(retire.contact_email and retire.contact_email.casefold() == keep.contact_email.casefold())
    if not same_email and keep.display_name.casefold() != retire.display_name.casefold():
        raise ValidationError("Review the identity first. The names and emails differ.")
    for field in ("contact_email", "contact_phone"):
        current = getattr(keep, field)
        previous = getattr(retire, field)
        if current and previous and current.casefold() != previous.casefold():
            raise ValidationError("Resolve conflicting contact details before merging.")
        if not current:
            setattr(keep, field, previous)
        setattr(retire, field, "")
    keep.save(update_fields=["contact_email", "contact_phone", "updated_at"])
    retire.status = Player.Status.INACTIVE
    retire.save(update_fields=["contact_email", "contact_phone", "status", "updated_at"])
    record_audit(
        organization_id=organization.id, actor_id=actor.id,
        action="directory.duplicate_retired", entity_type="player", entity_id=keep.id,
        details={"retired": str(retire.id), "reason": reason},
    )
    return keep
