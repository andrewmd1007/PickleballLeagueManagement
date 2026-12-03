import hmac
import hashlib
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Membership, Organization, User
from accounts.tokens import digest_token, generate_access_code, generate_invitation_token
from competitions.models import (
    AccessToken,
    CompetitionFormat,
    AccessCodeRateLimit,
    ClaimInvitation,
    Event,
    EventTemplate,
    PlayerClaimRequest,
    Registration,
    Team,
    TeamInvitation,
    TeamMember,
)
from core.services import record_audit
from people.models import Player


def _verified_email(user):
    return EmailAddress.objects.filter(
        user=user, email__iexact=user.email, verified=True
    ).exists()


def _active_membership(membership_id, organization_id, owner_only=False):
    membership = Membership.objects.select_related("organization").get(
        pk=membership_id,
        organization_id=organization_id,
        status=Membership.Status.ACTIVE,
    )
    allowed_roles = [Membership.Role.OWNER]
    if not owner_only:
        allowed_roles.append(Membership.Role.ADMIN)
    if membership.role not in allowed_roles:
        raise ValidationError("You do not have permission to manage this organization.")
    return membership


def _registration_open(event):
    if not event.registration_is_open:
        raise ValidationError("Registration is not open for this event.")


def _active_registration_count(event, exclude_registration_id=None):
    registrations = event.registrations.filter(
        status__in=[Registration.Status.CONFIRMED, Registration.Status.PENDING]
    )
    if exclude_registration_id is not None:
        registrations = registrations.exclude(pk=exclude_registration_id)
    return registrations.count()


@transaction.atomic
def transition_event(event_id, membership_id, new_status, reason=""):
    event = Event.objects.select_related("organization").get(pk=event_id)
    membership = _active_membership(membership_id, event.organization_id)
    event = Event.objects.select_for_update().get(pk=event_id)

    allowed_transitions = {
        Event.Status.DRAFT: {Event.Status.REGISTRATION_OPEN, Event.Status.CANCELLED},
        Event.Status.REGISTRATION_OPEN: {
            Event.Status.REGISTRATION_CLOSED,
            Event.Status.CANCELLED,
        },
        Event.Status.REGISTRATION_CLOSED: {
            Event.Status.REGISTRATION_OPEN,
            Event.Status.CANCELLED,
            Event.Status.ARCHIVED,
        },
        Event.Status.SCHEDULED: {Event.Status.COMPLETED},
        Event.Status.COMPLETED: {Event.Status.SCHEDULED, Event.Status.ARCHIVED},
        Event.Status.CANCELLED: {Event.Status.ARCHIVED},
        Event.Status.ARCHIVED: set(),
    }
    if new_status not in allowed_transitions[event.status]:
        raise ValidationError(
            f"Cannot move an event from {event.get_status_display()} to "
            f"{Event.Status(new_status).label}."
        )
    previous_status = event.status
    reason = reason.strip()
    if len(reason) > 500:
        raise ValidationError("Use a reason of up to 500 characters.")
    if previous_status == Event.Status.COMPLETED:
        if new_status == Event.Status.SCHEDULED and not reason:
            raise ValidationError("Enter a reason to reopen this event.")
        if new_status == Event.Status.ARCHIVED and membership.role != Membership.Role.OWNER:
            raise ValidationError("Only an organization owner can archive a completed event.")
    if new_status == Event.Status.COMPLETED:
        _validate_closeout(event)
    event.status = new_status
    event.save(update_fields=["status", "updated_at"])
    record_audit(
        organization_id=event.organization_id,
        event_id=event.id,
        actor_id=membership.user_id,
        action="event.status_changed",
        entity_type="event",
        entity_id=event.id,
        details={"previous_status": previous_status, "status": new_status, "reason": reason},
    )
    return event


