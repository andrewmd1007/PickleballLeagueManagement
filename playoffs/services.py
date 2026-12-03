from dataclasses import dataclass
from hashlib import sha256
import json
from random import Random
from types import SimpleNamespace
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from competitions.models import CompetitionFormat, Event, PairingMode
from core.services import record_audit
from playoffs.models import Bracket, BracketMatch, Seed
from playoffs.pairing import first_round_seeds
from results.standings import event_standings
from scheduling.models import CourtBooking, Fixture, MatchParticipant, MatchSide, PlayerBooking, ScheduleVersion
from scheduling.services import (
    Side, _busy, _commit_bookings, _next_placement, _reserve, _roster,
    _save_match, _sessions, locked_event, published_matches,
)


@dataclass(frozen=True)
class Preview:
    teams: list
    qualification: list
    openers: list
    fingerprint: str


@dataclass(frozen=True)
class Slot:
    ready: bool
    seed: Seed | None = None


def preview_bracket(event, advance=None, order=None, random_seed=None, third_place=False, tie_teams=(), reason=""):
    if event.pairing_mode == PairingMode.INDIVIDUAL_SCRAMBLE:
        raise ValidationError("Individual Scramble playoffs require a facility-approved fixed pairing rule.")
    if event.competition_format not in {CompetitionFormat.BRACKET, CompetitionFormat.HYBRID}:
        raise ValidationError("Choose an event format with playoffs.")
    if Bracket.objects.filter(event=event).exists():
        raise ValidationError("This event already has a published bracket.")

    players, sides = _roster(event)
    teams = {side.team_id: side for side in sides}
    qualification = []
    if event.competition_format == CompetitionFormat.HYBRID:
        matches = list(published_matches(event))
        if (
            event.status != Event.Status.SCHEDULED or not matches
            or any(not getattr(match.fixture, "scorecard", None) or not match.fixture.scorecard.official_id for match in matches)
        ):
            raise ValidationError("Make every qualifying round-robin result official before seeding playoffs.")
        rows = event_standings(event)
        if advance is None or not 2 <= advance <= len(rows):
            raise ValidationError(f"Choose between 2 and {len(rows)} advancing teams.")
        boundary = rows[advance - 1].ordering
        above = [row for row in rows if row.ordering < boundary]
        tied = [row for row in rows if row.ordering == boundary]
        needed = advance - len(above)
        if len(tied) > needed:
            selected = set(tie_teams)
            eligible = {row.entrant_id for row in tied}
            if len(selected) != needed or not selected <= eligible or not reason.strip():
                names = ", ".join(row.name for row in tied)
                raise ValidationError(f"Cutoff tie: choose {needed} from {names} and record the decision reason.")
            tied = [row for row in tied if row.entrant_id in selected]
        qualifying = above + tied
        ordered = [row.entrant_id for row in qualifying]
        qualification = [
            {"team": str(row.entrant_id), "name": row.name, "rank": row.rank,
             "wins": row.wins, "losses": row.losses, "points": row.points_for,
             "differential": row.differential, "qualified": row.entrant_id in ordered}
            for row in rows
        ]
    else:
        if event.status not in {Event.Status.DRAFT, Event.Status.REGISTRATION_CLOSED}:
            raise ValidationError("Close registration before publishing a bracket.")
        defaults = list(event.teams.order_by("seed", "name", "id").values_list("id", flat=True))
        ordered = list(order or defaults)
        if len(ordered) != len(teams) or set(ordered) != set(teams):
            raise ValidationError("Assign every fixed team a different seed.")
        if random_seed is not None:
            Random(random_seed).shuffle(ordered)
    if len(ordered) < 2:
        raise ValidationError("At least two complete teams are required.")
    if third_place and len(ordered) < 4:
        raise ValidationError("A third-place match requires at least four seeded teams.")

    snapshot = [
        {
            "id": str(team_id),
            "name": teams[team_id].name or " / ".join(players[player].display_name for player in teams[team_id].players),
            "players": [
                {"id": str(player), "name": players[player].display_name}
                for player in teams[team_id].players
            ],
        }
        for team_id in ordered
    ]
    seal = json.dumps([snapshot, qualification, random_seed, third_place, reason.strip()], sort_keys=True)
    openers = [
        (snapshot[left - 1]["name"] if left else "Bye", snapshot[right - 1]["name"] if right else "Bye")
        for left, right in first_round_seeds(len(snapshot))
    ]
    return Preview(snapshot, qualification, openers, sha256(seal.encode()).hexdigest())


