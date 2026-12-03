from allauth.account.models import EmailAddress
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.models import Membership, Organization
from competitions.models import Event
from competitions.services import has_approved_password_enrollment
from core.services import record_audit
from results.models import GameScore, Scorecard, Submission
from results.rules import validate_games
from playoffs.services import synchronize_result
from scheduling.models import Match


def score_context(actor, event_id, fixture_id, *, lock=False):
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied
    statuses = [Event.Status.SCHEDULED] if lock else [Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED]
    events = Event.objects.filter(status__in=statuses)
    if lock:
        event = get_object_or_404(events, id=event_id)
        Organization.objects.select_for_update().get(pk=event.organization_id)
        events = events.select_for_update()
    event = get_object_or_404(events, id=event_id)
    match = get_object_or_404(
        Match.objects.select_related("court", "fixture__scorecard__latest", "fixture__scorecard__official")
        .prefetch_related("sides__participants"),
        fixture_id=fixture_id, fixture__event=event, version__event=event, version__active=True,
    )
    staff = Membership.objects.filter(
        organization_id=event.organization_id, user=actor,
        status=Membership.Status.ACTIVE,
        role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    ).exists()
    side = None
    if not staff:
        if event.score_entry_mode != Event.ScoreEntryMode.VERIFIED:
            raise PermissionDenied
        verified = EmailAddress.objects.filter(user=actor, email__iexact=actor.email, verified=True).exists()
        if not verified and not has_approved_password_enrollment(actor, event):
            raise PermissionDenied
        side = match.participants.filter(
            player__organization_id=event.organization_id, player__linked_user=actor,
        ).values_list("side__number", flat=True).first()
        if side is None:
            raise PermissionDenied
    return event, match, staff, side


def _audit(event, actor, submission, action, reason=""):
    record_audit(
        organization_id=event.organization_id, event_id=event.id,
        actor_id=actor.id, action=action, entity_type="score_submission",
        entity_id=submission.id, details={"version": submission.version, "reason": reason},
    )


def _same_submission(latest, actor, games, kind, winner, reason, override):
    return (
        latest is not None
        and latest.actor_id == actor.id
        and latest.kind == kind
        and latest.winner == winner
        and latest.reason == reason
        and latest.overridden == override
        and list(latest.games.values_list("side_one", "side_two")) == games
    )


@transaction.atomic
def submit_score(actor, event_id, fixture_id, expected, games, *, kind=Submission.Kind.SCORED, winner=None, reason="", override=False, match_revision=None):
    event, match, staff, side = score_context(actor, event_id, fixture_id, lock=True)
    if match_revision is not None and match.pk != match_revision:
        raise ValidationError("The match assignment changed. Refresh before recording the result.")
    card = getattr(match.fixture, "scorecard", None)
    latest = card.latest if card else None
    reason = reason.strip()
    games = list(games)
    if len(reason) > 500:
        raise ValidationError("Limit the reason to 500 characters.")
    if not staff and (kind != Submission.Kind.SCORED or override):
        raise PermissionDenied
    if not staff and match.starts_at > timezone.now():
        raise ValidationError("Score entry opens at the scheduled start time.")
    if override and kind != Submission.Kind.SCORED:
        raise ValidationError("Game rule overrides apply only to scored matches.")
    if kind == Submission.Kind.SCORED:
        winner = validate_games(
            games, event.target_score, event.win_by, event.games_per_match,
            event.score_cap, override=override,
        )
    elif kind == Submission.Kind.FORFEIT and winner in (1, 2) and not games:
        pass
    elif kind == Submission.Kind.CANCELLATION and winner is None and not games:
        pass
    else:
        raise ValidationError("Choose a valid outcome and supply only the applicable scores.")

    if _same_submission(latest, actor, games, kind, winner, reason, override):
        return card
    if expected != (latest.id if latest else None):
        raise ValidationError("A newer submission exists. Review the current version before continuing.")
    if not staff and card and (
        card.official_id or latest.actor_id != actor.id
        or card.status != Scorecard.Status.PENDING
    ):
        raise ValidationError("Review the existing submission. Only staff can resolve a dispute or edit a final result.")
    if staff and (latest or override or kind != Submission.Kind.SCORED) and not reason:
        raise ValidationError("Enter a reason for the correction, override, forfeit, or cancellation.")
    if card is None:
        card = Scorecard.objects.create(fixture=match.fixture, status=Scorecard.Status.PENDING)
    submission = Submission.objects.create(
        scorecard=card, version=latest.version + 1 if latest else 1,
        actor=actor, submitted_side=side, winner=winner, kind=kind, reason=reason,
        overridden=override,
    )
    GameScore.objects.bulk_create([
        GameScore(submission=submission, number=index, side_one=one, side_two=two)
        for index, (one, two) in enumerate(games, start=1)
    ])
    card.latest = submission
    if staff:
        card.official = submission
        card.status = {
            Submission.Kind.SCORED: Scorecard.Status.CONFIRMED,
            Submission.Kind.FORFEIT: Scorecard.Status.FORFEITED,
            Submission.Kind.CANCELLATION: Scorecard.Status.CANCELLED,
        }[kind]
    card.save(update_fields=["latest", "official", "status"])
    if staff:
        synchronize_result(event, fixture_id)
    action = "score.corrected" if staff and latest else "score.submitted"
    _audit(event, actor, submission, action, reason)
    return card


@transaction.atomic
def review_score(actor, event_id, fixture_id, expected, decision, reason=""):
    event, match, staff, side = score_context(actor, event_id, fixture_id, lock=True)
    card = getattr(match.fixture, "scorecard", None)
    if not card or card.latest_id != expected:
        raise ValidationError("The submission changed. Review the current version.")
    submission = card.latest
    if not staff and (side == submission.submitted_side or submission.submitted_side is None):
        raise PermissionDenied
    reason = reason.strip()
    if len(reason) > 500:
        raise ValidationError("Limit the reason to 500 characters.")
    if decision == "confirm" and card.official_id == expected:
        return card
    if card.status != Scorecard.Status.PENDING and not (
        staff and card.status == Scorecard.Status.DISPUTED and decision == "confirm"
    ):
        raise ValidationError("This submission is no longer awaiting that action.")

    if decision == "confirm":
        if card.status == Scorecard.Status.DISPUTED and not reason:
            raise ValidationError("Enter a reason when resolving a dispute.")
        card.official = submission
        card.status = Scorecard.Status.CONFIRMED
    elif decision == "dispute":
        if not reason:
            raise ValidationError("Enter a reason for the dispute.")
        card.status = Scorecard.Status.DISPUTED
    else:
        raise ValidationError("Choose confirm or dispute.")
    card.save(update_fields=["status", "official"])
    if decision == "confirm":
        synchronize_result(event, fixture_id)
    _audit(event, actor, submission, "score.confirmed" if decision == "confirm" else "score.disputed", reason)
    return card