def _validate_closeout(event):
    from playoffs.models import Bracket
    from playoffs.services import bracket_rows
    from scheduling.services import published_matches

    matches = published_matches(event)
    if not matches.exists() or matches.filter(fixture__scorecard__official__isnull=True).exists():
        raise ValidationError("Record an official outcome for every published match before completing the event.")
    if event.competition_format in {CompetitionFormat.BRACKET, CompetitionFormat.HYBRID}:
        bracket = Bracket.objects.filter(event=event).first()
        if bracket is None:
            raise ValidationError("Publish and finish the playoff bracket before completing the event.")
        for row in bracket_rows(bracket):
            if row["bye"]:
                continue
            if not row["score"] or row["score"].winner is None:
                raise ValidationError("Record a winner for every playoff match before completing the event.")


@transaction.atomic
def register_player(event_id, player_id, user, admin_membership_id=None, *, request_staff_approval=False):
    event = Event.objects.select_related("organization").get(pk=event_id)
    event = Event.objects.select_for_update().get(pk=event_id)
    player = Player.objects.select_for_update().get(pk=player_id)

    if player.organization_id != event.organization_id:
        raise ValidationError("This player does not belong to the event organization.")
    if player.status != Player.Status.ACTIVE:
        raise ValidationError("Inactive players cannot register.")
    if admin_membership_id is None:
        if not user.is_authenticated or not user.is_active or player.linked_user_id != user.id:
            raise ValidationError("You can register only your own player profile.")
        if request_staff_approval:
            if not user.has_usable_password():
                raise ValidationError("Set a password before requesting staff approval.")
        elif not _verified_email(user):
            raise ValidationError("Verify your email address before registering.")
        if event.registration_mode == Event.RegistrationMode.ADMIN_ONLY:
            raise ValidationError("This event uses administrator-managed registration.")
        _registration_open(event)
    else:
        _active_membership(admin_membership_id, event.organization_id)
        if event.status in {Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED, Event.Status.CANCELLED}:
            raise ValidationError("This event is not accepting roster changes.")

    if Registration.objects.filter(event=event, player=player).exists():
        raise ValidationError("This player already has a registration for this event.")

    at_capacity = (
        event.max_players is not None
        and _active_registration_count(event) >= event.max_players
    )
    if at_capacity and not event.waitlist_enabled:
        raise ValidationError("This event has reached its registration capacity.")

    if at_capacity:
        status = Registration.Status.WAITLISTED
    elif (
        admin_membership_id is None
        and (request_staff_approval or event.registration_mode == Event.RegistrationMode.APPROVAL)
    ):
        status = Registration.Status.PENDING
    else:
        status = Registration.Status.CONFIRMED

    try:
        with transaction.atomic():
            return Registration.objects.create(
                event=event,
                player=player,
                status=status,
                created_by=user if user.is_authenticated else None,
                password_approval_requested=admin_membership_id is None and request_staff_approval,
            )
    except IntegrityError as exc:
        raise ValidationError(
            "This player already has a registration for this event."
        ) from exc


@transaction.atomic
def review_registration(membership_id, registration_id, status, *, identity_confirmed=False):
    registration = Registration.objects.select_related("event").get(pk=registration_id)
    membership = _active_membership(membership_id, registration.event.organization_id)
    event = Event.objects.select_for_update().get(pk=registration.event_id)
    registration = Registration.objects.select_for_update().get(pk=registration_id)
    if event.status in {Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.CANCELLED, Event.Status.ARCHIVED}:
        raise ValidationError("This event is not accepting roster changes.")
    if registration.status not in {
        Registration.Status.PENDING,
        Registration.Status.WAITLISTED,
    }:
        raise ValidationError("Only pending or waitlisted registrations can be reviewed.")
    if status not in {
        Registration.Status.CONFIRMED,
        Registration.Status.WITHDRAWN,
    }:
        raise ValidationError("Choose confirmed or withdrawn as the review outcome.")
    if status == Registration.Status.CONFIRMED:
        if (
            event.max_players is not None
            and _active_registration_count(event, registration.id) >= event.max_players
        ):
            raise ValidationError("The event is full; this registration cannot be promoted.")
    if status == Registration.Status.CONFIRMED and registration.password_approval_requested:
        if not identity_confirmed:
            raise ValidationError("Confirm the player's identity before approving this request.")
        player = Player.objects.select_for_update().get(pk=registration.player_id)
        account = registration.created_by
        if (
            account is None or not account.is_active or not account.has_usable_password()
            or player.linked_user_id != account.id or player.status != Player.Status.ACTIVE
            or player.organization_id != event.organization_id
        ):
            raise ValidationError("This request no longer matches an active player account.")
        registration.approved_password_account = account
    previous_status = registration.status
    registration.status = status
    registration.save(update_fields=["status", "approved_password_account"])
    record_audit(
        organization_id=event.organization_id,
        event_id=event.id,
        actor_id=membership.user_id,
        action="registration.reviewed",
        entity_type="registration",
        entity_id=registration.id,
        details={
            "previous_status": previous_status, "status": status,
            "password_account_approved": registration.approved_password_account_id is not None,
        },
    )
    return registration


