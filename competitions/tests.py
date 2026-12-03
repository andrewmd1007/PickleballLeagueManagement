import base64
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Organization, StaffInvitation, User
from accounts.services import accept_staff_invitation, create_staff_invitation
from competitions.models import (
    AccessToken,
    ClaimInvitation,
    Division,
    Event,
    League,
    PairingMode,
    PlayerClaimRequest,
    Registration,
    SkillLevel,
    TeamInvitation,
    TeamMember,
)
from competitions.services import (
    accept_claim_invitation,
    accept_team_invitation,
    active_session_grant,
    allow_access_attempt,
    create_claim_invitation,
    create_event_from_template,
    create_event_template,
    create_team,
    issue_event_access_token,
    redeem_event_access,
    register_player,
    request_player_claim,
    resolve_player_claim,
    review_registration,
    revoke_event_access_token,
    transition_event,
)
from people.models import Player
from venues.models import PlaySession


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)
class CompetitionServiceTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Waco Test Center",
            slug="waco-test-center",
        )
        self.owner = self.create_user("owner@example.com", verified=False)
        self.admin = self.create_user("admin@example.com", verified=True)
        self.player_user = self.create_user("player@example.com", verified=True)
        self.second_player_user = self.create_user(
            "second-player@example.com", verified=True
        )
        self.outsider = self.create_user("outsider@example.com", verified=True)
        self.owner_membership = Membership.objects.create(
            organization=self.organization,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        self.admin_membership = Membership.objects.create(
            organization=self.organization,
            user=self.admin,
            role=Membership.Role.ADMIN,
        )

    def create_user(self, email, verified):
        user = User.objects.create_user(
            email,
        )
        if verified:
            EmailAddress.objects.create(
                user=user,
                email=email,
                primary=True,
                verified=True,
            )
        return user

    def create_event(self, **overrides):
        values = {
            "organization": self.organization,
            "name": "Tuesday Doubles",
            "skill_level": SkillLevel.INTERMEDIATE,
            "division": Division.MENS,
            "pairing_mode": PairingMode.FIXED_DOUBLES,
            "status": Event.Status.REGISTRATION_OPEN,
            "registration_mode": Event.RegistrationMode.SELF_SERVICE,
            "created_by": self.owner,
        }
        values.update(overrides)
        return Event.objects.create(**values)

    def create_player(self, display_name, linked_user=None):
        return Player.objects.create(
            organization=self.organization,
            linked_user=linked_user,
            display_name=display_name,
            contact_email=f"{display_name.replace(' ', '.').lower()}@private.example",
        )

    def test_league_edits_and_archive_are_scoped_and_preserve_event_history(self):
        league = League.objects.create(
            organization=self.organization,
            name="Winter League",
            skill_level=SkillLevel.INTERMEDIATE,
            created_by=self.owner,
        )
        url = reverse("league-edit", args=[self.organization.id, league.id])
        event = self.create_event(league=league)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(url, {"action": "archive"}).status_code, 404)
        self.client.force_login(self.admin)
        response = self.client.post(url, {"name": "Winter Doubles", "start_date": "2027-01-10"})
        self.assertEqual(response.status_code, 302)
        league.refresh_from_db()
        self.assertEqual(league.name, "Winter Doubles")
        self.client.post(url, {"action": "archive"})
        league.refresh_from_db()
        self.assertEqual(league.status, League.Status.DRAFT)
        event.status = Event.Status.CANCELLED
        event.save(update_fields=["status"])
        self.client.post(url, {"action": "archive"})
        league.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(league.status, League.Status.ARCHIVED)
        self.assertEqual(event.league_id, league.id)

    def test_event_draft_step_persists_details_before_rules_are_edited(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("event-create", args=[self.organization.id]),
            {
                "name": "Saturday Scramble",
                "skill_level": SkillLevel.BEGINNER,
                "division": Division.SCRAMBLE,
                "pairing_mode": PairingMode.TEAM_SCRAMBLE,
            },
        )
        event = Event.objects.get(organization=self.organization, name="Saturday Scramble")
        self.assertRedirects(
            response,
            reverse("event-manage", args=[event.id]) + "#event-settings-heading",
        )
        self.assertEqual(event.status, Event.Status.DRAFT)
        self.assertEqual(event.target_score, 11)
        self.assertEqual(event.pairing_mode, PairingMode.TEAM_SCRAMBLE)

    def test_registration_enforces_capacity_duplicate_and_waitlist(self):
        event = self.create_event(max_players=4, waitlist_enabled=True)
        users = [
            self.player_user,
            self.second_player_user,
            self.create_user("capacity-third@example.com", verified=True),
            self.create_user("capacity-fourth@example.com", verified=True),
            self.create_user("capacity-fifth@example.com", verified=True),
        ]
        registrations = []
        for index, user in enumerate(users):
            player = self.create_player(f"Player {index}", user)
            registrations.append(register_player(event.id, player.id, user))

        self.assertEqual(registrations[0].status, Registration.Status.CONFIRMED)
        self.assertEqual(registrations[3].status, Registration.Status.CONFIRMED)
        waitlisted = registrations[4]
        self.assertEqual(waitlisted.status, Registration.Status.WAITLISTED)
        with self.assertRaisesMessage(ValidationError, "already has a registration"):
            register_player(event.id, registrations[0].player_id, users[0])

    def test_pending_registration_can_be_confirmed_at_reserved_capacity(self):
        event = self.create_event(
            max_players=4,
            registration_mode=Event.RegistrationMode.APPROVAL,
        )
        registrations = []
        for index in range(4):
            user = self.create_user(
                f"approval-{index}@example.com",
                verified=True,
            )
            player = self.create_player(f"Approval Player {index}", user)
            registrations.append(register_player(event.id, player.id, user))

        confirmed = review_registration(
            self.owner_membership.id,
            registrations[0].id,
            Registration.Status.CONFIRMED,
        )

        self.assertEqual(confirmed.status, Registration.Status.CONFIRMED)

    def test_registration_rejects_full_event_when_waitlist_is_disabled(self):
        event = self.create_event(max_players=4, waitlist_enabled=False)
        users = [
            self.player_user,
            self.second_player_user,
            self.create_user("full-third@example.com", verified=True),
            self.create_user("full-fourth@example.com", verified=True),
            self.create_user("full-fifth@example.com", verified=True),
        ]
        players = [
            self.create_player(f"Full Player {index}", user)
            for index, user in enumerate(users)
        ]
        for user, player in zip(users[:4], players[:4]):
            register_player(event.id, player.id, user)

        with self.assertRaisesMessage(ValidationError, "registration capacity"):
            register_player(event.id, players[4].id, users[4])

    def test_self_registration_requires_a_verified_email(self):
        event = self.create_event()
        player = self.create_player("Unverified Player", self.owner)

        with self.assertRaisesMessage(ValidationError, "Verify your email"):
            register_player(event.id, player.id, self.owner)

    def test_event_lifecycle_rejects_future_competition_states(self):
        event = self.create_event(status=Event.Status.DRAFT)

        opened = transition_event(
            event.id,
            self.owner_membership.id,
            Event.Status.REGISTRATION_OPEN,
        )
        self.assertEqual(opened.status, Event.Status.REGISTRATION_OPEN)
        with self.assertRaisesMessage(ValidationError, "Cannot move an event"):
            transition_event(event.id, self.owner_membership.id, Event.Status.SCHEDULED)
        closed = transition_event(
            event.id,
            self.owner_membership.id,
            Event.Status.REGISTRATION_CLOSED,
        )
        archived = transition_event(
            event.id,
            self.owner_membership.id,
            Event.Status.ARCHIVED,
        )
        self.assertEqual(closed.status, Event.Status.REGISTRATION_CLOSED)
        self.assertEqual(archived.status, Event.Status.ARCHIVED)

    def test_team_creation_requires_two_confirmed_players_and_prevents_reuse(self):
        event = self.create_event()
        players = [
            self.create_player("Player One"),
            self.create_player("Player Two"),
            self.create_player("Player Three"),
        ]
        for player in players:
            register_player(
                event.id,
                player.id,
                self.owner,
                admin_membership_id=self.owner_membership.id,
            )

        team = create_team(
            self.owner_membership.id,
            event.id,
            [players[0].id, players[1].id],
            "First Pair",
        )

        self.assertEqual(team.members.count(), 2)
        with self.assertRaisesMessage(ValidationError, "only one team"):
            create_team(
                self.owner_membership.id,
                event.id,
                [players[0].id, players[2].id],
            )
        self.assertEqual(TeamMember.objects.filter(event=event).count(), 2)

    def test_claim_request_is_roster_scoped_single_pending_and_approval_links_profile(self):
        event = self.create_event()
        roster_player = self.create_player("Offline Roster Player")
        non_roster_player = self.create_player("Not On This Event")
        register_player(
            event.id,
            roster_player.id,
            self.owner,
            admin_membership_id=self.owner_membership.id,
        )

        claim = request_player_claim(
            event.id,
            roster_player.id,
            self.player_user,
        )
        with self.assertRaisesMessage(ValidationError, "already pending"):
            request_player_claim(event.id, roster_player.id, self.outsider)
        with self.assertRaisesMessage(ValidationError, "not on the event roster"):
            request_player_claim(event.id, non_roster_player.id, self.outsider)

        resolved = resolve_player_claim(
            self.owner_membership.id,
            claim.id,
            approve=True,
        )

        roster_player.refresh_from_db()
        self.assertEqual(resolved.status, PlayerClaimRequest.Status.APPROVED)
        self.assertEqual(roster_player.linked_user, self.player_user)

    def test_claim_invitation_is_email_scoped_and_single_use(self):
        roster_player = self.create_player("Invitee Roster Player")
        invitation, raw_token = create_claim_invitation(
            self.owner_membership.id,
            roster_player.id,
            email=self.player_user.email,
        )

        self.assertNotEqual(invitation.token_hash, raw_token)
        with self.assertRaisesMessage(ValidationError, "email address"):
            accept_claim_invitation(invitation.id, raw_token, self.outsider)

        claimed_player = accept_claim_invitation(
            invitation.id,
            raw_token,
            self.player_user,
        )

        invitation.refresh_from_db()
        self.assertEqual(claimed_player.linked_user, self.player_user)
        self.assertEqual(invitation.status, ClaimInvitation.Status.ACCEPTED)
        with self.assertRaisesMessage(ValidationError, "no longer active"):
            accept_claim_invitation(invitation.id, raw_token, self.player_user)

    def test_partner_invitation_requires_matching_verified_email(self):
        event = self.create_event()
        player = self.create_player("Inviter", self.player_user)
        register_player(event.id, player.id, self.player_user)
        invitation, raw_token = self.invite_partner(event)

        with self.assertRaisesMessage(ValidationError, "email address"):
            accept_team_invitation(invitation.id, raw_token, self.outsider)

        team = accept_team_invitation(
            invitation.id,
            raw_token,
            self.second_player_user,
        )

        self.assertEqual(team.members.count(), 2)
        self.assertEqual(
            Registration.objects.filter(
                event=event,
                player__linked_user=self.second_player_user,
                status=Registration.Status.CONFIRMED,
            ).count(),
            1,
        )

    def test_expired_partner_invitation_can_be_resent_for_the_same_open_team(self):
        event = self.create_event()
        player = self.create_player("Inviter", self.player_user)
        register_player(event.id, player.id, self.player_user)
        first_invitation, _ = self.invite_partner(event)
        first_team_id = first_invitation.team_id
        first_invitation.expires_at = timezone.now() - timedelta(minutes=1)
        first_invitation.save(update_fields=["expires_at"])

        replacement, _ = self.invite_partner(event)

        first_invitation.refresh_from_db()
        self.assertEqual(first_invitation.status, TeamInvitation.Status.REVOKED)
        self.assertEqual(replacement.team_id, first_team_id)
        self.assertEqual(event.teams.count(), 1)

    def invite_partner(self, event):
        from competitions.services import invite_partner

        return invite_partner(event.id, self.player_user, self.second_player_user.email)

    def test_staff_invitation_is_owner_only_hashed_and_single_use(self):
        invitation, raw_token = create_staff_invitation(
            self.owner_membership.id,
            self.outsider.email,
        )
        self.assertNotEqual(invitation.token_hash, raw_token)

        with self.assertRaisesMessage(ValidationError, "Only an active organization owner"):
            create_staff_invitation(self.admin_membership.id, "new-admin@example.com")

        membership = accept_staff_invitation(
            invitation.id,
            raw_token,
            self.outsider,
        )
        self.assertEqual(membership.role, Membership.Role.ADMIN)
        self.assertEqual(
            StaffInvitation.objects.get(pk=invitation.pk).status,
            StaffInvitation.Status.ACCEPTED,
        )
        with self.assertRaisesMessage(ValidationError, "no longer active"):
            accept_staff_invitation(invitation.id, raw_token, self.outsider)

    def test_expired_staff_invitation_does_not_block_a_replacement(self):
        expired, _ = create_staff_invitation(
            self.owner_membership.id,
            "replacement@example.com",
        )
        expired.expires_at = timezone.now() - timedelta(minutes=1)
        expired.save(update_fields=["expires_at"])

        replacement, _ = create_staff_invitation(
            self.owner_membership.id,
            "replacement@example.com",
        )

        expired.refresh_from_db()
        self.assertEqual(expired.status, StaffInvitation.Status.REVOKED)
        self.assertEqual(replacement.status, StaffInvitation.Status.PENDING)

    def test_access_tokens_are_purpose_scoped_rotatable_and_revocable(self):
        event = self.create_event()
        player_token, player_code = issue_event_access_token(
            event.id,
            self.owner_membership.id,
            AccessToken.Purpose.PLAYER,
        )
        spectator_token, spectator_code = issue_event_access_token(
            event.id,
            self.owner_membership.id,
            AccessToken.Purpose.SPECTATOR,
        )

        self.assertNotEqual(player_code, spectator_code)
        self.assertNotEqual(player_token.token_hash, player_code)
        self.assertEqual(
            redeem_event_access(event.id, AccessToken.Purpose.PLAYER, player_code),
            player_token,
        )
        with self.assertRaisesMessage(ValidationError, "invalid or has been revoked"):
            redeem_event_access(
                event.id,
                AccessToken.Purpose.SPECTATOR,
                player_code,
            )
        self.assertEqual(
            active_session_grant(
                {
                    "event_access": {
                        str(event.id): {
                            AccessToken.Purpose.PLAYER: str(player_token.id),
                        }
                    }
                },
                event.id,
                AccessToken.Purpose.PLAYER,
            ),
            player_token,
        )

        replacement, _ = issue_event_access_token(
            event.id,
            self.owner_membership.id,
            AccessToken.Purpose.PLAYER,
        )
        self.assertIsNone(
            active_session_grant(
                {
                    "event_access": {
                        str(event.id): {
                            AccessToken.Purpose.PLAYER: str(player_token.id),
                        }
                    }
                },
                event.id,
                AccessToken.Purpose.PLAYER,
            )
        )
        revoke_event_access_token(
            event.id,
            self.owner_membership.id,
            replacement.id,
        )
        self.assertFalse(
            AccessToken.objects.get(pk=replacement.pk).is_active
        )
        self.assertTrue(spectator_token.is_active)
        audit_entries = event.audit_entries.filter(entity_id=str(replacement.id))
        self.assertCountEqual(
            audit_entries.values_list("action", "actor_id"),
            [
                ("event_access.issued", self.owner_membership.user_id),
                ("event_access.revoked", self.owner_membership.user_id),
            ],
        )
        for entry in audit_entries:
            self.assertEqual(entry.organization_id, event.organization_id)
            self.assertEqual(entry.details, {"purpose": AccessToken.Purpose.PLAYER})

    def test_spectator_access_is_read_only_and_excludes_private_player_data(self):
        event = self.create_event()
        player = self.create_player("Private Contact Player")
        player.contact_email = "private-contact@example.test"
        player.save(update_fields=["contact_email"])
        register_player(
            event.id,
            player.id,
            self.owner,
            admin_membership_id=self.owner_membership.id,
        )
        token, code = issue_event_access_token(
            event.id,
            self.owner_membership.id,
            AccessToken.Purpose.SPECTATOR,
        )
        self.client.force_login(self.owner)
        session = self.client.session
        session["event_access"] = {
            str(event.id): {AccessToken.Purpose.SPECTATOR: str(token.id)}
        }
        session.save()
        self.client.cookies["sessionid"] = session.session_key

        response = self.client.get(
            reverse("spectator-event", kwargs={"event_id": event.id})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, event.name)
        self.assertNotContains(response, "private-contact@example.test")
        self.assertEqual(
            self.client.post(
                reverse("spectator-event", kwargs={"event_id": event.id})
            ).status_code,
            405,
        )
        revoke_event_access_token(event.id, self.owner_membership.id, token.id)
        revoked_response = self.client.get(
            reverse("spectator-event", kwargs={"event_id": event.id})
        )
        self.assertRedirects(
            revoked_response,
            reverse(
                "event-access",
                kwargs={
                    "event_id": event.id,
                    "purpose": AccessToken.Purpose.SPECTATOR,
                },
            ),
            fetch_redirect_response=False,
        )
        self.assertNotIn(code, revoked_response.content.decode())

    def test_enrolled_player_keeps_access_after_player_code_revocation(self):
        event = self.create_event()
        player = self.create_player("Enrolled Player", self.player_user)
        register_player(event.id, player.id, self.player_user)
        token, _ = issue_event_access_token(
            event.id,
            self.owner_membership.id,
            AccessToken.Purpose.PLAYER,
        )
        self.client.force_login(self.player_user)
        session = self.client.session
        session["event_access"] = {
            str(event.id): {AccessToken.Purpose.PLAYER: str(token.id)}
        }
        session.save()
        self.client.cookies["sessionid"] = session.session_key
        revoke_event_access_token(event.id, self.owner_membership.id, token.id)

        response = self.client.get(
            reverse("player-join", kwargs={"event_id": event.id})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your registration")
        self.assertContains(response, "Confirmed")

    def test_public_manual_code_lookup_grants_only_its_encoded_purpose(self):
        event = self.create_event()
        token, code = issue_event_access_token(
            event.id,
            self.owner_membership.id,
            AccessToken.Purpose.PLAYER,
        )

        response = self.client.post(
            reverse("access-code-lookup"),
            {"code": code.lower()},
        )

        self.assertEqual(
            response.url,
            reverse("player-join", kwargs={"event_id": event.id}),
        )
        self.assertEqual(
            self.client.session["event_access"][str(event.id)][
                AccessToken.Purpose.PLAYER
            ],
            str(token.id),
        )
        self.assertNotIn(code, response.url)
        self.client.force_login(self.player_user)
        join_response = self.client.get(response.url)
        self.assertEqual(join_response.status_code, 200)
        self.assertContains(join_response, "Your account is linked")

    def test_claim_invitation_page_retains_fragment_token_for_authenticated_submission(self):
        player = self.create_player("Invitee Roster Player")
        invitation, _ = create_claim_invitation(
            self.owner_membership.id,
            player.id,
            email=self.player_user.email,
        )

        response = self.client.get(
            reverse(
                "claim-invitation-accept",
                kwargs={"invitation_id": invitation.id},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-fragment-token-form="{invitation.id}"')
        self.assertContains(response, "data-fragment-token-input")

    def test_event_card_displays_first_upcoming_non_cancelled_session(self):
        event = self.create_event()
        now = timezone.now()
        for days, cancelled in [(-1, False), (1, True), (3, False), (2, False)]:
            start = now + timedelta(days=days)
            PlaySession.objects.create(
                event=event,
                starts_at=start,
                ends_at=start + timedelta(hours=1),
                cancelled=cancelled,
            )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("league-list", args=[self.organization.id]))

        self.assertEqual(response.context["events"].get(pk=event.pk).next_session, now + timedelta(days=2))
        self.assertContains(response, "Next session")
        self.assertContains(response, "Manage event")

    def test_staff_pages_are_organization_scoped_and_phase_two_templates_render(self):
        event = self.create_event()
        self.client.force_login(self.owner)
        paths = [
            reverse("league-list", kwargs={"organization_id": self.organization.id}),
            reverse("league-create", kwargs={"organization_id": self.organization.id}),
            reverse("event-create", kwargs={"organization_id": self.organization.id}),
            reverse("event-manage", kwargs={"event_id": event.id}),
            reverse(
                "event-access",
                kwargs={
                    "event_id": event.id,
                    "purpose": AccessToken.Purpose.PLAYER,
                },
            ),
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

        other_organization = Organization.objects.create(
            name="Other Center",
            slug="other-center",
        )
        other_event = self.create_event(
            organization=other_organization,
            name="Private Other Event",
        )
        response = self.client.get(
            reverse("event-manage", kwargs={"event_id": other_event.id})
        )
        self.assertEqual(response.status_code, 404)

    def test_revoked_staff_membership_loses_event_management_access(self):
        event = self.create_event()
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("event-manage", kwargs={"event_id": event.id})
        )
        self.assertEqual(response.status_code, 200)

        self.admin_membership.status = Membership.Status.REVOKED
        self.admin_membership.revoked_at = timezone.now()
        self.admin_membership.save(update_fields=["status", "revoked_at"])
        response = self.client.get(
            reverse("event-manage", kwargs={"event_id": event.id})
        )
        self.assertEqual(response.status_code, 404)

    def test_qr_issue_returns_svg_with_secret_only_in_url_fragment(self):
        event = self.create_event()
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse(
                "event-access-issue",
                kwargs={
                    "event_id": event.id,
                    "purpose": AccessToken.Purpose.PLAYER,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        code = response.context["code"]
        self.assertTrue(response.context["qr_url"].endswith(f"#{code}"))
        svg = base64.b64decode(response.context["qr_data"])
        self.assertIn(b"<svg", svg)
        self.assertContains(response, 'download="player-access-qr.svg"')
        self.assertNotIn(code.encode(), svg)

    def test_access_code_attempts_are_rate_limited(self):
        self.assertTrue(allow_access_attempt("203.0.113.7", limit=2))
        self.assertTrue(allow_access_attempt("203.0.113.7", limit=2))
        self.assertFalse(allow_access_attempt("203.0.113.7", limit=2))

    def test_template_snapshot_creates_new_draft_and_rejects_invalid_settings(self):
        event = self.create_event()
        template = create_event_template(
            self.owner_membership.id,
            event.id,
            "Tuesday Defaults",
        )
        new_event = create_event_from_template(
            self.owner_membership.id,
            template.id,
            "Next Tuesday",
        )

        self.assertEqual(new_event.status, Event.Status.DRAFT)
        self.assertEqual(new_event.target_score, event.target_score)
        self.assertNotEqual(new_event.id, event.id)
        template.settings = {"name": "unexpected"}
        template.save(update_fields=["settings"])
        with self.assertRaisesMessage(ValidationError, "settings are invalid"):
            create_event_from_template(
                self.owner_membership.id,
                template.id,
                "Invalid copy",
            )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_player_signup_and_password_login_do_not_send_email(self):
        email = "new-player@example.com"
        password = "Synthetic-Player-Password-42"
        signup_url = reverse("account_signup")
        login_url = reverse("account_login")

        self.assertContains(self.client.get(signup_url), 'name="password1"')
        response = self.client.post(signup_url, {
            "email": email,
            "password1": password,
            "password2": password,
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email=email)
        self.assertTrue(user.check_password(password))
        self.assertFalse(EmailAddress.objects.get(user=user).verified)
        self.assertEqual(mail.outbox, [])

        self.client.logout()
        self.assertContains(self.client.get(login_url), 'type="password"')
        response = self.client.post(login_url, {"login": email, "password": "Wrong password"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        response = self.client.post(login_url, {"login": email, "password": password})
        self.assertRedirects(response, reverse("player-home"))
        self.assertEqual(self.client.session["_auth_user_id"], str(user.id))
        self.assertEqual(mail.outbox, [])
