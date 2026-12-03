from django.conf import settings
from django.db import models
from django.db.models import Q


class Scorecard(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending verification"
        DISPUTED = "disputed", "Disputed"
        CONFIRMED = "confirmed", "Confirmed"
        FORFEITED = "forfeited", "Forfeited"
        CANCELLED = "cancelled", "Cancelled"

    fixture = models.OneToOneField("scheduling.Fixture", on_delete=models.PROTECT, related_name="scorecard")
    status = models.CharField(max_length=12, choices=Status.choices)
    latest = models.ForeignKey("Submission", on_delete=models.PROTECT, null=True, related_name="+")
    official = models.ForeignKey("Submission", on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(status__in=["pending", "disputed"], official__isnull=True)
                    | Q(status__in=["confirmed", "forfeited", "cancelled"], official__isnull=False)
                ),
                name="results_official_only_for_final_scorecard",
            ),
        ]


class Submission(models.Model):
    class Kind(models.TextChoices):
        SCORED = "scored", "Scored"
        FORFEIT = "forfeit", "Forfeit"
        CANCELLATION = "cancellation", "Cancellation"

    scorecard = models.ForeignKey(Scorecard, on_delete=models.PROTECT, related_name="submissions")
    version = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    submitted_side = models.PositiveSmallIntegerField(null=True)
    winner = models.PositiveSmallIntegerField(null=True)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    reason = models.CharField(max_length=500, blank=True)
    overridden = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["scorecard", "version"], name="results_unique_submission_version"),
            models.CheckConstraint(
                condition=Q(submitted_side__isnull=True) | Q(submitted_side__in=[1, 2]),
                name="results_valid_submitting_side",
            ),
            models.CheckConstraint(
                condition=Q(kind="cancellation", winner__isnull=True) | Q(kind__in=["scored", "forfeit"], winner__in=[1, 2], winner__isnull=False),
                name="results_valid_submission_winner",
            ),
        ]


class GameScore(models.Model):
    submission = models.ForeignKey(Submission, on_delete=models.PROTECT, related_name="games")
    number = models.PositiveSmallIntegerField()
    side_one = models.PositiveSmallIntegerField()
    side_two = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["submission", "number"], name="results_unique_game_number"),
            models.CheckConstraint(condition=Q(number__gte=1, number__lte=5) & ~Q(side_one=models.F("side_two")), name="results_valid_game"),
        ]