def has_approved_password_enrollment(user, event):
    return user.is_authenticated and user.is_active and Registration.objects.filter(
        event=event, status=Registration.Status.CONFIRMED,
        approved_password_account=user, player__linked_user=user,
        player__organization_id=event.organization_id, player__status=Player.Status.ACTIVE,
    ).exists()


@transaction.atomic
def create_team(membership_id, event_id, player_ids, team_name=""):
    event = Event.objects.select_related("organization").get(pk=event_id)
    _active_membership(membership_id, event.organization_id)
    event = Event.objects.select_for_update().get(pk=event_id)
    if event.status in {Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED, Event.Status.CANCELLED}:
        raise ValidationError("Teams cannot be changed for this event.")
    if event.pairing_mode == "individual_scramble":
        raise ValidationError("Individual Scramble does not use fixed teams.")
    if len(player_ids) != 2 or len(set(player_ids)) != 2:
        raise ValidationError("A fixed team must contain two distinct players.")

    registrations = list(
        Registration.objects.select_for_update()
        .filter(
            event=event,
            player_id__in=player_ids,
            status=Registration.Status.CONFIRMED,
        )
        .select_related("player")
    )
    if len(registrations) != 2:
        raise ValidationError("Both players must be confirmed event participants.")
    if TeamMember.objects.filter(event=event, player_id__in=player_ids).exists():
        raise ValidationError("A player can belong to only one team in this event.")

    try:
        with transaction.atomic():
            team = Team.objects.create(event=event, name=team_name.strip())
            members = [
                TeamMember(event=event, team=team, player=registration.player)
                for registration in registrations
            ]
            for member in members:
                member.full_clean()
            TeamMember.objects.bulk_create(members)
    except IntegrityError as exc:
        raise ValidationError(
            "One or more players have already been assigned to a team."
        ) from exc
    return team


@transaction.atomic
def invite_partner(event_id, user, email):
    event = Event.objects.select_related("organization").get(pk=event_id)
    event = Event.objects.select_for_update().get(pk=event_id)
    if event.pairing_mode == "individual_scramble":
        raise ValidationError("Individual Scramble does not use fixed partners.")
    if event.registration_mode != Event.RegistrationMode.SELF_SERVICE:
        raise ValidationError(
            "Partner invitations are available only for self-service registration."
        )
    _registration_open(event)
    if not _verified_email(user):
        raise ValidationError("Verify your email address before inviting a partner.")
    player = Player.objects.filter(
        organization=event.organization, linked_user=user, status=Player.Status.ACTIVE
    ).first()
    if player is None:
        raise ValidationError("Register as a player before inviting a partner.")
    registration = Registration.objects.filter(
        event=event,
        player=player,
        status=Registration.Status.CONFIRMED,
    ).exists()
    if not registration:
        raise ValidationError("Your event registration must be confirmed first.")
    invited_email = User.objects.normalize_email(email).strip().lower()
    if invited_email == user.email.casefold():
        raise ValidationError("Invite a different email address as your partner.")
    current_membership = (
        TeamMember.objects.select_related("team")
        .filter(event=event, player=player)
        .first()
    )
    if current_membership:
        team = Team.objects.select_for_update().get(pk=current_membership.team_id)
        if team.members.count() != 1:
            raise ValidationError("You are already on a complete team in this event.")
        pending = TeamInvitation.objects.select_for_update().filter(
            team=team,
            status=TeamInvitation.Status.PENDING,
        ).first()
        if pending and pending.expires_at > timezone.now():
            raise ValidationError("A partner invitation is already pending.")
        if pending:
            pending.status = TeamInvitation.Status.REVOKED
            pending.save(update_fields=["status"])
    else:
        team = Team.objects.create(event=event, name=player.display_name)
        TeamMember.objects.create(event=event, team=team, player=player)

    raw_token = generate_invitation_token()
    invitation = TeamInvitation.objects.create(
        team=team,
        email=invited_email,
        token_hash=digest_token(raw_token),
        expires_at=timezone.now() + timedelta(days=7),
        created_by=user,
    )
    return invitation, raw_token


