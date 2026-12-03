from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from accounts.models import Membership, Organization, User
from people.models import Player
from venues.models import Court


class BootstrapOrganizationCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_superuser(
            "owner@example.com",
            password="Strong-test-password-2026",
        )

    def test_bootstrap_grants_first_owner_and_is_idempotent(self):
        call_command(
            "bootstrap_organization",
            owner_email="OWNER@example.com",
        )
        call_command(
            "bootstrap_organization",
            owner_email="owner@example.com",
        )

        organization = Organization.objects.get(
            slug="waco-regional-tennis-and-fitness-center"
        )
        membership = Membership.objects.get(organization=organization, user=self.owner)
        self.assertEqual(membership.role, Membership.Role.OWNER)
        self.assertEqual(membership.status, Membership.Status.ACTIVE)

    def test_non_superuser_cannot_bootstrap_as_owner(self):
        user = User.objects.create_user(
            "player@example.com",
            password="Strong-test-password-2026",
        )

        with self.assertRaisesMessage(CommandError, "must be a superuser"):
            call_command("bootstrap_organization", owner_email=user.email)


class DemoDataCommandTests(TestCase):
    @override_settings(DEBUG=False)
    def test_demo_data_is_rejected_outside_debug_mode(self):
        with self.assertRaisesMessage(CommandError, "only be loaded"):
            call_command("load_demo_data")

    @override_settings(DEBUG=True)
    def test_demo_data_uses_synthetic_names_and_is_repeatable(self):
        call_command("load_demo_data")
        call_command("load_demo_data")

        self.assertEqual(Organization.objects.count(), 1)
        self.assertEqual(Court.objects.count(), 3)
        self.assertEqual(Player.objects.count(), 6)
        self.assertTrue(
            Player.objects.filter(display_name="Demo Player 01").exists()
        )


    @override_settings(DEBUG=True)
    def test_demo_competitions_are_repeatable_drafts_with_complete_rosters(self):
        owner = User.objects.create_superuser("demo-owner@example.invalid", password="Synthetic-Test-Only")
        call_command("bootstrap_organization", owner_email=owner.email)
        call_command("load_demo_data", competitions=True)
        call_command("load_demo_data", competitions=True)
        organization = Organization.objects.get()
        self.assertEqual(organization.events.count(), 3)
        self.assertEqual(
            {event.name: event.registrations.count() for event in organization.events.all()},
            {"Demo Beginner Mixed": 12, "Demo Intermediate Scramble": 10, "Demo Advanced Men": 8},
        )
        self.assertEqual(organization.events.filter(status="draft").count(), 3)
        self.assertEqual(organization.events.get(name="Demo Beginner Mixed").teams.count(), 6)
