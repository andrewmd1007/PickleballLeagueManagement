from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from random import Random
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.models import Membership, Organization
from competitions.models import CompetitionFormat, Event, PairingMode, Registration
from core.services import record_audit
from people.models import Player
from scheduling.models import CourtBooking, Fixture, Match, MatchParticipant, MatchSide, PlayerBooking, ScheduleVersion
from scheduling.pairing import group_rounds, round_robin, scramble
from venues.models import PlaySession


@dataclass(frozen=True)
class Side:
    players: tuple[UUID, UUID]
    team_id: UUID | None = None
    name: str = ""


@dataclass(frozen=True)
class Placement:
    session: PlaySession
    court_id: UUID
    start: datetime
    end: datetime
    court_until: datetime
    rest_until: datetime


def staff_event(actor, event_id):
    return get_object_or_404(
        Event.objects.select_related("organization"),
        pk=event_id,
        organization__memberships__user=actor,
        organization__memberships__status=Membership.Status.ACTIVE,
        organization__memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    )


def locked_event(actor, event_id, *, lock_organization=False):
    event = staff_event(actor, event_id)
    if lock_organization:
        Organization.objects.select_for_update().get(pk=event.organization_id)
    event = Event.objects.select_for_update().get(pk=event_id)
    staff_event(actor, event_id)
    return event


def _sessions(event):
    return list(event.play_sessions.filter(cancelled=False).prefetch_related("courts"))


def _roster(event):
    if event.registrations.filter(status=Registration.Status.PENDING).exists():
        raise ValidationError("Review pending registrations before scheduling.")
    registrations = event.registrations.filter(
        status=Registration.Status.CONFIRMED
    ).select_related("player")
    confirmed = {}
    for registration in registrations:
        player = registration.player
        if player.status != Player.Status.ACTIVE or player.organization_id != event.organization_id:
            raise ValidationError("All confirmed players must be active in this organization.")
        confirmed[player.id] = player
    if len(confirmed) > 128:
        raise ValidationError("Scheduling currently supports up to 128 confirmed players.")

    if event.pairing_mode == PairingMode.INDIVIDUAL_SCRAMBLE:
        return confirmed, []

    sides = []
    seen = set()
    for team in event.teams.prefetch_related("members").order_by("id"):
        players = tuple(sorted((member.player_id for member in team.members.all())))
        if len(players) != 2 or seen.intersection(players) or not set(players) <= confirmed.keys():
            raise ValidationError("Every fixed team must have two distinct confirmed players.")
        seen.update(players)
        sides.append(Side(players, team.id, team.name))
    if seen != confirmed.keys():
        raise ValidationError("Pair every confirmed player before scheduling fixed doubles.")
    return confirmed, sides


def _available_courts(session, organization_id):
    return [
        court.id for court in session.courts.all()
        if court.is_active and court.organization_id == organization_id
    ]


def _fingerprint(event, players, sides, sessions):
    inputs = (
        event.pairing_mode, event.competition_format, event.division,
        event.skill_level, event.target_score, event.win_by, event.games_per_match,
        event.score_entry_mode, event.score_cap,
        [(str(key), value.display_name) for key, value in sorted(players.items())],
        sides,
        [
            (
                session.id, session.starts_at, session.ends_at,
                session.match_minutes, session.turnover_minutes, session.rest_minutes,
                _available_courts(session, event.organization_id),
            )
            for session in sessions
        ],
    )
    return sha256(repr(inputs).encode()).hexdigest()


def _busy(event, exclude_version=None):
    court_busy = defaultdict(list)
    player_busy = defaultdict(list)
    courts = CourtBooking.objects.filter(court__organization_id=event.organization_id)
    players = PlayerBooking.objects.filter(player__organization_id=event.organization_id)
    if exclude_version:
        courts = courts.exclude(match__version=exclude_version)
        players = players.exclude(participant__match__version=exclude_version)
    for key, period in courts.values_list("court_id", "period"):
        court_busy[key].append((period.lower, period.upper))
    for key, period in players.values_list("player_id", "period"):
        player_busy[key].append((period.lower, period.upper))
    return court_busy, player_busy


