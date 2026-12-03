import uuid

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from accounts.models import Organization
from people.models import Player


class SkillLevel(models.TextChoices):
    BEGINNER = "beginner", "Beginner"
    INTERMEDIATE = "intermediate", "Intermediate"
    ADVANCED = "advanced", "Advanced"


class Division(models.TextChoices):
    MENS = "mens", "Men's"
    WOMENS = "womens", "Women's"
    MIXED = "mixed", "Mixed"
    SCRAMBLE = "scramble", "Scramble"


class PairingMode(models.TextChoices):
    FIXED_DOUBLES = "fixed_doubles", "Fixed doubles"
    INDIVIDUAL_SCRAMBLE = "individual_scramble", "Individual Scramble"
    TEAM_SCRAMBLE = "team_scramble", "Team Scramble"


class CompetitionFormat(models.TextChoices):
    ROUND_ROBIN = "round_robin", "Round robin"
    BRACKET = "bracket", "Single elimination"
    HYBRID = "hybrid", "Round robin and playoffs"


class League(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="leagues"
    )
    name = models.CharField(max_length=160)
    skill_level = models.CharField(max_length=16, choices=SkillLevel.choices)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_leagues",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "name"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(end_date__isnull=True)
                    | Q(start_date__isnull=True)
                    | Q(end_date__gte=F("start_date"))
                ),
                name="league_dates_in_order",
            ),
        ]

    def __str__(self):
        return self.name


class Event(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        REGISTRATION_OPEN = "registration_open", "Registration open"
        REGISTRATION_CLOSED = "registration_closed", "Registration closed"
        SCHEDULED = "scheduled", "Scheduled"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        ARCHIVED = "archived", "Archived"

    class RegistrationMode(models.TextChoices):
        ADMIN_ONLY = "admin_only", "Administrator-managed"
        SELF_SERVICE = "self_service", "Self-service"
        APPROVAL = "approval", "Self-service with approval"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="events"
    )
    league = models.ForeignKey(
        League,
        on_delete=models.PROTECT,
        related_name="events",
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    skill_level = models.CharField(max_length=16, choices=SkillLevel.choices)
    division = models.CharField(max_length=16, choices=Division.choices)
    pairing_mode = models.CharField(
        max_length=32,
        choices=PairingMode.choices,
        default=PairingMode.FIXED_DOUBLES,
    )
    competition_format = models.CharField(
        max_length=32,
        choices=CompetitionFormat.choices,
        default=CompetitionFormat.ROUND_ROBIN,
    )
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.DRAFT
    )
    registration_mode = models.CharField(
        max_length=20,
        choices=RegistrationMode.choices,
        default=RegistrationMode.ADMIN_ONLY,
    )
    max_players = models.PositiveSmallIntegerField(null=True, blank=True)
    waitlist_enabled = models.BooleanField(default=True)
    registration_opens_at = models.DateTimeField(null=True, blank=True)
    registration_closes_at = models.DateTimeField(null=True, blank=True)
    target_score = models.PositiveSmallIntegerField(
        default=11,
        choices=[(11, "11 points"), (15, "15 points"), (21, "21 points")],
    )
    win_by = models.PositiveSmallIntegerField(
        default=2, validators=[MinValueValidator(1)]
    )
    games_per_match = models.PositiveSmallIntegerField(
        default=1, choices=[(1, "One game"), (3, "Best of 3"), (5, "Best of 5")]
    )
    class ScoreEntryMode(models.TextChoices):
        STAFF = "staff", "Staff only"
        VERIFIED = "verified", "Players with opposing-side verification"

    score_entry_mode = models.CharField(
        max_length=12, choices=ScoreEntryMode.choices, default=ScoreEntryMode.STAFF,
    )
    score_cap = models.PositiveSmallIntegerField(null=True, blank=True)
    rules_version = models.PositiveSmallIntegerField(default=1)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(score_cap__isnull=True) | Q(score_cap__gte=F("target_score")),
                name="event_score_cap_at_least_target",
            ),
            models.CheckConstraint(
                condition=Q(max_players__isnull=True) | Q(max_players__gte=4),
                name="event_max_players_minimum",
            ),
            models.CheckConstraint(
                condition=(
                    Q(registration_closes_at__isnull=True)
                    | Q(registration_opens_at__isnull=True)
                    | Q(registration_closes_at__gt=F("registration_opens_at"))
                ),
                name="event_registration_dates_in_order",
            ),
        ]

    def clean(self):
        super().clean()
        if self.score_cap is not None and self.target_score is not None and self.score_cap < self.target_score:
            raise ValidationError({"score_cap": "The cap must be at least the target score."})
        if self.league_id and self.organization_id and self.skill_level:
            league = self.league
            if league.organization_id != self.organization_id:
                raise ValidationError(
                    {"league": "The league must belong to this organization."}
                )
            if league.skill_level != self.skill_level:
                raise ValidationError(
                    {"skill_level": "The event skill level must match its league."}
                )
        if (
            self.division != Division.SCRAMBLE
            and self.pairing_mode != PairingMode.FIXED_DOUBLES
        ):
            raise ValidationError(
                {
                    "pairing_mode": (
                        "Scramble pairing modes require the Scramble division."
                    )
                }
            )
        if (
            self.division == Division.SCRAMBLE
            and self.pairing_mode == PairingMode.FIXED_DOUBLES
        ):
            raise ValidationError(
                {"pairing_mode": "Choose Individual or Team Scramble for this division."}
            )

    @property
    def registration_is_open(self):
        now = timezone.now()
        return (
            self.status == self.Status.REGISTRATION_OPEN
            and (self.registration_opens_at is None or self.registration_opens_at <= now)
            and (
                self.registration_closes_at is None
                or self.registration_closes_at > now
            )
        )

    def __str__(self):
        return self.name