def _new_node(bracket, round_number, position, **slots):
    fixture = Fixture.objects.create(event=bracket.event)
    return BracketMatch.objects.create(
        bracket=bracket, fixture=fixture, round_number=round_number, position=position, **slots,
    )


def _create_nodes(bracket, seeds, third_place):
    previous = [
        _new_node(bracket, 1, index, left_seed=seeds.get(left), right_seed=seeds.get(right))
        for index, (left, right) in enumerate(first_round_seeds(len(seeds)), start=1)
    ]
    round_number = 1
    while len(previous) > 1:
        round_number += 1
        next_round = [
            _new_node(bracket, round_number, index, left_source=left, right_source=right)
            for index, (left, right) in enumerate(zip(previous[::2], previous[1::2]), start=1)
        ]
        if third_place and len(previous) == 2:
            _new_node(
                bracket, round_number, 2, left_source=previous[0],
                right_source=previous[1], third_place=True,
            )
        previous = next_round


def bracket_rows(bracket, matches=None):
    if matches is None:
        matches = {
            match.fixture_id: match
            for match in published_matches(bracket.event).filter(fixture__playoff_node__isnull=False)
        }
    rows = []
    outcomes = {}
    for node in bracket.nodes.select_related(
        "left_seed", "right_seed", "fixture__scorecard__official",
    ).prefetch_related("fixture__scorecard__official__games"):
        source_index = int(node.third_place)
        left = outcomes[node.left_source_id][source_index] if node.left_source_id else Slot(True, node.left_seed)
        right = outcomes[node.right_source_id][source_index] if node.right_source_id else Slot(True, node.right_seed)
        card = getattr(node.fixture, "scorecard", None)
        score = card.official if card else None
        both_ready = left.ready and right.ready
        bye = both_ready and (left.seed is None or right.seed is None)
        if bye:
            winner, loser = Slot(True, left.seed or right.seed), Slot(True)
        elif both_ready and score and score.winner:
            winner, loser = (left, right) if score.winner == 1 else (right, left)
        else:
            winner = loser = Slot(False)
        outcomes[node.id] = winner, loser
        rows.append({
            "node": node, "left": left, "right": right, "winner": winner,
            "score": score, "match": matches.get(node.fixture_id), "bye": bye,
        })
    return rows


def _discard_unplayed(match):
    PlayerBooking.objects.filter(participant__match=match).delete()
    CourtBooking.objects.filter(match=match).delete()
    MatchParticipant.objects.filter(match=match).delete()
    MatchSide.objects.filter(match=match).delete()
    match.delete()


def _seeds_for(row):
    slots = row["left"], row["right"]
    if all(slot.ready and slot.seed for slot in slots):
        return [slot.seed for slot in slots]
    return []


def _qualification_end(event):
    if event.competition_format == CompetitionFormat.HYBRID:
        return published_matches(event).filter(fixture__playoff_node__isnull=True).aggregate(
            end=Max("ends_at")
        )["end"]
    return None


def validate_move(event, match, start):
    node = getattr(match.fixture, "playoff_node", None)
    if node is None:
        return
    feeder_ids = [
        source.fixture_id for source in (node.left_source, node.right_source) if source is not None
    ]
    feeder_end = published_matches(event).filter(fixture_id__in=feeder_ids).aggregate(
        end=Max("ends_at")
    )["end"]
    if any(boundary is not None and start < boundary for boundary in (_qualification_end(event), feeder_end)):
        raise ValidationError("Schedule this match after its preceding matches end.")