def _timing(session, court_id, start):
    end = start + timedelta(minutes=session.match_minutes)
    return Placement(
        session, court_id, start, end,
        end + timedelta(minutes=session.turnover_minutes),
        end + timedelta(minutes=session.rest_minutes),
    )


def _conflicts(placement, people, busy):
    court_busy, player_busy = busy
    blocks = [
        (court_busy[placement.court_id], placement.court_until),
        *((player_busy[player], placement.rest_until) for player in people),
    ]
    return [
        end
        for reservations, finish in blocks
        for start, end in reservations
        if start < finish and placement.start < end
    ]


def _reserve(placement, people, busy):
    court_busy, player_busy = busy
    court_busy[placement.court_id].append((placement.start, placement.court_until))
    for player in people:
        player_busy[player].append((placement.start, placement.rest_until))


def _next_placement(sessions, organization_id, people, busy, earliest):
    best = None
    for session in sessions:
        for court_id in _available_courts(session, organization_id):
            start = max(earliest, session.starts_at)
            while best is None or start < best.start:
                placement = _timing(session, court_id, start)
                if placement.court_until > session.ends_at:
                    break
                conflicts = _conflicts(placement, people, busy)
                if not conflicts:
                    best = placement
                    break
                start = max(conflicts)
    return best


def _save_match(version, placement, number, sides, players, fixture=None):
    match = Match.objects.create(
        fixture=fixture or Fixture.objects.create(event=version.event),
        version=version, session=placement.session, court_id=placement.court_id,
        round_number=number, starts_at=placement.start, ends_at=placement.end,
        court_until=placement.court_until, rest_until=placement.rest_until,
    )
    for index, side in enumerate(sides, start=1):
        row = MatchSide.objects.create(
            match=match, number=index, team_id=side.team_id, display_name=side.name,
        )
        MatchParticipant.objects.bulk_create([
            MatchParticipant(match=match, side=row, player_id=player, display_name=players[player].display_name)
            for player in side.players
        ])
    return match


@transaction.atomic
def generate_preview(actor, event_id, seed, target=None):
    event = locked_event(actor, event_id)
    if event.status not in {Event.Status.DRAFT, Event.Status.REGISTRATION_CLOSED}:
        raise ValidationError("Preview a draft event or close registration first.")
    if event.competition_format == CompetitionFormat.BRACKET:
        raise ValidationError("Bracket scheduling becomes available with the playoffs phase.")
    if target is not None and not 1 <= target <= 127:
        raise ValidationError("Enter a match target between 1 and 127.")
    if not -(2 ** 63) <= seed < 2 ** 63:
        raise ValidationError("The seed is outside the supported range.")
    players, sides = _roster(event)
    sessions = _sessions(event)
    if not sessions:
        raise ValidationError("Add at least one session with an active court first.")

    random = Random(seed)
    repeats = (0, 0)
    individual = event.pairing_mode == PairingMode.INDIVIDUAL_SCRAMBLE
    try:
        if individual:
            matches, repeats = scramble(sorted(players), target, seed)
            rounds = [
                [(Side(left), Side(right)) for left, right in pairs]
                for pairs in group_rounds(matches, lambda match: match[0] + match[1])
            ]
        else:
            random.shuffle(sides)
            rounds = round_robin(sides, target)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    total = sum(map(len, rounds))
    if total > 4096:
        raise ValidationError("This preview exceeds 4,096 matches. Choose a smaller target.")

    busy = _busy(event)
    now = timezone.now()
    earliest_start = now + timedelta(minutes=5)
    placements = []
    counts = Counter()
    for number, pairs in enumerate(rounds, start=1):
        for pair in pairs:
            people = (*pair[0].players, *pair[1].players)
            placement = _next_placement(sessions, event.organization_id, people, busy, earliest_start)
            if placement is None:
                continue
            _reserve(placement, people, busy)
            counts.update(people)
            placements.append((placement, number, pair))

    court_minutes = sum(
        (placement.court_until - placement.start).total_seconds() / 60
        for placement, _, _ in placements
    )
    available_minutes = sum(
        max(0, (session.ends_at - max(earliest_start, session.starts_at)).total_seconds() / 60)
        * len(_available_courts(session, event.organization_id))
        for session in sessions
    )
    version = ScheduleVersion.objects.create(
        event=event, seed=seed, target=target,
        fingerprint=_fingerprint(event, players, sorted(sides, key=lambda side: side.team_id), sessions),
        diagnostics={
            "total": total, "unscheduled": total - len(placements), "rounds": len(rounds),
            "byes": sum(
                (len(players) - 4 * len(pairs)) if individual else (len(sides) - 2 * len(pairs))
                for pairs in rounds
            ),
            "rest_windows": sum(4 for placement, _, _ in placements if placement.rest_until > placement.end),
            "partner_repeats": repeats[0], "opponent_repeats": repeats[1],
            "minimum_matches": min((counts[player] for player in players), default=0),
            "maximum_matches": max(counts.values(), default=0),
            "court_utilization": round(100 * court_minutes / available_minutes, 1) if available_minutes else 0,
            "estimated_completion": max((placement.end for placement, _, _ in placements), default=None).isoformat() if placements else None,
        },
    )
    for placement, number, pair in placements:
        _save_match(version, placement, number, pair, players)
    return version


