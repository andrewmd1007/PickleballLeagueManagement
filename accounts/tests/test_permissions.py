from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import Membership, Organization, User
from accounts.services import revoke_membership


class MembershipPermissionTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Test Facility",
            slug="test-facility",
        )
        self.owner = User.objects.create_user(
            "owner@example.com", password="Strong-test-password-2026"
        )
        self.admin = User.objects.create_user(
            "admin@example.com", password="Strong-test-password-2026"
        )
        self.other_user = User.objects.create_user(
            "other@example.com", password="Strong-test-password-2026"
        )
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
        self.other_organization = Organization.objects.create(
            name="Other Facility",
            slug="other-facility",
        )
        Membership.objects.create(
            organization=self.other_organization,
            user=self.other_user,
            role=Membership.Role.OWNER,
        )

    def test_staff_workspace_is_login_protected(self):
        response = self.client.get("/staff/")

        self.assertRedirects(
            response,
            "/accounts/login/?next=/staff/",
            fetch_redirect_response=False,
        )

    def test_active_admin_sees_only_their_organization(self):
        self.client.force_login(self.admin)

        response = self.client.get("/staff/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.organization.name)
        self.assertNotContains(response, self.other_organization.name)
        self.assertEqual(len(response.context["organizations"]), 1)

    def test_user_cannot_open_another_organization_dashboard(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            f"/staff/organizations/{self.other_organization.id}/"
        )

        self.assertEqual(response.status_code, 404)

    def test_staff_flag_alone_does_not_grant_global_admin_access(self):
        self.admin.is_staff = True
        self.admin.save(update_fields=["is_staff"])
        self.client.force_login(self.admin)

        response = self.client.get("/admin/")

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith("/admin/login/"))

    def test_owner_cannot_bypass_membership_service_through_django_admin(self):
        self.owner.is_staff = True
        self.owner.is_superuser = True
        self.owner.save(update_fields=["is_staff", "is_superuser"])
        self.client.force_login(self.owner)

        add_response = self.client.get("/admin/accounts/membership/add/")
        change_response = self.client.get(
            f"/admin/accounts/membership/{self.owner_membership.id}/change/"
        )
        post_response = self.client.post(
            f"/admin/accounts/membership/{self.owner_membership.id}/change/",
            {
                "organization": str(self.organization.id),
                "user": str(self.owner.id),
                "role": Membership.Role.ADMIN,
                "status": Membership.Status.REVOKED,
            },
        )

        self.assertEqual(add_response.status_code, 403)
        self.assertEqual(change_response.status_code, 200)
        self.assertNotContains(change_response, 'name="role"')
        self.assertNotContains(change_response, 'name="status"')
        self.assertEqual(post_response.status_code, 403)
        self.owner_membership.refresh_from_db()
        self.assertEqual(self.owner_membership.status, Membership.Status.ACTIVE)

    def test_revoked_membership_loses_dashboard_access(self):
        self.admin_membership.status = Membership.Status.REVOKED
        from django.utils import timezone

        self.admin_membership.revoked_at = timezone.now()
        self.admin_membership.save(update_fields=["status", "revoked_at"])
        self.client.force_login(self.admin)

        response = self.client.get("/staff/")

        self.assertEqual(response.status_code, 404)

    def test_final_active_owner_cannot_be_revoked(self):
        with self.assertRaisesMessage(
            ValidationError, "The final active owner cannot be revoked."
        ):
            revoke_membership(self.owner_membership.id)

        self.owner_membership.refresh_from_db()
        self.assertEqual(self.owner_membership.status, Membership.Status.ACTIVE)

    def test_owner_can_be_revoked_when_another_owner_remains(self):
        second_owner = User.objects.create_user(
            "second-owner@example.com", password="Strong-test-password-2026"
        )
        Membership.objects.create(
            organization=self.organization,
            user=second_owner,
            role=Membership.Role.OWNER,
        )

        revoked = revoke_membership(self.owner_membership.id)

        self.assertEqual(revoked.status, Membership.Status.REVOKED)
        self.assertIsNotNone(revoked.revoked_at)

    def test_login_email_is_case_insensitive(self):
        logged_in = self.client.login(
            email="OWNER@example.com",
            password="Strong-test-password-2026",
        )

        self.assertTrue(logged_in)
