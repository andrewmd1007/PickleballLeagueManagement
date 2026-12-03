from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import User
from competitions.models import AccessToken, Event, PairingMode, Team, TeamMember
from competitions.services import issue_event_access_token, revoke_event_access_token
from results.models import Scorecard, Submission
from results.rules import validate_games
from results.services import review_score, submit_score
from results.standings import event_standings
from scheduling.services import generate_preview, move_match, publish_schedule
from scheduling.tests import ScheduleFixtures


class ScoreRulesTests(SimpleTestCase):
    def test_first_legal_score_and_cap(self):
        for target in (11, 15, 21):
            self.assertEqual(validate_games([(target, target - 2)], target, 2, 1), 1)
            self.assertEqual(validate_games([(target - 1, target + 1)], target, 2, 1), 2)
            with self.assertRaises(ValidationError):
                validate_games([(target + 1, target - 3)], target, 2, 1)
            with self.assertRaises(ValidationError):
                validate_games([(target, target - 1)], target, 2, 1)
        self.assertEqual(validate_games([(15, 14)], 11, 2, 1, cap=15), 1)
        with self.assertRaises(ValidationError):
            validate_games([(16, 14)], 11, 2, 1, cap=15)

    def test_best_of_series_stops_at_majority(self):
        self.assertEqual(validate_games([(11, 7), (11, 9)], 11, 2, 3), 1)
        self.assertEqual(validate_games([(7, 11), (11, 9), (11, 0)], 11, 2, 3), 1)
        self.assertEqual(validate_games([(7, 11), (6, 11), (0, 11)], 11, 2, 5), 2)
        for games in ([(11, 7)], [(11, 7), (11, 7), (7, 11)], [(11, -1), (11, 7)], [(11, 11), (11, 7)]):
            with self.assertRaises(ValidationError):
                validate_games(games, 11, 2, 3)


class ResultFixtures(ScheduleFixtures):
    def prepared_match(self, *, verified=True, target=1, series=1):
        event, _, session = self.make_event("Results", duration=180)
        event.games_per_match = series
        if verified:
            event.score_entry_mode = Event.ScoreEntryMode.VERIFIED
        event.save(update_fields=["games_per_match", "score_entry_mode"])
        version = generate_preview(self.staff, event.id, 2, target)
        publish_schedule(self.staff, event.id, version.id)
        return event, version, version.matches.first(), session

    def side_users(self, match, number):
        users = []
        for index, participant in enumerate(match.participants.filter(side__number=number), start=1):
            user = User.objects.create_user(f"side{number}player{index}@example.invalid")
            player = participant.player
            player.linked_user = user
            player.save(update_fields=["linked_user"])
            EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
            users.append(user)
        return users


