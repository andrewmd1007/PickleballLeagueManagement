from django.db import models
from django.db.models import Q


class Bracket(models.Model):
    event = models.OneToOneField("competitions.Event", on_delete=models.PROTECT, related_name="bracket")
    random_seed = models.BigIntegerField(null=True)
    qualification = models.JSONField(default=list)
    published_at = models.DateTimeField(auto_now_add=True)


class Seed(models.Model):
    bracket = models.ForeignKey(Bracket, on_delete=models.PROTECT, related_name="seeds")
    team = models.ForeignKey("competitions.Team", on_delete=models.PROTECT, related_name="playoff_seeds")
    number = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=250)
    players = models.JSONField()

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["bracket", "number"], name="playoff_unique_seed_number"),
            models.UniqueConstraint(fields=["bracket", "team"], name="playoff_unique_seed_team"),
        ]


class BracketMatch(models.Model):
    bracket = models.ForeignKey(Bracket, on_delete=models.PROTECT, related_name="nodes")
    fixture = models.OneToOneField("scheduling.Fixture", on_delete=models.PROTECT, related_name="playoff_node")
    round_number = models.PositiveSmallIntegerField()
    position = models.PositiveSmallIntegerField()
    third_place = models.BooleanField(default=False)
    left_seed = models.ForeignKey(Seed, null=True, on_delete=models.PROTECT, related_name="+")
    right_seed = models.ForeignKey(Seed, null=True, on_delete=models.PROTECT, related_name="+")
    left_source = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="+")
    right_source = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["round_number", "position"]
        constraints = [
            models.UniqueConstraint(fields=["bracket", "round_number", "position"], name="playoff_unique_slot"),
            models.CheckConstraint(
                condition=(Q(left_seed__isnull=True) | Q(left_source__isnull=True))
                & (Q(right_seed__isnull=True) | Q(right_source__isnull=True)),
                name="playoff_seed_or_source",
            ),
        ]
