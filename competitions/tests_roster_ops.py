from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.test import TestCase
from django.urls import reverse

from accounts.models import Organization, User
from competitions.models import AccessToken, Event
from competitions.services import issue_event_access_token, transition_event
from people.models import Player
from results.services import submit_score
from scheduling.services import generate_preview, publish_schedule
from scheduling.tests import ScheduleFixtures


class RosterOperationsTests(ScheduleFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)

    def upload(self, event, raw, **mapping):
        return self.client.post(reverse("roster-import", args=[event.id]), {
            "action": "preview",
            "file": SimpleUploadedFile("synthetic.csv", raw, content_type="text/csv"),
            "name_column": "name",
            **mapping,
        })

    def confirm(self, event, token, follow=False):
        return self.client.post(
            reverse("roster-import", args=[event.id]),
            {"action": "confirm", "token": token}, follow=follow,
        )

    def test_csv_maps_headings_and_previews_before_writing(self):
        event, _, _ = self.make_event("Import")
        existing = Player.objects.create(
            organization=self.org, display_name="Synthetic Existing",
            contact_email="existing@example.invalid", contact_phone="555-0100",
        )
        preview = self.upload(
            event,
            b"Player,Mail,Telephone\nSynthetic Existing,existing@example.invalid,555-0199\nSynthetic New,new@example.invalid,555-0101\n",
            name_column="Player", email_column="Mail", phone_column="Telephone",
        )
        self.assertContains(preview, "Reuse existing directory profile")
        self.assertContains(preview, "Create directory profile")
        self.assertEqual(event.registrations.count(), 4)
        self.assertFalse(self.org.players.filter(display_name="Synthetic New").exists())
        token = preview.context["token"]
        self.assertContains(self.confirm(event, token, follow=True), "Imported 2 roster rows.")
        self.assertEqual(event.registrations.count(), 6)
        existing.refresh_from_db()
        self.assertEqual(existing.contact_phone, "555-0100")
        self.assertContains(self.confirm(event, token), "expired or belongs")
        self.assertEqual(event.audit_entries.filter(action="roster.csv_imported").count(), 1)

    def test_invalid_rows_and_ambiguous_names_block_entire_import(self):
        event, roster, _ = self.make_event("Invalid")
        original = event.registrations.count()
        invalid = self.upload(event, b"name,email\nSynthetic New,new@example.invalid\nBad Email,incomplete\n")
        self.assertContains(invalid, "Line 3")
        self.assertContains(invalid, "valid email")
        self.assertIsNone(invalid.context["token"])
        self.assertEqual(event.registrations.count(), original)
        self.assertFalse(self.org.players.filter(display_name="Synthetic New").exists())
        ambiguous = self.upload(event, f"name\n{roster[0].display_name}\n".encode())
        self.assertContains(ambiguous, "identity is ambiguous")
        duplicate = self.upload(event, b"name,email\nDuplicate,one@example.invalid\nDuplicate,one@example.invalid\n")
        self.assertContains(duplicate, "duplicate roster row")
        malformed = self.upload(event, b'name,email\n"unfinished,one@example.invalid\n')
        self.assertContains(malformed, "Malformed CSV")

    def test_confirmation_rechecks_capacity_and_event_scope(self):
        event, _, _ = self.make_event("Capacity")
        other, _, _ = self.make_event("Wrong event")
        preview = self.upload(event, b"name\nReady Player\n")
        token = preview.context["token"]
        self.assertContains(self.confirm(other, token), "expired or belongs")
        event.max_players = 4
        event.save(update_fields=["max_players"])
        self.assertContains(self.confirm(event, token), "capacity changed")
        self.assertFalse(self.org.players.filter(display_name="Ready Player").exists())

    def test_duplicate_keeps_selected_roster_and_shifted_sessions_without_results_or_codes(self):
        event, players, session = self.make_event("Source")
        preview = generate_preview(self.staff, event.id, 1, 1)
        publish_schedule(self.staff, event.id, preview.id)
        fixture = preview.matches.get().fixture_id
        submit_score(self.staff, event.id, fixture, None, [(11, 7)])
        _, source_code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)

        copied = self.client.post(reverse("event-duplicate", args=[event.id]), {
            "name": "Copy of synthetic event", "skill_level": event.skill_level,
            "division": event.division, "pairing_mode": event.pairing_mode,
            "competition_format": event.competition_format, "registration_mode": event.registration_mode,
            "waitlist_enabled": "on", "target_score": 15, "win_by": 2, "games_per_match": 1,
            "score_entry_mode": Event.ScoreEntryMode.STAFF, "players": [players[0].id, players[2].id],
            "shift_days": 7,
        })
        self.assertEqual(copied.status_code, 302)
        draft = Event.objects.get(name="Copy of synthetic event")
        self.assertNotEqual(draft.id, event.id)
        self.assertEqual(draft.status, Event.Status.DRAFT)
        self.assertEqual(draft.target_score, 15)
        self.assertEqual(set(draft.registrations.values_list("player_id", flat=True)), {players[0].id, players[2].id})
        self.assertEqual(draft.play_sessions.get().starts_at - session.starts_at, timedelta(days=7))
        self.assertFalse(draft.schedules.exists())
        self.assertFalse(draft.access_tokens.exists())
        self.assertEqual(draft.audit_entries.get().action, "event.duplicated")
        transition_event(draft.id, self.membership.id, Event.Status.REGISTRATION_OPEN)
        _, copied_code = issue_event_access_token(draft.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        self.assertNotEqual(source_code, copied_code)

    def test_staff_roster_export_and_duplicate_are_organization_scoped(self):
        event, players, _ = self.make_event("Exports")
        players[0].display_name = "=synthetic-formula"
        players[0].save(update_fields=["display_name"])
        export = reverse("roster-csv", args=[event.id])
        self.assertContains(self.client.get(export), "'=synthetic-formula")
        self.assertContains(self.client.get(export), players[0].contact_email)
        outsider = User.objects.create_user("other@example.invalid")
        foreign = Organization.objects.create(name="Other facility", slug="other")
        outsider.organization_memberships.create(organization=foreign, role="owner")
        self.client.force_login(outsider)
        for route in ("roster-csv", "roster-import", "event-duplicate"):
            self.assertEqual(self.client.get(reverse(route, args=[event.id])).status_code, 404)

    def test_public_schedule_export_omits_contacts_and_paginates_appointments(self):
        event, players, _ = self.make_event("Schedule CSV", duration=1000)
        preview = generate_preview(self.staff, event.id, 1, 25)
        publish_schedule(self.staff, event.id, preview.id)
        _, code = issue_event_access_token(event.id, self.membership.id, AccessToken.Purpose.SPECTATOR)
        spectator = self.client_class()
        export = reverse("published-schedule-csv", args=[event.id])
        self.assertEqual(spectator.get(export).status_code, 404)
        spectator.post(reverse("event-access", args=[event.id, "spectator"]), {"code": code})
        response = spectator.get(export)
        self.assertEqual(len(response.content.splitlines()), 26)
        self.assertNotContains(response, players[0].contact_email)
        page = spectator.get(reverse("spectator-event", args=[event.id]), {"page": 2})
        self.assertEqual(len(page.context["schedule_page"].object_list), 1)
        self.assertContains(page, "Page 2 of 2")
        self.assertEqual(spectator.get(reverse("roster-csv", args=[event.id])).status_code, 302)

    def test_directory_merge_transfers_missing_contact_and_protects_history(self):
        event, players, _ = self.make_event("History")
        keep = players[0]
        keep.contact_phone = ""
        keep.save(update_fields=["contact_phone"])
        retire = Player.objects.create(
            organization=self.org, display_name=keep.display_name,
            contact_email=keep.contact_email, contact_phone="555-0105",
        )
        url = reverse("directory-merge", args=[self.org.id])
        blocked = self.client.post(url, {"keep": retire.id, "retire": keep.id, "reason": "Duplicate review"})
        self.assertContains(blocked, "competition history")
        applied = self.client.post(url, {"keep": keep.id, "retire": retire.id, "reason": "Duplicate review"}, follow=True)
        self.assertContains(applied, "Duplicate retired.")
        keep.refresh_from_db()
        retire.refresh_from_db()
        self.assertEqual(keep.contact_phone, "555-0105")
        self.assertEqual(retire.status, Player.Status.INACTIVE)
        self.assertTrue(event.registrations.filter(player=keep).exists())
        self.assertEqual(retire.contact_email, "")

    def test_readiness_reports_database_failure_without_exposing_details(self):
        self.assertEqual(self.client.get(reverse("health")).json(), {"status": "ok"})
        with patch("core.views.connection.cursor", side_effect=OperationalError("sensitive database details")):
            response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
