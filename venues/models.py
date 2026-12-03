import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Organization


class Court(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="courts"
    )
    label = models.CharField(max_length=40)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "label"], name="court_org_label_unique"
            ),
        ]
        ordering = ["label"]

    def __str__(self):
        return self.label

    def save(self, *args, **kwargs):
        self.label = self.label.strip()
        super().save(*args, **kwargs)


class PlaySession(models.Model):
    event = models.ForeignKey("competitions.Event", on_delete=models.PROTECT, related_name="play_sessions")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    courts = models.ManyToManyField(Court, related_name="play_sessions")
    match_minutes = models.PositiveSmallIntegerField(default=20)
    turnover_minutes = models.PositiveSmallIntegerField(default=5)
    rest_minutes = models.PositiveSmallIntegerField(default=0)
    cancelled = models.BooleanField(default=False)

    class Meta:
        ordering = ["starts_at", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(ends_at__gt=models.F("starts_at")), name="play_session_times_in_order"),
            models.CheckConstraint(condition=models.Q(match_minutes__gt=0), name="play_session_positive_duration"),
        ]

    def __str__(self):
        return timezone.localtime(self.starts_at).strftime("%a, %b %d at %I:%M %p")