@transaction.atomic
def accept_team_invitation(invitation_id, raw_token, user):
    invitation = TeamInvitation.objects.select_related(
        "team__event__organization"
    ).get(pk=invitation_id)
    event = Event.objects.select_for_update().get(pk=invitation.team.event_id)
    invitation = TeamInvitation.objects.select_for_update().get(pk=invitation_id)
    team = Team.objects.select_for_update().get(pk=invitation.team_id)
    if not user.is_authenticated or not user.is_active or not _verified_email(user):
        raise ValidationError("Sign in and verify your email before accepting this invite.")
    if invitation.status != TeamInvitation.Status.PENDING:
        raise ValidationError("This partner invitation is no longer active.")
    if invitation.expires_at <= timezone.now():
        raise ValidationError("This partner invitation has expired.")
    if not hmac.compare_digest(invitation.token_hash, digest_token(raw_token)):
        raise ValidationError("This partner invitation is invalid.")
    if user.email.casefold() != invitation.email.casefold():
        raise ValidationError("Sign in with the email address that received this invite.")
    if not event.registration_is_open:
        raise ValidationError("Registration is not open for this event.")
    if event.registration_mode != Event.RegistrationMode.SELF_SERVICE:
        raise ValidationError("This event requires staff to assign team partners.")
    if team.members.count() != 1:
        raise ValidationError("This team no longer has an open partner spot.")

    player, _ = Player.objects.get_or_create(
        organization=event.organization,
        linked_user=user,
        defaults={
            "display_name": user.get_full_name().strip()
            or user.email.split("@", 1)[0],
        },
    )
    if player.status != Player.Status.ACTIVE:
        raise ValidationError("Inactive player profiles cannot join this team.")
    if TeamMember.objects.filter(event=event, player=player).exists():
        raise ValidationError("This player is already assigned to a team in this event.")
    registration, created = Registration.objects.get_or_create(
        event=event,
        player=player,
        defaults={
            "status": Registration.Status.CONFIRMED,
            "created_by": user,
        },
    )
    if not created and registration.status != Registration.Status.CONFIRMED:
        raise ValidationError("This player does not have a confirmed registration.")
    if (
        event.max_players is not None
        and _active_registration_count(event) > event.max_players
    ):
        raise ValidationError("The event has reached its registration capacity.")
    TeamMember.objects.create(event=event, team=team, player=player)
    team.name = f"{team.name} / {player.display_name}"
    team.save(update_fields=["name"])
    invitation.status = TeamInvitation.Status.ACCEPTED
    invitation.save(update_fields=["status"])
    return team


@transaction.atomic
def request_player_claim(event_id, player_id, user):
    event = Event.objects.get(pk=event_id)
    if event.registration_mode == Event.RegistrationMode.ADMIN_ONLY:
        raise ValidationError("This event uses administrator-managed registration.")
    _registration_open(event)
    player = Player.objects.select_for_update().get(
        pk=player_id, organization_id=event.organization_id
    )
    if player.status != Player.Status.ACTIVE or player.linked_user_id is not None:
        raise ValidationError("This roster entry is not available to claim.")
    if not Registration.objects.filter(
        event=event,
        player=player,
    ).exclude(status=Registration.Status.WITHDRAWN).exists():
        raise ValidationError("This player is not on the event roster.")
    if not user.is_authenticated or not _verified_email(user):
        raise ValidationError("Sign in and verify your email before requesting a claim.")
    if Player.objects.filter(
        organization=event.organization, linked_user=user
    ).exists():
        raise ValidationError("This account already has a player profile here.")
    try:
        with transaction.atomic():
            claim = PlayerClaimRequest.objects.create(player=player, user=user)
    except IntegrityError as exc:
        raise ValidationError(
            "A claim request for this roster entry is already pending."
        ) from exc
    return claim