def _validate_matches(matches, event, busy, future_only):
    for match in matches:
        session = match.session
        placement = _timing(session, match.court_id, match.starts_at)
        people = [participant.player_id for participant in match.participants.all()]
        if (
            session.event_id != event.id or session.cancelled
            or placement.start < session.starts_at or placement.court_until > session.ends_at
            or match.court_id not in _available_courts(session, event.organization_id)
            or (placement.end, placement.court_until, placement.rest_until)
            != (match.ends_at, match.court_until, match.rest_until)
        ):
            raise ValidationError("A match no longer fits its session or uses an inactive court. Generate a new preview.")
        if future_only and placement.start <= timezone.now():
            raise ValidationError("A match start time has passed. Generate a new preview before publishing.")
        if len(people) != 4 or len(set(people)) != 4:
            raise ValidationError("A match needs four distinct players. Review the roster and generate a new preview.")
        if _conflicts(placement, people, busy):
            raise ValidationError("A court or player is already booked for this time, including turnover and rest.")
        _reserve(placement, people, busy)


def _matches(version):
    return version.matches.select_related("session", "court").prefetch_related(
        "session__courts", "participants", "sides__participants",
        "fixture__scorecard__official__games", "fixture__playoff_node"
    )


def _commit_bookings(matches):
    try:
        with transaction.atomic():
            CourtBooking.objects.bulk_create([
                CourtBooking(match=match, court_id=match.court_id, period=(match.starts_at, match.court_until))
                for match in matches
            ])
            PlayerBooking.objects.bulk_create([
                PlayerBooking(participant=participant, player_id=participant.player_id, period=(match.starts_at, match.rest_until))
                for match in matches for participant in match.participants.all()
            ])
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if constraint not in {"schedule_no_court_overlap", "schedule_no_player_overlap"}:
            raise
        raise ValidationError("A court or player was booked concurrently. Refresh and review the schedule.") from exc


def _audit(event, actor, version, action, details=None):
    record_audit(
        organization_id=event.organization_id, event_id=event.id, actor_id=actor.id,
        action=action, entity_type="schedule_version", entity_id=version.id, details=details,
    )


