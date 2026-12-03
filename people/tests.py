from django.db import IntegrityError, transaction
from django.test import TestCase

from accounts.models import Organization, User
from people.models import Player


class PlayerDirectoryTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Directory Test Facility",
            slug="directory-test-facility",
        )

    def test_same_name_can_exist_without_automatic_merge(self):
        first = Player.objects.create(
            organization=self.organization,
            display_name="Jordan Lee",
        )
        second = Player.objects.create(
            organization=self.organization,
            display_name="Jordan Lee",
        )

        self.assertNotEqual(first.id, second.id)
        self.assertEqual(
            Player.objects.filter(
                organization=self.organization,
                display_name="Jordan Lee",
            ).count(),
            2,
        )

    def test_one_account_has_at_most_one_profile_per_organization(self):
        user = User.objects.create_user(
            "player@example.com", password="Strong-test-password-2026"
        )
        Player.objects.create(
            organization=self.organization,
            linked_user=user,
            display_name="Player One",
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Player.objects.create(
                organization=self.organization,
                linked_user=user,
                display_name="Player One Again",
            )
