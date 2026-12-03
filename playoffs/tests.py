from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import User
from competitions.models import AccessToken, CompetitionFormat, Event, PairingMode, Team, TeamMember
from competitions.services import issue_event_access_token
from playoffs.models import Bracket
from playoffs.pairing import first_round_seeds
from playoffs.services import allocate_ready, bracket_rows, preview_bracket, publish_bracket
from results.models import Submission
from results.services import review_score, submit_score
from results.standings import event_standings
from scheduling.services import generate_preview, move_match, publish_schedule, published_matches
from scheduling.tests import ScheduleFixtures
from venues.models import PlaySession


class PairingTests(SimpleTestCase):
    def test_six_seeds_have_two_top_seed_byes_and_no_empty_pair(self):
        pairs = first_round_seeds(6)
        self.assertEqual(len(pairs), 4)
        self.assertEqual({left or right for left, right in pairs if None in (left, right)}, {1, 2})
        self.assertNotIn((None, None), pairs)


class PlayoffFixtures(ScheduleFixtures):
    def fixed_event(self, count=6, format=CompetitionFormat.BRACKET, minutes=720):
        event, players, session = self.make_event("Fixed playoff", player_count=count * 2, duration=minutes)
        event.competition_format = format
        event.pairing_mode = PairingMode.TEAM_SCRAMBLE
        event.save(update_fields=["competition_format", "pairing_mode"])
        session.courts.add(self.other_court)
        teams = []
        for index in range(count):
            team = Team.objects.create(event=event, name=f"Team {index + 1}", seed=index + 1)
            teams.append(team)
            TeamMember.objects.bulk_create([
                TeamMember(event=event, team=team, player=player)
                for player in players[index * 2:index * 2 + 2]
            ])
        return event, teams, session

    def publish(self, event, **options):
        preview = preview_bracket(event, **options)
        bracket = publish_bracket(self.staff, event.id, preview.fingerprint, **options)
        event.refresh_from_db()
        return bracket

    def score(self, event, fixture_id, scores=(11, 7), **extra):
        return submit_score(self.staff, event.id, fixture_id, extra.pop("expected", None), [scores], **extra)