@transaction.atomic
def resolve_player_claim(membership_id, claim_id, approve, reason=""):
    claim = PlayerClaimRequest.objects.select_related("player", "user").get(
        pk=claim_id
    )
    membership = _active_membership(membership_id, claim.player.organization_id)
    claim = PlayerClaimRequest.objects.select_for_update().get(pk=claim_id)
    if claim.status != PlayerClaimRequest.Status.PENDING:
        raise ValidationError("This player claim has already been resolved.")
    now = timezone.now()
    if approve:
        player = Player.objects.select_for_update().get(pk=claim.player_id)
        if not claim.user.is_active or not _verified_email(claim.user):
            raise ValidationError(
                "The claimant must have an active account with a verified email."
            )
        if player.linked_user_id is not None:
            raise ValidationError("This roster entry has already been claimed.")
        if Player.objects.filter(
            organization_id=player.organization_id,
            linked_user=claim.user,
        ).exclude(pk=player.pk).exists():
            raise ValidationError("This account already has a profile in this directory.")
        player.linked_user = claim.user
        player.save(update_fields=["linked_user", "updated_at"])
        claim.status = PlayerClaimRequest.Status.APPROVED
    else:
        claim.status = PlayerClaimRequest.Status.DECLINED
    claim.resolved_at = now
    claim.resolved_by_id = membership.user_id
    claim.resolution_reason = reason.strip()
    claim.save(
        update_fields=[
            "status",
            "resolved_at",
            "resolved_by",
            "resolution_reason",
        ]
    )
    record_audit(
        organization_id=membership.organization_id,
        actor_id=membership.user_id,
        action="player_claim.reviewed",
        entity_type="player_claim",
        entity_id=claim.id,
        details={"status": claim.status},
    )
    return claim


@transaction.atomic
def create_claim_invitation(membership_id, player_id, email=""):
    player = Player.objects.select_related("organization").get(pk=player_id)
    membership = _active_membership(membership_id, player.organization_id)
    player = Player.objects.select_for_update().get(pk=player_id)
    if player.linked_user_id is not None:
        raise ValidationError("This roster entry is already linked to an account.")
    if player.status != Player.Status.ACTIVE:
        raise ValidationError("Inactive roster entries cannot be claimed.")
    pending_invitation = ClaimInvitation.objects.select_for_update().filter(
        player=player, status=ClaimInvitation.Status.PENDING
    ).first()
    if pending_invitation and pending_invitation.expires_at <= timezone.now():
        pending_invitation.status = ClaimInvitation.Status.REVOKED
        pending_invitation.save(update_fields=["status"])
        pending_invitation = None
    if pending_invitation:
        raise ValidationError("A claim invitation is already pending for this player.")
    if PlayerClaimRequest.objects.filter(
        player=player, status=PlayerClaimRequest.Status.PENDING
    ).exists():
        raise ValidationError("A claim request is already pending for this player.")
    raw_token = generate_invitation_token()
    invitation = ClaimInvitation.objects.create(
        player=player,
        email=User.objects.normalize_email(email).strip().lower(),
        token_hash=digest_token(raw_token),
        expires_at=timezone.now() + timedelta(days=7),
        created_by_id=membership.user_id,
    )
    return invitation, raw_token


