from django.db import IntegrityError, transaction
from django.test import TestCase

from accounts.models import Organization
from venues.models import Court


class CourtDirectoryTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Court Test Facility",
            slug="court-test-facility",
        )

    def test_court_labels_are_unique_within_organization(self):
        Court.objects.create(organization=self.organization, label="Court 2")

        with self.assertRaises(IntegrityError), transaction.atomic():
            Court.objects.create(organization=self.organization, label="Court 2")

    def test_same_court_label_can_be_used_by_another_organization(self):
        other_organization = Organization.objects.create(
            name="Other Court Facility",
            slug="other-court-facility",
        )
        Court.objects.create(organization=self.organization, label="Court 2")
        other_court = Court.objects.create(
            organization=other_organization,
            label="Court 2",
        )

        self.assertEqual(other_court.label, "Court 2")