def _sync(bracket, version, require_openers=False):
    event = bracket.event
    matches = {
        match.fixture_id: match for match in published_matches(event).filter(fixture__playoff_node__isnull=False)
    }
    rows = bracket_rows(bracket, matches)
    now = timezone.now()
    for row in rows:
        match = row["match"]
        expected = [seed.team_id for seed in _seeds_for(row)]
        if match is None or [side.team_id for side in match.sides.all()] == expected:
            continue
        if match.starts_at <= now or getattr(match.fixture, "scorecard", None):
            raise ValidationError("This result would change a playoff match that has started or has a score.")
        _discard_unplayed(match)
        row["match"] = None

    busy = _busy(event)
    sessions = _sessions(event)
    completion = {}
    base = max(now, _qualification_end(event) or now)
    new_matches = []
    unscheduled = 0
    for row in rows:
        node = row["node"]
        earliest = max(base, completion.get(node.left_source_id, base), completion.get(node.right_source_id, base))
        match = row["match"]
        seeds = _seeds_for(row)
        if match is None and seeds:
            roster = {
                UUID(player["id"]): SimpleNamespace(display_name=player["name"])
                for seed in seeds for player in seed.players
            }
            sides = [
                Side(tuple(UUID(player["id"]) for player in seed.players), seed.team_id, seed.name if len(seed.name) <= 120 else "")
                for seed in seeds
            ]
            placement = _next_placement(sessions, event.organization_id, roster, busy, earliest)
            if placement is None:
                unscheduled += 1
            else:
                match = _save_match(version, placement, node.round_number, sides, roster, fixture=node.fixture)
                _reserve(placement, roster, busy)
                new_matches.append(match)
        completion[node.id] = match.ends_at if match else earliest
    if require_openers and unscheduled:
        raise ValidationError("There is not enough session time for all opening matches.")
    _commit_bookings(new_matches)
    return unscheduled


@transaction.atomic
def publish_bracket(actor, event_id, fingerprint, *, advance=None, order=None, random_seed=None, third_place=False, tie_teams=(), reason=""):
    event = locked_event(actor, event_id, lock_organization=True)
    preview = preview_bracket(event, advance, order, random_seed, third_place, tie_teams, reason)
    if preview.fingerprint != fingerprint:
        raise ValidationError("The bracket inputs changed. Review a new preview before publishing.")
    bracket = Bracket.objects.create(event=event, random_seed=random_seed, qualification=preview.qualification)
    seeds = {
        number: Seed.objects.create(
            bracket=bracket, number=number, team_id=team["id"], name=team["name"], players=team["players"],
        )
        for number, team in enumerate(preview.teams, start=1)
    }
    _create_nodes(bracket, seeds, third_place)
    version = event.schedules.filter(active=True).first()
    if version is None:
        version = ScheduleVersion.objects.create(
            event=event, seed=random_seed or 0, fingerprint=preview.fingerprint, active=True,
            published_at=timezone.now(),
        )
        event.status = Event.Status.SCHEDULED
        event.save(update_fields=["status", "updated_at"])
    _sync(bracket, version, require_openers=True)
    record_audit(
        organization_id=event.organization_id, event_id=event.id, actor_id=actor.id,
        action="playoffs.published", entity_type="bracket", entity_id=bracket.id,
        details={"tie_reason": reason.strip(), "seeded_teams": len(seeds)},
    )
    return bracket


def synchronize_result(event, fixture_id):
    bracket = Bracket.objects.filter(event=event, nodes__fixture_id=fixture_id).first()
    if bracket is not None:
        _sync(bracket, event.schedules.get(active=True))


@transaction.atomic
def allocate_ready(actor, event_id):
    event = locked_event(actor, event_id, lock_organization=True)
    if event.status != Event.Status.SCHEDULED:
        raise ValidationError("This event is read-only.")
    bracket = Bracket.objects.filter(event=event).first()
    if bracket is None:
        raise ValidationError("Publish a bracket first.")
    remaining = _sync(bracket, event.schedules.get(active=True))
    record_audit(
        organization_id=event.organization_id, event_id=event.id, actor_id=actor.id,
        action="playoffs.ready_matches_allocated", entity_type="bracket", entity_id=bracket.id,
        details={"remaining": remaining},
    )
    return remaining
