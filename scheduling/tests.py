from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connections, transaction
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Organization, User
from competitions.models import AccessToken, Division, Event, PairingMode, Registration, SkillLevel, Team, TeamMember
from competitions.services import issue_event_access_token
from people.models import Player
from scheduling.models import CourtBooking, PlayerBooking
from scheduling.pairing import round_robin, scramble
from scheduling.services import generate_preview, move_match, publish_schedule
from venues.models import Court, PlaySession


class PairingTests(SimpleTestCase):
    def test_full_round_robin_unique_pairs_and_fair_byes(self):
        for count, total in ((8, 28), (5, 10)):
            rounds = round_robin(range(count))
            matches = [pair for row in rounds for pair in row]
            self.assertEqual(len({frozenset(pair) for pair in matches}), total)
            self.assertEqual(Counter(player for pair in matches for player in pair), dict.fromkeys(range(count), count - 1))
            self.assertTrue(all(len({player for pair in row for player in pair}) == 2 * len(row) for row in rounds))
            if count == 5:
                self.assertEqual([len(row) for row in rounds], [2] * 5)

    def test_partial_round_robin_matches_target_without_repeats(self):
        for count, target in ((6, 3), (7, 4)):
            matches = [pair for row in round_robin(range(count), target) for pair in row]
            self.assertEqual(len({frozenset(pair) for pair in matches}), count * target // 2)
            self.assertEqual(Counter(player for pair in matches for player in pair), dict.fromkeys(range(count), target))
        with self.assertRaisesMessage(ValueError, "even number"):
            round_robin(range(5), 3)

    def test_scramble_is_seeded_balanced_and_rejects_impossible_target(self):
        matches, diagnostics = scramble(range(10), 4, 5)
        self.assertEqual((matches, diagnostics), scramble(range(10), 4, 5))
        self.assertEqual(len(matches), 10)
        appearances = Counter()
        for left, right in matches:
            self.assertEqual(len(set(left + right)), 4)
            appearances.update(left + right)
        self.assertEqual(appearances, dict.fromkeys(range(10), 4))
        with self.assertRaisesMessage(ValueError, "divisible by four"):
            scramble(range(7), 3, 5)


class ScheduleFixtures:
    def setUp(self):
        self.org = Organization.objects.create(name="Synthetic Facility", slug="synthetic")
        self.staff = User.objects.create_user("scheduler@example.invalid")
        self.membership = Membership.objects.create(organization=self.org, user=self.staff, role=Membership.Role.OWNER)
        self.court = Court.objects.create(organization=self.org, label="Court 2")
        self.other_court = Court.objects.create(organization=self.org, label="Court 7")
        self.start = timezone.now().replace(second=0, microsecond=0) + timedelta(days=7)

    def make_event(self, name, player_count=4, existing_players=None, court=None, duration=180):
        event = Event.objects.create(
            organization=self.org, created_by=self.staff, name=name,
            division=Division.SCRAMBLE, pairing_mode=PairingMode.INDIVIDUAL_SCRAMBLE,
            skill_level=SkillLevel.BEGINNER, status=Event.Status.REGISTRATION_CLOSED,
        )
        players = existing_players or [
            Player.objects.create(
                organization=self.org, display_name=f"{name} Player {index + 1}",
                contact_email=f"private{index}@example.invalid",
            ) for index in range(player_count)
        ]
        Registration.objects.bulk_create([Registration(event=event, player=player) for player in players])
        session = PlaySession.objects.create(
            event=event, starts_at=self.start, ends_at=self.start + timedelta(minutes=duration),
            match_minutes=20, turnover_minutes=5, rest_minutes=10,
        )
        session.courts.add(court or self.court)
        return event, players, session


class ScheduleTests(ScheduleFixtures, TestCase):
    def test_uses_selected_courts_and_respects_turnover_and_rest(self):
        event, players, session = self.make_event("Scramble", player_count=10)
        session.courts.add(self.other_court)
        Court.objects.create(organization=self.org, label="Court 11")
        version = generate_preview(self.staff, event.id, seed=3, target=4)
        self.assertEqual(version.diagnostics["total"], 10)
        self.assertEqual(version.diagnostics["unscheduled"], 0)
        self.assertEqual(version.diagnostics["minimum_matches"], 4)
        self.assertEqual(set(version.matches.values_list("court_id", flat=True)), {self.court.id, self.other_court.id})
        self.assertFalse(CourtBooking.objects.exists())
        publish_schedule(self.staff, event.id, version.id)
        self.assertEqual(CourtBooking.objects.count(), 10)
        self.assertEqual(PlayerBooking.objects.count(), 40)
        for player in players:
            periods = sorted(PlayerBooking.objects.filter(player=player).values_list("period", flat=True), key=lambda period: period.lower)
            self.assertEqual(len(periods), 4)
            self.assertTrue(all(first.upper <= second.lower for first, second in zip(periods, periods[1:])))
            self.assertTrue(all(period.upper - period.lower == timedelta(minutes=30) for period in periods))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.SCHEDULED)
        self.assertTrue(event.audit_entries.filter(action="schedule.published").exists())

    def test_fixed_team_scramble_uses_roster_pairs(self):
        event, players, _ = self.make_event("Teams", player_count=8)
        event.pairing_mode = PairingMode.TEAM_SCRAMBLE
        event.save(update_fields=["pairing_mode"])
        for index in range(0, len(players), 2):
            team = Team.objects.create(event=event, name=f"Team {index // 2 + 1}")
            TeamMember.objects.bulk_create([TeamMember(event=event, team=team, player=player) for player in players[index:index + 2]])
        version = generate_preview(self.staff, event.id, seed=12)
        self.assertEqual(version.matches.count(), 6)
        for match in version.matches.all():
            for side in match.sides.all():
                self.assertEqual(
                    set(side.participants.values_list("player_id", flat=True)),
                    set(side.team.members.values_list("player_id", flat=True)),
                )

    def test_in_progress_session_preview_leaves_time_to_publish(self):
        event, _, session = self.make_event("Session already started")
        session.starts_at = self.start - timedelta(minutes=5)
        session.save(update_fields=["starts_at"])
        with patch("scheduling.services.timezone.now", return_value=self.start):
            preview = generate_preview(self.staff, event.id, seed=1, target=1)
        first_match = preview.matches.get()
        self.assertEqual(first_match.starts_at, self.start + timedelta(minutes=5))

        with patch("scheduling.services.timezone.now", return_value=self.start + timedelta(minutes=1)):
            publish_schedule(self.staff, event.id, preview.id)
        self.assertTrue(event.schedules.get(pk=preview.id).active)

    def test_expired_preview_explains_the_passed_start(self):
        event, _, _ = self.make_event("Expired Preview")
        preview = generate_preview(self.staff, event.id, seed=1, target=1)
        with patch("scheduling.services.timezone.now", return_value=preview.matches.get().starts_at):
            with self.assertRaisesMessage(ValidationError, "A match start time has passed"):
                publish_schedule(self.staff, event.id, preview.id)
        self.assertFalse(CourtBooking.objects.exists())

    def test_stale_and_impossible_previews_do_not_commit(self):
        event, _, session = self.make_event("Short Window", duration=24)
        preview = generate_preview(self.staff, event.id, seed=1, target=1)
        self.assertEqual(preview.diagnostics["unscheduled"], 1)
        with self.assertRaisesMessage(ValidationError, "complete schedule"):
            publish_schedule(self.staff, event.id, preview.id)
        session.ends_at += timedelta(minutes=10)
        session.save(update_fields=["ends_at"])
        with self.assertRaisesMessage(ValidationError, "changed"):
            publish_schedule(self.staff, event.id, preview.id)
        self.assertFalse(CourtBooking.objects.exists())

    def test_direct_database_constraints_block_court_and_player_overlap(self):
        event, players, _ = self.make_event("First")
        other, _, _ = self.make_event("Second", existing_players=players)
        first = generate_preview(self.staff, event.id, 1, 1)
        second = generate_preview(self.staff, other.id, 1, 1)
        publish_schedule(self.staff, event.id, first.id)
        duplicate = second.matches.get()
        person = duplicate.participants.first()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CourtBooking.objects.create(match=duplicate, court=duplicate.court, period=(duplicate.starts_at, duplicate.court_until))
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlayerBooking.objects.create(participant=person, player=person.player, period=(duplicate.starts_at, duplicate.rest_until))

    def test_overlapping_player_cannot_publish_on_a_different_court(self):
        event, players, _ = self.make_event("First")
        other, _, _ = self.make_event("Second", existing_players=players, court=self.other_court)
        first = generate_preview(self.staff, event.id, 1, 1)
        second = generate_preview(self.staff, other.id, 1, 1)
        publish_schedule(self.staff, event.id, first.id)
        with self.assertRaisesMessage(ValidationError, "already booked"):
            publish_schedule(self.staff, other.id, second.id)
        self.assertFalse(other.schedules.filter(active=True).exists())

    def test_move_preserves_old_match_and_display_names(self):
        event, players, session = self.make_event("Move")
        version = generate_preview(self.staff, event.id, 1, 1)
        publish_schedule(self.staff, event.id, version.id)
        original = version.matches.get()
        names = set(original.participants.values_list("display_name", flat=True))
        players[0].display_name = "Changed Profile"
        players[0].save(update_fields=["display_name"])
        with self.assertRaisesMessage(ValidationError, "no longer fits"):
            move_match(self.staff, event.id, original.id, session.id, self.other_court.id, self.start)
        self.assertEqual(CourtBooking.objects.get().match_id, original.id)
        revised = move_match(self.staff, event.id, original.id, session.id, self.court.id, self.start + timedelta(minutes=10))
        moved = revised.matches.get()
        version.refresh_from_db()
        self.assertFalse(version.active)
        self.assertEqual(original.starts_at, self.start)
        self.assertEqual(moved.starts_at, self.start + timedelta(minutes=10))
        self.assertEqual(set(moved.participants.values_list("display_name", flat=True)), names)
        self.assertEqual(CourtBooking.objects.get().match_id, moved.id)

    def test_staff_can_add_a_replacement_session_but_cannot_cancel_a_booked_session(self):
        event, _, session = self.make_event("Replacement")
        version = generate_preview(self.staff, event.id, 1, 1)
        publish_schedule(self.staff, event.id, version.id)
        self.client.force_login(self.staff)
        cancel_url = reverse("schedule-session-cancel", args=[event.id, session.id])
        response = self.client.post(cancel_url, follow=True)
        self.assertContains(response, "Move the scheduled matches before cancelling this session.")
        session.refresh_from_db()
        self.assertFalse(session.cancelled)

        replacement_start = self.start + timedelta(days=1)
        response = self.client.post(
            reverse("schedule-session-add", args=[event.id]),
            {
                "starts_at": replacement_start.isoformat(),
                "ends_at": (replacement_start + timedelta(hours=2)).isoformat(),
                "courts": [self.other_court.id],
                "match_minutes": 20,
                "turnover_minutes": 5,
                "rest_minutes": 10,
            },
            follow=True,
        )
        self.assertContains(response, "Session saved.")
        replacement = event.play_sessions.exclude(id=session.id).get()
        move_match(self.staff, event.id, version.matches.get().id, replacement.id, self.other_court.id, replacement_start)
        self.assertContains(self.client.post(cancel_url, follow=True), "Session cancelled.")
        session.refresh_from_db()
        self.assertTrue(session.cancelled)

    def test_staff_and_public_views_expose_only_authorized_published_matches(self):
        event, players, _ = self.make_event("Staff Preview")
        spectator_url = reverse("spectator-event", args=[event.id])
        schedule_url = reverse("schedule-manage", args=[event.id])
        token, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        self.client.post(reverse("event-access", args=[event.id, "spectator"]), {"code": code})
        self.assertEqual(self.client.get(spectator_url).status_code, 200)
        player = User.objects.create_user("spectator@example.invalid")
        self.client.force_login(player)
        self.assertEqual(self.client.get(schedule_url).status_code, 404)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(schedule_url), "Generate a preview")
        self.assertEqual(self.client.post(reverse("schedule-preview", args=[event.id]), {"seed": 1, "target": 1}).status_code, 302)
        preview = event.schedules.get()
        self.assertContains(self.client.get(schedule_url), "Publish schedule")
        session = self.client.session
        session["event_access"] = {str(event.id): {"spectator": str(token.id)}}
        session.save()
        self.assertNotContains(self.client.get(spectator_url), players[0].display_name)
        self.assertEqual(self.client.post(reverse("schedule-publish", args=[event.id, preview.id])).status_code, 302)
        published = self.client.get(spectator_url)
        self.assertContains(published, players[0].display_name)
        self.assertNotContains(published, players[0].contact_email)
        players[0].linked_user = player
        players[0].save(update_fields=["linked_user"])
        EmailAddress.objects.create(user=player, email=player.email, primary=True, verified=True)
        self.client.force_login(player)
        self.assertContains(self.client.get(reverse("player-join", args=[event.id])), "Your matches")
        self.assertEqual(self.client.post(reverse("schedule-publish", args=[event.id, preview.id])).status_code, 404)


class ScheduleConcurrencyTests(ScheduleFixtures, TransactionTestCase):
    def test_concurrent_publications_leave_one_valid_schedule(self):
        first, _, _ = self.make_event("First")
        second, _, _ = self.make_event("Second")
        previews = [generate_preview(self.staff, event.id, 1, 1) for event in (first, second)]
        barrier = Barrier(2)

        def publish(version):
            try:
                barrier.wait(timeout=10)
                publish_schedule(self.staff, version.event_id, version.id)
                return "published"
            except ValidationError:
                return "conflict"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertCountEqual(executor.map(publish, previews), ["published", "conflict"])
        self.assertEqual(CourtBooking.objects.count(), 1)
        self.assertEqual(PlayerBooking.objects.count(), 4)
