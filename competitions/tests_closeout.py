from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from accounts.models import Membership, User
from competitions.models import AccessToken, CompetitionFormat, Event
from competitions.services import issue_event_access_token, transition_event
from results.services import submit_score
from scheduling.services import generate_preview, publish_schedule
from scheduling.tests import ScheduleFixtures


class CloseoutTests(ScheduleFixtures, TestCase):
    def published_event(self, format=CompetitionFormat.ROUND_ROBIN):
        event, _, _ = self.make_event("Closeout")
        event.competition_format = format
        event.save(update_fields=["competition_format"])
        version = generate_preview(self.staff, event.id, 1, 1)
        publish_schedule(self.staff, event.id, version.id)
        return event, version.matches.get().fixture_id

    def test_complete_reopen_and_archive_preserve_results(self):
        event, fixture_id = self.published_event()
        with self.assertRaisesMessage(ValidationError, "official outcome"):
            transition_event(event.id, self.membership.id, Event.Status.COMPLETED)
        result = submit_score(self.staff, event.id, fixture_id, None, [(11, 7)])
        _, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        spectator = self.client_class()
        code_url = reverse("event-access", args=[event.id, "spectator"])
        spectator.post(code_url, {"code": code})

        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("event-manage", args=[event.id])), "Complete event")
        self.client.post(reverse("event-transition", args=[event.id, "completed"]))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.COMPLETED)
        score_url = reverse("score-match", args=[event.id, fixture_id])
        self.assertContains(self.client.get(score_url), "Confirmed")
        self.assertNotContains(self.client.get(score_url), "Confirm result")
        self.assertEqual(self.client.post(score_url, {"action": "submit"}).status_code, 404)
        with self.assertRaisesMessage(ValidationError, "reason"):
            transition_event(event.id, self.membership.id, Event.Status.SCHEDULED)
        transition_event(event.id, self.membership.id, Event.Status.SCHEDULED, "Review score sheet")
        self.assertTrue(event.audit_entries.filter(details__reason="Review score sheet").exists())
        transition_event(event.id, self.membership.id, Event.Status.COMPLETED)

        admin = User.objects.create_user("another-admin@example.invalid")
        membership = Membership.objects.create(organization=self.org, user=admin, role=Membership.Role.ADMIN)
        with self.assertRaisesMessage(ValidationError, "owner"):
            transition_event(event.id, membership.id, Event.Status.ARCHIVED)
        transition_event(event.id, self.membership.id, Event.Status.ARCHIVED)
        result.refresh_from_db()
        self.assertIsNotNone(result.official_id)
        self.assertContains(self.client.get(reverse("league-list", args=[self.org.id])), "Archived events")
        self.assertContains(spectator.get(reverse("spectator-event", args=[event.id])), "Game 1")
        self.assertEqual(spectator.get(reverse("event-standings", args=[event.id])).status_code, 200)

    def test_hybrid_requires_published_playoffs_even_with_official_pool_results(self):
        event, fixture_id = self.published_event(CompetitionFormat.HYBRID)
        submit_score(self.staff, event.id, fixture_id, None, [(11, 7)])
        with self.assertRaisesMessage(ValidationError, "finish the playoff bracket"):
            transition_event(event.id, self.membership.id, Event.Status.COMPLETED)
