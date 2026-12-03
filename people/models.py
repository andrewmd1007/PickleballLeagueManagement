import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from accounts.models import Organization


class Player(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="players"
    )
    linked_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="player_profiles",
        null=True,
        blank=True,
    )
    display_name = models.CharField(max_length=120)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=32, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ACTIVE
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "linked_user"],
                condition=Q(linked_user__isnull=False),
                name="player_org_linked_user_unique",
            ),
        ]
        ordering = ["display_name", "id"]

    def __str__(self):
        return self.display_name

    def save(self, *args, **kwargs):
        self.display_name = self.display_name.strip()
        self.contact_email = self.contact_email.strip().lower()
        self.contact_phone = self.contact_phone.strip()
        super().save(*args, **kwargs)
