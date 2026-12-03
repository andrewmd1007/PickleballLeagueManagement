import csv
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from competitions.forms import EventForm
from competitions.models import Event, PairingMode, Registration, Team, TeamMember
from competitions.services import register_player
from core.services import record_audit
from people.models import Player
from scheduling.services import locked_event
from venues.models import PlaySession


MUTABLE_ROSTER = {Event.Status.DRAFT, Event.Status.REGISTRATION_OPEN, Event.Status.REGISTRATION_CLOSED}
MAX_CSV_BYTES = 256 * 1024
MAX_CSV_ROWS = 512
PHONE_CHARS = frozenset("0123456789 +()-./xX")


@dataclass(frozen=True)
class ImportRow:
    line: int
    name: str
    email: str
    phone: str


def parse_roster(upload, columns):
    if upload.size > MAX_CSV_BYTES:
        raise ValidationError("The roster file must be 256 KiB or smaller.")
    try:
        content = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValidationError("Save the roster as UTF-8 CSV and try again.") from error
    if not content or "\x00" in content:
        raise ValidationError("Choose a nonempty text CSV.")

    reader = csv.reader(StringIO(content, newline=""), strict=True)
    try:
        headers = [header.strip().casefold() for header in next(reader, [])]
        if not headers or any(not header for header in headers) or len(set(headers)) != len(headers):
            raise ValidationError("Use unique, nonempty CSV column headings.")
        fields = {}
        for field, column in columns.items():
            if column:
                normalized = column.strip().casefold()
                if normalized not in headers:
                    raise ValidationError(f"Column {column} is missing from the CSV.")
                fields[field] = headers.index(normalized)
            elif field in {"email", "phone"} and field in headers:
                fields[field] = headers.index(field)
        if len(set(fields.values())) != len(fields):
            raise ValidationError("Map each field to a different column.")
        rows = []
        errors = []
        for values in reader:
            if not any(value.strip() for value in values):
                continue
            if len(rows) + len(errors) >= MAX_CSV_ROWS:
                raise ValidationError(f"Use at most {MAX_CSV_ROWS} roster rows per upload.")
            line = reader.line_num
            if len(values) != len(headers):
                errors.append(f"Line {line}: the number of values must match the headings.")
                continue
            row = {
                field: values[index].strip() if (index := fields.get(field)) is not None else ""
                for field in ("name", "email", "phone")
            }
            rows.append(ImportRow(line, row["name"], row["email"].lower(), row["phone"]))
    except csv.Error as error:
        raise ValidationError(f"Malformed CSV near line {reader.line_num}. Check quotes and delimiters.") from error
    if errors:
        raise ValidationError(errors)
    if not rows:
        raise ValidationError("The CSV has no roster rows.")
    return rows


def roster_preview(event, rows):
    if event.status not in MUTABLE_ROSTER:
        raise ValidationError("This event is not accepting roster changes.")
    by_email = {}
    by_name = {}
    for player in event.organization.players.all():
        if player.contact_email:
            by_email.setdefault(player.contact_email.casefold(), []).append(player)
        by_name.setdefault(player.display_name.casefold(), []).append(player)

    enrolled = set(event.registrations.values_list("player_id", flat=True))
    capacity_used = event.registrations.filter(
        status__in=[Registration.Status.CONFIRMED, Registration.Status.PENDING],
    ).count()
    seen = set()
    names = Counter(row.name.casefold() for row in rows)
    errors = []
    preview = []

    for row in rows:
        prefix = f"Line {row.line}"
        if not row.name or len(row.name) > 120 or any(ord(char) < 32 for char in row.name):
            errors.append(f"{prefix}: enter a name of up to 120 characters on one line.")
            continue
        if row.email:
            try:
                validate_email(row.email)
                if len(row.email) > 254:
                    raise ValidationError("Email too long.")
            except ValidationError:
                errors.append(f"{prefix}: enter a valid email address.")
                continue
        if row.phone and (len(row.phone) > 32 or not set(row.phone) <= PHONE_CHARS):
            errors.append(f"{prefix}: enter a phone number of up to 32 characters.")
            continue

        duplicate_key = ("email", row.email) if row.email else ("name", row.name.casefold())
        if duplicate_key in seen or (not row.email and names[row.name.casefold()] > 1):
            errors.append(f"{prefix}: duplicate roster row.")
            continue
        seen.add(duplicate_key)
        matches = by_email.get(row.email, []) if row.email else by_name.get(row.name.casefold(), [])
        if len(matches) > 1 or (matches and not row.email):
            errors.append(f"{prefix}: this identity is ambiguous. Use an exact, unique directory email or add the existing player from the roster.")
            continue
        player = matches[0] if matches else None
        if player and (player.status != Player.Status.ACTIVE or player.display_name.casefold() != row.name.casefold()):
            errors.append(f"{prefix}: the matching email belongs to an inactive profile or a different name.")
            continue
        if player and player.id in enrolled:
            errors.append(f"{prefix}: this player already appears on the event roster.")
            continue

        at_capacity = event.max_players is not None and capacity_used >= event.max_players
        if at_capacity and not event.waitlist_enabled:
            errors.append(f"{prefix}: this row exceeds the event capacity.")
            continue
        if not at_capacity:
            capacity_used += 1
        preview.append((row, player, Registration.Status.WAITLISTED if at_capacity else Registration.Status.CONFIRMED))

    if errors:
        raise ValidationError(errors)
    return preview