@transaction.atomic
def accept_claim_invitation(invitation_id, raw_token, user):
    invitation = ClaimInvitation.objects.select_related("player").get(pk=invitation_id)
    Organization.objects.select_for_update().get(
        pk=invitation.player.organization_id
    )
    invitation = ClaimInvitation.objects.select_for_update().get(pk=invitation_id)
    player = Player.objects.select_for_update().get(pk=invitation.player_id)
    if not user.is_authenticated or not user.is_active or not _verified_email(user):
        raise ValidationError("Sign in and verify your email before claiming this profile.")
    if invitation.status != ClaimInvitation.Status.PENDING:
        raise ValidationError("This player claim invitation is no longer active.")
    if invitation.expires_at <= timezone.now():
        raise ValidationError("This player claim invitation has expired.")
    if not hmac.compare_digest(invitation.token_hash, digest_token(raw_token)):
        raise ValidationError("This player claim invitation is invalid.")
    if invitation.email and user.email.casefold() != invitation.email.casefold():
        raise ValidationError("Sign in with the email address that received this invite.")
    if player.linked_user_id is not None:
        raise ValidationError("This roster entry has already been claimed.")
    if player.status != Player.Status.ACTIVE:
        raise ValidationError("Inactive roster entries cannot be claimed.")
    if Player.objects.filter(
        organization_id=player.organization_id, linked_user=user
    ).exclude(pk=player.pk).exists():
        raise ValidationError("This account already has a player profile here.")
    player.linked_user = user
    player.save(update_fields=["linked_user", "updated_at"])
    invitation.status = ClaimInvitation.Status.ACCEPTED
    invitation.accepted_by = user
    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["status", "accepted_by", "accepted_at"])
    return player


@transaction.atomic
def issue_event_access_token(event_id, membership_id, purpose):
    event = Event.objects.select_related("organization").get(pk=event_id)
    membership = _active_membership(membership_id, event.organization_id)
    event = Event.objects.select_for_update().get(pk=event_id)
    if purpose not in AccessToken.Purpose.values:
        raise ValidationError("Choose a supported access-token purpose.")
    if purpose == AccessToken.Purpose.PLAYER:
        if event.registration_mode == Event.RegistrationMode.ADMIN_ONLY:
            raise ValidationError(
                "Player access codes require self-service registration."
            )
        if not event.registration_is_open:
            raise ValidationError(
                "Player access codes require open event registration."
            )
    elif event.status not in {
        Event.Status.REGISTRATION_OPEN,
        Event.Status.REGISTRATION_CLOSED,
        Event.Status.SCHEDULED,
        Event.Status.COMPLETED,
        Event.Status.ARCHIVED,
    }:
        raise ValidationError(
            "Spectator access codes are available only for open or closed events."
        )

    AccessToken.objects.filter(
        event=event, purpose=purpose, is_active=True
    ).update(is_active=False, revoked_at=timezone.now())
    raw_token = generate_access_code()
    token = AccessToken.objects.create(
        event=event,
        purpose=purpose,
        token_hash=digest_token(raw_token),
        created_by_id=membership.user_id,
    )
    record_audit(
        organization_id=event.organization_id,
        event_id=event.id,
        actor_id=membership.user_id,
        action="event_access.issued",
        entity_type="access_token",
        entity_id=token.id,
        details={"purpose": token.purpose},
    )
    return token, raw_token


@transaction.atomic
def revoke_event_access_token(event_id, membership_id, token_id):
    event = Event.objects.select_related("organization").get(pk=event_id)
    membership = _active_membership(membership_id, event.organization_id)
    token = AccessToken.objects.select_for_update().get(
        pk=token_id, event=event, is_active=True
    )
    token.is_active = False
    token.revoked_at = timezone.now()
    token.save(update_fields=["is_active", "revoked_at"])
    record_audit(
        organization_id=event.organization_id,
        event_id=event.id,
        actor_id=membership.user_id,
        action="event_access.revoked",
        entity_type="access_token",
        entity_id=token.id,
        details={"purpose": token.purpose},
    )
    return token


def redeem_event_access(event_id, purpose, raw_token):
    event = Event.objects.get(pk=event_id)
    token = AccessToken.objects.filter(
        event=event,
        purpose=purpose,
        is_active=True,
    ).first()
    if token is None or not hmac.compare_digest(
        token.token_hash, digest_token(raw_token.strip().upper())
    ):
        raise ValidationError("This access code is invalid or has been revoked.")
    if purpose == AccessToken.Purpose.PLAYER:
        _registration_open(event)
        if event.registration_mode == Event.RegistrationMode.ADMIN_ONLY:
            raise ValidationError("This event uses administrator-managed registration.")
    elif event.status not in {
        Event.Status.REGISTRATION_OPEN,
        Event.Status.REGISTRATION_CLOSED,
        Event.Status.SCHEDULED,
        Event.Status.COMPLETED,
    }:
        raise ValidationError("Spectator access is not available for this event.")
    if event.status == Event.Status.ARCHIVED and not event.schedules.filter(active=True).exists():
        raise ValidationError("This event has no published history.")
    return token