@transaction.atomic
def publish_schedule(actor, event_id, version_id):
    event = locked_event(actor, event_id, lock_organization=True)
    version = ScheduleVersion.objects.filter(event=event, pk=version_id).first()
    if version is None:
        raise ValidationError("Choose a preview from this event.")
    if version.active:
        return version
    if event.status not in {Event.Status.DRAFT, Event.Status.REGISTRATION_CLOSED} or version.published_at:
        raise ValidationError("Close registration and choose an unpublished preview.")
    players, sides = _roster(event)
    if version.fingerprint != _fingerprint(event, players, sides, _sessions(event)):
        raise ValidationError("The roster, rules, or sessions changed. Generate a fresh preview.")
    matches = list(_matches(version))
    if not matches or version.diagnostics["unscheduled"] or len(matches) != version.diagnostics["total"]:
        raise ValidationError("Only a complete schedule can be published.")
    _validate_matches(matches, event, _busy(event), future_only=True)
    _commit_bookings(matches)
    version.active = True
    version.published_at = timezone.now()
    version.save(update_fields=["active", "published_at"])
    event.status = Event.Status.SCHEDULED
    event.save(update_fields=["status", "updated_at"])
    _audit(event, actor, version, "schedule.published")
    return version


@transaction.atomic
def move_match(actor, event_id, match_id, session_id, court_id, starts_at):
    event = locked_event(actor, event_id, lock_organization=True)
    active = event.schedules.filter(active=True).first()
    if active is None or event.status != Event.Status.SCHEDULED:
        raise ValidationError("This event has no published schedule.")
    matches = list(_matches(active))
    original = next((match for match in matches if match.id == match_id), None)
    session = event.play_sessions.filter(pk=session_id, cancelled=False).prefetch_related("courts").first()
    now = timezone.now()
    if original is None or original.starts_at <= now or starts_at <= now or session is None:
        raise ValidationError("Choose an upcoming match and a future time in an active session.")

    from playoffs.services import validate_move
    from results.models import Scorecard

    if Scorecard.objects.filter(fixture_id=original.fixture_id).exists():
        raise ValidationError("Matches with submitted results cannot be moved.")
    validate_move(event, original, starts_at)

    replacement = ScheduleVersion.objects.create(
        event=event, seed=active.seed, target=active.target, fingerprint=active.fingerprint,
        diagnostics=active.diagnostics, published_at=now,
    )
    for match in matches:
        if match == original:
            placement = _timing(session, court_id, starts_at)
        else:
            placement = Placement(
                match.session, match.court_id, match.starts_at, match.ends_at,
                match.court_until, match.rest_until,
            )
        copied = Match.objects.create(
            fixture_id=match.fixture_id,
            version=replacement, session=placement.session, court_id=placement.court_id,
            round_number=match.round_number, starts_at=placement.start, ends_at=placement.end,
            court_until=placement.court_until, rest_until=placement.rest_until,
        )
        for side in match.sides.all():
            copied_side = MatchSide.objects.create(
                match=copied, number=side.number, team_id=side.team_id, display_name=side.display_name,
            )
            MatchParticipant.objects.bulk_create([
                MatchParticipant(match=copied, side=copied_side, player_id=person.player_id, display_name=person.display_name)
                for person in side.participants.all()
            ])

    replacement_matches = list(_matches(replacement))
    replacement.diagnostics = {
        **replacement.diagnostics,
        "estimated_completion": max(match.ends_at for match in replacement_matches).isoformat(),
        "rest_windows": sum(4 for match in replacement_matches if match.rest_until > match.ends_at),
    }
    replacement.save(update_fields=["diagnostics"])
    _validate_matches(replacement_matches, event, _busy(event, exclude_version=active), future_only=False)
    PlayerBooking.objects.filter(participant__match__version=active).delete()
    CourtBooking.objects.filter(match__version=active).delete()
    _commit_bookings(replacement_matches)
    active.active = False
    active.save(update_fields=["active"])
    replacement.active = True
    replacement.save(update_fields=["active"])
    _audit(event, actor, replacement, "schedule.match_moved", {"previous_match_id": str(match_id)})
    return replacement


def published_matches(event, player_id=None):
    matches = Match.objects.filter(version__event=event, version__active=True).select_related(
        "court", "fixture__playoff_node", "fixture__scorecard__official",
    ).prefetch_related("sides__participants", "fixture__scorecard__official__games")
    if player_id is not None:
        matches = matches.filter(participants__player_id=player_id)
    return matches