class ResultTests(ResultFixtures, TestCase):
    def test_opposing_verification_dispute_and_staff_resolution(self):
        event, _, match, _ = self.prepared_match(series=3)
        player, teammate = self.side_users(match, 1)
        opponent, _ = self.side_users(match, 2)
        with patch("results.services.timezone.now", return_value=match.starts_at):
            card = submit_score(player, event.id, match.fixture_id, None, [(11, 7), (11, 9)])
            retry = submit_score(player, event.id, match.fixture_id, None, [(11, 7), (11, 9)])
            self.assertEqual(card.latest_id, retry.latest_id)
        self.assertEqual(card.status, Scorecard.Status.PENDING)
        self.assertTrue(all(row.played == 0 for row in event_standings(event)))
        with self.assertRaises(PermissionDenied):
            review_score(teammate, event.id, match.fixture_id, card.latest_id, "confirm")
        disputed = review_score(opponent, event.id, match.fixture_id, card.latest_id, "dispute", "Wrong end score")
        self.assertEqual(disputed.status, Scorecard.Status.DISPUTED)
        self.assertTrue(all(row.played == 0 for row in event_standings(event)))
        with self.assertRaisesMessage(ValidationError, "reason"):
            review_score(self.staff, event.id, match.fixture_id, card.latest_id, "confirm")
        confirmed = review_score(self.staff, event.id, match.fixture_id, card.latest_id, "confirm", "Verified score sheet")
        self.assertEqual(confirmed.status, Scorecard.Status.CONFIRMED)
        standings = event_standings(event)
        self.assertEqual([(row.rank, row.points_for, row.differential) for row in standings], [(1, 22, 6), (1, 22, 6), (3, 16, -6), (3, 16, -6)])

    def test_opponent_can_confirm_only_the_current_submission(self):
        event, _, match, _ = self.prepared_match()
        player, _ = self.side_users(match, 1)
        opponent, _ = self.side_users(match, 2)
        with patch("results.services.timezone.now", return_value=match.starts_at):
            first = submit_score(player, event.id, match.fixture_id, None, [(11, 7)])
            newer = submit_score(player, event.id, match.fixture_id, first.latest_id, [(11, 6)])
        with self.assertRaisesMessage(ValidationError, "changed"):
            review_score(opponent, event.id, match.fixture_id, first.latest_id, "confirm")
        card = review_score(opponent, event.id, match.fixture_id, newer.latest_id, "confirm")
        self.assertEqual(card.official_id, newer.latest_id)

    def test_staff_correction_keeps_original_and_forfeit_awards_no_points(self):
        event, _, match, _ = self.prepared_match(verified=False)
        player, _ = self.side_users(match, 1)
        with self.assertRaises(PermissionDenied):
            submit_score(player, event.id, match.fixture_id, None, [(11, 7)])
        first = submit_score(self.staff, event.id, match.fixture_id, None, [(11, 7)])
        with self.assertRaisesMessage(ValidationError, "reason"):
            submit_score(self.staff, event.id, match.fixture_id, first.latest_id, [(8, 11)])
        corrected = submit_score(
            self.staff, event.id, match.fixture_id, first.latest_id, [],
            kind=Submission.Kind.FORFEIT, winner=2, reason="No show",
        )
        self.assertEqual(corrected.status, Scorecard.Status.FORFEITED)
        self.assertEqual(corrected.submissions.count(), 2)
        self.assertEqual(first.latest.games.get().side_one, 11)
        self.assertEqual([(row.wins, row.points_for, row.forfeits) for row in event_standings(event)], [(1, 0, 1), (1, 0, 1), (0, 0, 1), (0, 0, 1)])
        self.assertTrue(event.audit_entries.filter(action="score.corrected").exists())
        final = submit_score(
            self.staff, event.id, match.fixture_id, corrected.latest_id, [],
            kind=Submission.Kind.CANCELLATION, reason="Double no show",
        )
        self.assertEqual(final.status, Scorecard.Status.CANCELLED)
        self.assertTrue(all(row.played == 0 for row in event_standings(event)))

    def test_staff_override_requires_reason_and_is_flagged(self):
        event, _, match, _ = self.prepared_match()
        with self.assertRaisesMessage(ValidationError, "first legal"):
            submit_score(self.staff, event.id, match.fixture_id, None, [(12, 8)])
        with self.assertRaisesMessage(ValidationError, "reason"):
            submit_score(self.staff, event.id, match.fixture_id, None, [(12, 8)], override=True)
        card = submit_score(
            self.staff, event.id, match.fixture_id, None, [(12, 8)],
            override=True, reason="Authorized house-rule exception",
        )
        self.assertTrue(card.official.overridden)
        token, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        self.client.post(reverse("event-access", args=[event.id, "spectator"]), {"code": code})
        response = self.client.get(reverse("spectator-event", args=[event.id]))
        self.assertContains(response, "Staff override")
        self.assertNotContains(response, card.official.reason)

    def test_fixed_team_ranking_counts_points_once_and_points_precede_differential(self):
        event, players, _ = self.make_event("Fixed", player_count=8)
        event.pairing_mode = PairingMode.TEAM_SCRAMBLE
        event.save(update_fields=["pairing_mode"])
        for index in range(0, len(players), 2):
            team = Team.objects.create(event=event, name=f"Pair {index // 2 + 1}")
            TeamMember.objects.bulk_create([TeamMember(event=event, team=team, player=player) for player in players[index:index + 2]])
        version = generate_preview(self.staff, event.id, 3)
        publish_schedule(self.staff, event.id, version.id)
        first = version.matches.first()
        seen_teams = set(first.sides.values_list("team_id", flat=True))
        second = next(match for match in version.matches.all() if not seen_teams.intersection(match.sides.values_list("team_id", flat=True)))
        top_name = first.sides.get(number=1).display_name
        submit_score(self.staff, event.id, first.fixture_id, None, [(12, 10)])
        submit_score(self.staff, event.id, second.fixture_id, None, [(11, 0)])
        standings = event_standings(event)
        self.assertEqual(standings[0].name, top_name)
        self.assertEqual([row.points_for for row in standings[:2]], [12, 11])
        self.assertEqual([row.differential for row in standings[:2]], [2, 11])

    def test_schedule_revision_keeps_score_and_refuses_to_move_scored_fixture(self):
        event, version, scored, session = self.prepared_match(target=2, verified=False)
        score = submit_score(self.staff, event.id, scored.fixture_id, None, [(11, 7)])
        with self.assertRaisesMessage(ValidationError, "submitted results"):
            move_match(self.staff, event.id, scored.id, session.id, self.court.id, self.start + timedelta(minutes=5))
        other = version.matches.exclude(pk=scored.pk).get()
        revised = move_match(self.staff, event.id, other.id, session.id, self.court.id, self.start + timedelta(minutes=80))
        self.assertEqual(revised.matches.get(fixture=scored.fixture).fixture.scorecard.official_id, score.official_id)
        self.assertEqual(sum(row.wins for row in event_standings(event)), 2)

    def test_score_and_standings_requests_hide_pending_results_and_enforce_grants(self):
        event, _, match, _ = self.prepared_match()
        player, _ = self.side_users(match, 1)
        opponent, _ = self.side_users(match, 2)
        token, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        spectator = self.client_class()
        spectator.post(reverse("event-access", args=[event.id, "spectator"]), {"code": code})
        spectator_url = reverse("spectator-event", args=[event.id])
        score_url = reverse("score-match", args=[event.id, match.fixture_id])
        standings_url = reverse("event-standings", args=[event.id])
        self.assertEqual(spectator.get(score_url).status_code, 302)
        self.assertContains(spectator.get(standings_url), "Official standings")
        self.client.force_login(player)
        self.assertContains(self.client.get(score_url), "Submit for verification")
        with patch("results.services.timezone.now", return_value=match.starts_at):
            response = self.client.post(score_url, {
                "action": "submit", "match_revision": match.pk,
                "game_1_side_1": 11, "game_1_side_2": 7,
            })
        self.assertEqual(response.status_code, 302)
        card = Scorecard.objects.get(fixture=match.fixture)
        self.assertNotContains(spectator.get(spectator_url), "Game 1")
        export = reverse("event-scores-csv", args=[event.id])
        self.assertEqual(len(spectator.get(export).content.splitlines()), 1)
        self.client.force_login(opponent)
        self.assertContains(self.client.get(score_url), "Review this submission")
        self.assertEqual(self.client.post(score_url, {"action": "review", "expected": card.latest_id, "decision": "confirm"}).status_code, 302)
        self.assertContains(spectator.get(spectator_url), "Game 1")
        self.assertEqual(len(spectator.get(export).content.splitlines()), 2)
        self.assertEqual(spectator.get(reverse("event-standings-csv", args=[event.id]))["Content-Type"], "text/csv")
        revoke_event_access_token(event.id, self.membership.id, token.id)
        self.assertEqual(spectator.get(standings_url).status_code, 404)


class ResultConcurrencyTests(ResultFixtures, TransactionTestCase):
    def test_opposing_first_submissions_leave_one_version(self):
        event, _, match, _ = self.prepared_match()
        one, _ = self.side_users(match, 1)
        two, _ = self.side_users(match, 2)
        barrier = Barrier(2)

        def post(user, scores):
            try:
                barrier.wait(timeout=10)
                submit_score(user, event.id, match.fixture_id, None, [scores])
                return "saved"
            except ValidationError:
                return "conflict"
            finally:
                connections.close_all()

        with patch("results.services.timezone.now", return_value=match.starts_at):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(post, one, (11, 7)), executor.submit(post, two, (7, 11))]
                self.assertCountEqual([future.result() for future in futures], ["saved", "conflict"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertIsNone(Scorecard.objects.get().official_id)