class PlayoffTests(PlayoffFixtures, TestCase):
    def test_six_teams_play_five_matches_with_two_unscored_byes(self):
        event, _, _ = self.fixed_event()
        bracket = self.publish(event)
        self.assertEqual(sum(row["bye"] for row in bracket_rows(bracket)), 2)
        scored = set()
        for _ in range(3):
            for match in list(published_matches(event)):
                if match.fixture_id not in scored:
                    self.score(event, match.fixture_id)
                    scored.add(match.fixture_id)
        rows = bracket_rows(bracket)
        self.assertEqual(len(scored), 5)
        self.assertEqual(rows[-1]["winner"].seed.number, 1)
        self.assertEqual(event_standings(event), [])
        self.assertFalse(any(row["match"] for row in rows if row["bye"]))

    def test_third_place_uses_semifinal_losers(self):
        event, _, _ = self.fixed_event(count=4)
        bracket = self.publish(event, third_place=True)
        opening = list(published_matches(event))
        expected_losers = {match.sides.get(number=2).team_id for match in opening}
        for match in opening:
            self.score(event, match.fixture_id)
        third = bracket.nodes.get(third_place=True)
        match = published_matches(event).get(fixture=third.fixture)
        self.assertEqual(set(match.sides.values_list("team_id", flat=True)), expected_losers)

    def test_safe_correction_updates_future_slots_and_blocks_after_start(self):
        event, _, session = self.fixed_event(count=4)
        bracket = self.publish(event)
        opening = list(published_matches(event))
        first = self.score(event, opening[0].fixture_id)
        self.score(event, opening[1].fixture_id)
        final_node = bracket.nodes.get(round_number=2)
        final = published_matches(event).get(fixture=final_node.fixture)
        with self.assertRaisesMessage(ValidationError, "preceding"):
            move_match(self.staff, event.id, final.id, session.id, self.court.id, self.start)
        original_final_id = final.id
        amended = self.score(event, opening[0].fixture_id, (7, 11), expected=first.latest_id, reason="Sheet correction")
        final = published_matches(event).get(fixture=final_node.fixture)
        self.assertNotEqual(final.id, original_final_id)
        self.assertIn(opening[0].sides.get(number=2).team_id, final.sides.values_list("team_id", flat=True))
        with self.assertRaisesMessage(ValidationError, "assignment changed"):
            self.score(event, final_node.fixture_id, match_revision=original_final_id)
        with patch("playoffs.services.timezone.now", return_value=final.starts_at):
            with self.assertRaisesMessage(ValidationError, "has started"):
                self.score(event, opening[0].fixture_id, (11, 7), expected=amended.latest_id, reason="Another correction")
        amended.refresh_from_db()
        self.assertEqual(amended.official.winner, 2)
        self.assertEqual(amended.submissions.count(), 2)

    def test_hybrid_requires_official_scores_and_audits_exact_cutoff_ties(self):
        event, teams, _ = self.fixed_event(count=4, format=CompetitionFormat.HYBRID)
        pool = generate_preview(self.staff, event.id, 4)
        publish_schedule(self.staff, event.id, pool.id)
        event.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "every qualifying"):
            preview_bracket(event, advance=2)
        for match in list(published_matches(event)):
            submit_score(self.staff, event.id, match.fixture_id, None, [], kind=Submission.Kind.CANCELLATION, reason="Synthetic double no show")
        with self.assertRaisesMessage(ValidationError, "Cutoff tie"):
            preview_bracket(event, advance=2)
        selected = [teams[0].id, teams[2].id]
        bracket = self.publish(event, advance=2, tie_teams=selected, reason="Facility tie decision")
        self.assertEqual(set(bracket.seeds.values_list("team_id", flat=True)), set(selected))
        self.assertEqual(sum(row["qualified"] for row in bracket.qualification), 2)
        self.assertEqual(event.audit_entries.get(action="playoffs.published").details["tie_reason"], "Facility tie decision")
        final = published_matches(event).get(fixture=bracket.nodes.get().fixture)
        self.assertGreaterEqual(final.starts_at, max(match.ends_at for match in pool.matches.exclude(fixture=final.fixture)))
        self.score(event, final.fixture_id)
        self.assertTrue(all(row.played == 0 for row in event_standings(event)))

    def test_openers_require_available_time_and_preview_is_private(self):
        event, _, _ = self.fixed_event(count=4, minutes=24)
        preview = preview_bracket(event, random_seed=7)
        self.assertEqual(preview.teams, preview_bracket(event, random_seed=7).teams)
        with self.assertRaisesMessage(ValidationError, "session time"):
            publish_bracket(self.staff, event.id, preview.fingerprint, random_seed=7)
        self.assertFalse(Bracket.objects.filter(event=event).exists())
        self.assertEqual(self.client.get(reverse("playoff-bracket", args=[event.id])).status_code, 404)

    def test_pending_score_advances_only_after_confirmed(self):
        event, _, _ = self.fixed_event(count=4)
        event.score_entry_mode = Event.ScoreEntryMode.VERIFIED
        event.save(update_fields=["score_entry_mode"])
        bracket = self.publish(event)
        one, two = list(published_matches(event))
        users = []
        for side in (1, 2):
            user = User.objects.create_user(f"bracket-side-{side}@example.invalid")
            EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
            player = one.participants.filter(side__number=side).first().player
            player.linked_user = user
            player.save(update_fields=["linked_user"])
            users.append(user)
        self.score(event, two.fixture_id)
        with patch("results.services.timezone.now", return_value=one.starts_at):
            pending = submit_score(users[0], event.id, one.fixture_id, None, [(11, 7)])
        final = bracket.nodes.get(round_number=2)
        self.assertFalse(published_matches(event).filter(fixture=final.fixture).exists())
        review_score(users[1], event.id, one.fixture_id, pending.latest_id, "confirm")
        self.assertTrue(published_matches(event).filter(fixture=final.fixture).exists())

    def test_ready_final_waits_for_space_without_rejecting_results(self):
        event, _, session = self.fixed_event(count=4, minutes=25)
        bracket = self.publish(event)
        for opener in list(published_matches(event)):
            self.assertIsNotNone(self.score(event, opener.fixture_id).official_id)
        last = bracket_rows(bracket)[-1]
        self.assertIsNone(last["match"])
        self.assertIsNotNone(last["left"].seed)
        self.assertIsNotNone(last["right"].seed)
        self.assertEqual(allocate_ready(self.staff, event.id), 1)

        slot = PlaySession.objects.create(
            event=event, starts_at=session.starts_at + timedelta(days=1),
            ends_at=session.starts_at + timedelta(days=1, hours=2),
        )
        slot.courts.add(self.court)
        self.assertEqual(allocate_ready(self.staff, event.id), 0)
        self.assertEqual(bracket_rows(bracket)[-1]["match"].session_id, slot.id)

    def test_staff_preview_publish_and_spectator_access(self):
        event, teams, _ = self.fixed_event(count=4)
        url = reverse("playoff-manage", args=[event.id])
        self.client.force_login(self.staff)
        data = {f"team_{team.id}": number for number, team in enumerate(teams, start=1)}
        response = self.client.post(url, {**data, "action": "preview"})
        self.assertContains(response, "Seed preview")
        seal = response.context["preview"].fingerprint
        self.assertEqual(self.client.post(url, {**data, "action": "publish", "fingerprint": seal}).status_code, 302)
        public = self.client_class()
        bracket_url = reverse("playoff-bracket", args=[event.id])
        self.assertEqual(public.get(bracket_url).status_code, 404)
        _, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        public.post(reverse("event-access", args=[event.id, "spectator"]), {"code": code})
        page = public.get(bracket_url)
        self.assertContains(page, "playoff bracket")
        self.assertNotContains(page, "Schedule ready matches")


class PlayoffConcurrencyTests(PlayoffFixtures, TransactionTestCase):
    def test_concurrent_semifinal_results_create_one_final_match(self):
        event, _, _ = self.fixed_event(count=4)
        bracket = self.publish(event)
        opening = list(published_matches(event))
        gate = Barrier(2)

        def finish(match):
            try:
                gate.wait(timeout=10)
                return self.score(event, match.fixture_id).official_id
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(len(set(pool.map(finish, opening))), 2)
        final = bracket.nodes.get(round_number=2)
        self.assertEqual(published_matches(event).filter(fixture=final.fixture).count(), 1)
