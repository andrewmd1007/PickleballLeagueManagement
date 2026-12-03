from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q


class ScheduleVersion(models.Model):
    event = models.ForeignKey("competitions.Event", on_delete=models.PROTECT, related_name="schedules")
    seed = models.BigIntegerField()
    target = models.PositiveSmallIntegerField(null=True, blank=True)
    fingerprint = models.CharField(max_length=64)
    diagnostics = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event"], condition=Q(active=True), name="schedule_one_active_version"),
            models.CheckConstraint(condition=Q(active=False) | Q(published_at__isnull=False), name="schedule_active_requires_publication"),
        ]


class Fixture(models.Model):
    event = models.ForeignKey("competitions.Event", on_delete=models.PROTECT)


class Match(models.Model):
    fixture = models.ForeignKey(Fixture, on_delete=models.PROTECT, related_name="revisions")
    version = models.ForeignKey(ScheduleVersion, on_delete=models.PROTECT, related_name="matches")
    session = models.ForeignKey("venues.PlaySession", on_delete=models.PROTECT)
    court = models.ForeignKey("venues.Court", on_delete=models.PROTECT)
    round_number = models.PositiveIntegerField()
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    court_until = models.DateTimeField()
    rest_until = models.DateTimeField()

    class Meta:
        ordering = ["starts_at", "court__label", "id"]
        constraints = [
            models.UniqueConstraint(fields=["fixture", "version"], name="schedule_fixture_per_version"),
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at"), court_until__gte=F("ends_at"), rest_until__gte=F("ends_at")),
                name="schedule_match_times_in_order",
            ),
        ]


class MatchSide(models.Model):
    match = models.ForeignKey(Match, on_delete=models.PROTECT, related_name="sides")
    number = models.PositiveSmallIntegerField()
    team = models.ForeignKey("competitions.Team", on_delete=models.PROTECT, null=True, blank=True)
    display_name = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["match", "number"], name="schedule_match_unique_side"),
            models.CheckConstraint(condition=Q(number__in=[1, 2]), name="schedule_match_side_number"),
        ]


class MatchParticipant(models.Model):
    match = models.ForeignKey(Match, on_delete=models.PROTECT, related_name="participants")
    side = models.ForeignKey(MatchSide, on_delete=models.PROTECT, related_name="participants")
    player = models.ForeignKey("people.Player", on_delete=models.PROTECT)
    display_name = models.CharField(max_length=160)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["match", "player"], name="schedule_match_unique_player"),
        ]


class CourtBooking(models.Model):
    match = models.OneToOneField(Match, on_delete=models.PROTECT, related_name="court_booking")
    court = models.ForeignKey("venues.Court", on_delete=models.PROTECT)
    period = DateTimeRangeField()

    class Meta:
        constraints = [
            ExclusionConstraint(
                name="schedule_no_court_overlap",
                expressions=[("court", RangeOperators.EQUAL), ("period", RangeOperators.OVERLAPS)],
            ),
        ]


class PlayerBooking(models.Model):
    participant = models.OneToOneField(MatchParticipant, on_delete=models.PROTECT, related_name="booking")
    player = models.ForeignKey("people.Player", on_delete=models.PROTECT)
    period = DateTimeRangeField()

    class Meta:
        constraints = [
            ExclusionConstraint(
                name="schedule_no_player_overlap",
                expressions=[("player", RangeOperators.EQUAL), ("period", RangeOperators.OVERLAPS)],
            ),
        ]