def redeem_event_access_code(raw_token):
    token = AccessToken.objects.filter(
        token_hash=digest_token(raw_token.strip().upper()),
        is_active=True,
    ).first()
    if token is None:
        raise ValidationError("This access code is invalid or has been revoked.")
    return redeem_event_access(token.event_id, token.purpose, raw_token)


@transaction.atomic
def allow_access_attempt(client_address, limit=10, window=timedelta(minutes=1)):
    fingerprint = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        client_address.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    now = timezone.now()
    bucket, _ = AccessCodeRateLimit.objects.get_or_create(
        fingerprint=fingerprint,
        defaults={"window_started_at": now, "attempts": 0},
    )
    bucket = AccessCodeRateLimit.objects.select_for_update().get(pk=bucket.pk)
    if now - bucket.window_started_at >= window:
        bucket.window_started_at = now
        bucket.attempts = 0
    if bucket.attempts >= limit:
        bucket.save(update_fields=["window_started_at", "attempts"])
        return False
    bucket.attempts += 1
    bucket.save(update_fields=["window_started_at", "attempts"])
    return True


def active_session_grant(session, event_id, purpose):
    grants = session.get("event_access", {})
    token_id = grants.get(str(event_id), {}).get(purpose)
    if not token_id:
        return None
    return AccessToken.objects.filter(
        pk=token_id,
        event_id=event_id,
        purpose=purpose,
        is_active=True,
    ).first()


def create_event_template(membership_id, event_id, name):
    event = Event.objects.get(pk=event_id)
    _active_membership(membership_id, event.organization_id)
    if event.status in {Event.Status.ARCHIVED, Event.Status.CANCELLED}:
        raise ValidationError("Templates cannot be created from archived events.")
    settings_snapshot = {
        "skill_level": event.skill_level,
        "division": event.division,
        "pairing_mode": event.pairing_mode,
        "competition_format": event.competition_format,
        "registration_mode": event.registration_mode,
        "max_players": event.max_players,
        "waitlist_enabled": event.waitlist_enabled,
        "target_score": event.target_score,
        "win_by": event.win_by,
        "games_per_match": event.games_per_match,
        "score_entry_mode": event.score_entry_mode,
        "score_cap": event.score_cap,
    }
    if not name.strip():
        raise ValidationError("Enter a template name.")
    if EventTemplate.objects.filter(
        organization=event.organization,
        name__iexact=name.strip(),
    ).exists():
        raise ValidationError("A template with this name already exists.")
    return EventTemplate.objects.create(
        organization=event.organization,
        name=name.strip(),
        settings=settings_snapshot,
        created_by_id=Membership.objects.get(pk=membership_id).user_id,
    )


def create_event_from_template(membership_id, template_id, name):
    template = EventTemplate.objects.select_related("organization").get(
        pk=template_id
    )
    membership = _active_membership(membership_id, template.organization_id)
    if not name.strip():
        raise ValidationError("Enter an event name.")
    allowed_settings = {
        "skill_level",
        "division",
        "pairing_mode",
        "competition_format",
        "registration_mode",
        "max_players",
        "waitlist_enabled",
        "target_score",
        "win_by",
        "games_per_match",
    }
    if (
        not isinstance(template.settings, dict)
        or not allowed_settings <= set(template.settings) <= allowed_settings | {"score_entry_mode", "score_cap"}
    ):
        raise ValidationError("The saved event template settings are invalid.")
    event = Event(
        organization=template.organization,
        name=name.strip(),
        created_by_id=membership.user_id,
        **template.settings,
    )
    event.full_clean()
    event.save()
    return event