class Registration(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending approval"
        CONFIRMED = "confirmed", "Confirmed"
        WAITLISTED = "waitlisted", "Waitlisted"
        WITHDRAWN = "withdrawn", "Withdrawn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(
        Event, on_delete=models.PROTECT, related_name="registrations"
    )
    player = models.ForeignKey(
        Player, on_delete=models.PROTECT, related_name="event_registrations"
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.CONFIRMED
    )
    password_approval_requested = models.BooleanField(default=False)
    approved_password_account = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="approved_event_registrations",
    )
    registered_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_registrations",
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["registered_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(approved_password_account__isnull=True) | Q(
                    status="confirmed", password_approval_requested=True,
                    created_by__isnull=False, approved_password_account=F("created_by"),
                ),
                name="registration_password_approval_scoped",
            ),
            models.UniqueConstraint(
                fields=["event", "player"], name="registration_event_player_unique"
            ),
        ]

    def __str__(self):
        return f"{self.player} — {self.event}"


class Team(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="teams")
    name = models.CharField(max_length=120, blank=True)
    seed = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["seed", "name", "created_at"]

    def __str__(self):
        return self.name or f"Team in {self.event}"


class TeamMember(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="team_members")
    team = models.ForeignKey(Team, on_delete=models.PROTECT, related_name="members")
    player = models.ForeignKey(
        Player, on_delete=models.PROTECT, related_name="event_teams"
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["event", "player"], name="team_member_event_player_unique"
            ),
            models.UniqueConstraint(
                fields=["team", "player"], name="team_member_team_player_unique"
            ),
        ]

    def clean(self):
        super().clean()
        if self.team_id and self.event_id and self.team.event_id != self.event_id:
            raise ValidationError({"event": "The team must belong to this event."})
        if (
            self.player_id
            and self.event_id
            and self.player.organization_id != self.event.organization_id
        ):
            raise ValidationError(
                {"player": "The player must belong to this event's organization."}
            )


class TeamInvitation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        REVOKED = "revoked", "Revoked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(
        Team, on_delete=models.PROTECT, related_name="invitations"
    )
    email = models.EmailField()
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sent_team_invitations",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["team"],
                condition=Q(status="pending"),
                name="one_pending_team_invitation",
            ),
        ]


class PlayerClaimRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    player = models.ForeignKey(
        Player, on_delete=models.PROTECT, related_name="claim_requests"
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="player_claim_requests",
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="resolved_player_claims",
        null=True,
        blank=True,
    )
    resolution_reason = models.CharField(max_length=240, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["player"],
                condition=Q(status="pending"),
                name="one_pending_claim_per_player",
            ),
        ]


class ClaimInvitation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REVOKED = "revoked", "Revoked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    player = models.ForeignKey(
        Player, on_delete=models.PROTECT, related_name="claim_invitations"
    )
    email = models.EmailField(blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sent_claim_invitations",
    )
    accepted_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="accepted_claim_invitations",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["player"],
                condition=Q(status="pending"),
                name="one_pending_claim_invitation",
            ),
        ]


class EventTemplate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="event_templates"
    )
    name = models.CharField(max_length=120)
    settings = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_event_templates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "name"],
                name="event_template_org_name_unique",
            ),
        ]
        ordering = ["name"]


class AccessToken(models.Model):
    class Purpose(models.TextChoices):
        PLAYER = "player", "Player registration"
        SPECTATOR = "spectator", "Spectator access"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(
        Event, on_delete=models.PROTECT, related_name="access_tokens"
    )
    purpose = models.CharField(max_length=16, choices=Purpose.choices)
    token_hash = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="issued_event_access_tokens",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["event", "purpose"],
                condition=Q(is_active=True),
                name="one_active_event_token_per_purpose",
            ),
            models.CheckConstraint(
                condition=(
                    Q(is_active=True, revoked_at__isnull=True)
                    | Q(is_active=False, revoked_at__isnull=False)
                ),
                name="event_token_revocation_consistent",
            ),
        ]


class AccessCodeRateLimit(models.Model):
    fingerprint = models.CharField(max_length=64, unique=True)
    window_started_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "competition_access_rate_limit"