def preview_decisions(preview):
    return [[row.line, str(player.id) if player else None, status] for row, player, status in preview]


@transaction.atomic
def import_roster(actor, event_id, rows, expected):
    event = locked_event(actor, event_id, lock_organization=True)
    preview = roster_preview(event, rows)
    if preview_decisions(preview) != expected:
        raise ValidationError("The directory or event capacity changed. Upload the CSV for a fresh preview.")
    membership = actor.organization_memberships.get(
        organization=event.organization,
    )
    for row, player, _ in preview:
        if player is None:
            player = Player.objects.create(
                organization=event.organization, display_name=row.name,
                contact_email=row.email, contact_phone=row.phone,
            )
        register_player(event.id, player.id, actor, admin_membership_id=membership.id)
    record_audit(
        organization_id=event.organization_id, event_id=event.id, actor_id=actor.id,
        action="roster.csv_imported", entity_type="event", entity_id=event.id,
        details={"rows": len(preview)},
    )
    return len(preview)


def _shift(value, days):
    local = timezone.localtime(value)
    shifted = local + timedelta(days=days)
    round_trip = timezone.localtime(shifted.astimezone(UTC))
    ambiguous = shifted.replace(fold=0).utcoffset() != shifted.replace(fold=1).utcoffset()
    if ambiguous or round_trip.replace(tzinfo=None) != shifted.replace(tzinfo=None):
        raise ValidationError("A shifted session falls in a clock change. Create that session manually.")
    return shifted


@transaction.atomic
def duplicate_event(actor, source_id, data):
    source = locked_event(actor, source_id)
    form = EventForm(data, organization=source.organization)
    if not form.is_valid():
        raise ValidationError(form.errors.as_text())
    copy = form.save(commit=False)
    copy.organization = source.organization
    copy.created_by = actor
    copy.full_clean()
    copy.save()

    requested = set(data.getlist("players"))
    eligible = {
        str(registration.player_id): registration.player_id
        for registration in source.registrations.filter(
            status=Registration.Status.CONFIRMED, player__status=Player.Status.ACTIVE,
        )
    }
    if not requested <= eligible.keys():
        raise ValidationError("Select only confirmed active players from the source event.")
    selected = {eligible[key] for key in requested}
    if copy.max_players is not None and len(selected) > copy.max_players:
        raise ValidationError("The selected roster exceeds the new event capacity.")
    Registration.objects.bulk_create([
        Registration(event=copy, player_id=player_id, created_by=actor)
        for player_id in sorted(selected)
    ])

    if data.get("reuse_teams"):
        if copy.pairing_mode != source.pairing_mode or copy.division != source.division:
            raise ValidationError("Reuse complete teams only when division and pairing mode stay the same.")
        if copy.pairing_mode == PairingMode.INDIVIDUAL_SCRAMBLE:
            raise ValidationError("Individual Scramble has no fixed teams to reuse.")
        for team in source.teams.prefetch_related("members"):
            members = {member.player_id for member in team.members.all()}
            if len(members) == 2 and members <= selected:
                duplicate = Team.objects.create(event=copy, name=team.name, seed=team.seed)
                TeamMember.objects.bulk_create([
                    TeamMember(event=copy, team=duplicate, player_id=player_id)
                    for player_id in sorted(members)
                ])

    shift_days = data.get("shift_days")
    if shift_days not in ("", None):
        try:
            days = int(shift_days)
        except ValueError as error:
            raise ValidationError("Enter a whole number of days.") from error
        if not -3650 <= days <= 3650:
            raise ValidationError("Shift session dates by at most 3,650 days.")
        for session in source.play_sessions.filter(cancelled=False).prefetch_related("courts"):
            starts_at, ends_at = _shift(session.starts_at, days), _shift(session.ends_at, days)
            if starts_at <= timezone.now() or ends_at <= starts_at:
                raise ValidationError("Shift the copied sessions to future dates with valid times.")
            courts = [court for court in session.courts.all() if court.is_active]
            if not courts:
                raise ValidationError("A source session has no active courts.")
            copied_session = PlaySession.objects.create(
                event=copy, starts_at=starts_at, ends_at=ends_at,
                match_minutes=session.match_minutes, turnover_minutes=session.turnover_minutes,
                rest_minutes=session.rest_minutes,
            )
            copied_session.courts.set(courts)

    record_audit(
        organization_id=copy.organization_id, event_id=copy.id, actor_id=actor.id,
        action="event.duplicated", entity_type="event", entity_id=copy.id,
        details={"source": str(source.id), "players": len(selected), "shift_days": shift_days},
    )
    return copy
