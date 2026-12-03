from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from competitions.models import AccessToken, Event, Registration
from competitions.services import (
    has_approved_password_enrollment, issue_event_access_token, transition_event,
)
from people.models import Player
from results.services import score_context, submit_score
from scheduling.services import generate_preview, publish_schedule
from scheduling.tests import ScheduleFixtures


class PasswordEnrollmentTests(ScheduleFixtures, TestCase):
    def test_staff_identity_review_grants_only_the_requested_event(self):
        event, offline_players, _ = self.make_event("Staff approval", player_count=3)
        event.status = Event.Status.REGISTRATION_OPEN
        event.registration_mode = Event.RegistrationMode.SELF_SERVICE
        event.score_entry_mode = Event.ScoreEntryMode.VERIFIED
        event.save(update_fields=["status", "registration_mode", "score_entry_mode"])
        user = User.objects.create_user("player@example.invalid", password="Synthetic-password-42")
        player_client = self.client_class()
        player_client.force_login(user)
        join = reverse("player-join", args=[event.id])
        self.assertEqual(player_client.post(join, {"display_name": "Player"}).status_code, 302)
        self.assertFalse(Player.objects.filter(linked_user=user).exists())

        _, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.PLAYER)
        player_client.post(reverse("event-access", args=[event.id, "player"]), {"code": code})
        self.assertContains(player_client.get(join), "Request to join")
        self.assertEqual(player_client.post(join, {"display_name": offline_players[0].display_name}).status_code, 302)
        registration = event.registrations.get(player__linked_user=user)
        self.assertNotEqual(registration.player_id, offline_players[0].id)
        self.assertEqual(registration.status, Registration.Status.PENDING)
        self.assertTrue(registration.password_approval_requested)
        self.assertFalse(has_approved_password_enrollment(user, event))

        approval = reverse("registration-review", args=[event.id, registration.id])
        self.assertEqual(player_client.post(approval, {"status": "confirmed", "identity_confirmed": "yes"}).status_code, 404)
        self.client.force_login(self.staff)
        self.assertContains(self.client.post(approval, {"status": "confirmed"}, follow=True), "Confirm the player")
        self.client.post(approval, {"status": "confirmed", "identity_confirmed": "yes"})
        registration.refresh_from_db()
        self.assertEqual(registration.approved_password_account_id, user.id)
        self.assertFalse(EmailAddress.objects.filter(user=user, verified=True).exists())
        self.assertTrue(event.audit_entries.filter(action="registration.reviewed", details__password_account_approved=True).exists())

        transition_event(event.id, self.membership.id, Event.Status.REGISTRATION_CLOSED)
        version = generate_preview(self.staff, event.id, 1, 1)
        publish_schedule(self.staff, event.id, version.id)
        match = version.matches.get()
        self.assertContains(player_client.get(join), "Your matches")
        self.assertEqual(player_client.get(reverse("event-standings", args=[event.id])).status_code, 200)
        with patch("results.services.timezone.now", return_value=match.starts_at):
            card = submit_score(user, event.id, match.fixture_id, None, [(11, 7)])
        self.assertIsNone(card.official_id)

        other, _, session = self.make_event("Separate event", player_count=3, court=self.other_court)
        other.score_entry_mode = Event.ScoreEntryMode.VERIFIED
        other.save(update_fields=["score_entry_mode"])
        Registration.objects.create(event=other, player=registration.player, created_by=self.staff)
        other_version = generate_preview(self.staff, other.id, 2, 1)
        publish_schedule(self.staff, other.id, other_version.id)
        self.assertFalse(has_approved_password_enrollment(user, other))
        self.assertEqual(player_client.get(reverse("event-standings", args=[other.id])).status_code, 404)
        with self.assertRaises(PermissionDenied):
            score_context(user, other.id, other_version.matches.get().fixture_id)


    def test_player_home_works_without_code_and_shows_only_their_events(self):
        dashboard = reverse("player-home")
        login = reverse("account_login")
        self.assertRedirects(self.client.get(dashboard), f"{login}?next={dashboard}")
        self.assertContains(self.client.get(reverse("home")), "Player sign in")
        self.assertContains(self.client.get(reverse("home")), "Create player account")

        user = User.objects.create_user("dashboard@example.invalid", password="Synthetic-password-42")
        self.client.force_login(user)
        self.assertContains(self.client.get(dashboard), "Your events will appear here")
        enrolled, _, _ = self.make_event("My requested event")
        private, _, _ = self.make_event("Other private event")
        player = Player.objects.create(organization=self.org, linked_user=user, display_name="Synthetic Player")
        Registration.objects.create(
            event=enrolled, player=player, status=Registration.Status.PENDING,
            created_by=user, password_approval_requested=True,
        )
        page = self.client.get(dashboard)
        self.assertContains(page, "My requested event")
        self.assertContains(page, "Registration: Pending")
        self.assertNotContains(page, private.name)
        self.assertContains(self.client.get(reverse("player-join", args=[enrolled.id])), "Your registration")
