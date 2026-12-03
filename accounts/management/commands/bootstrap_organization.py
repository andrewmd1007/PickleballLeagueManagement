from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from accounts.models import Membership, Organization, User


class Command(BaseCommand):
    help = "Create the facility organization and grant its first owner membership."

    def add_arguments(self, parser):
        parser.add_argument("--owner-email", required=True)
        parser.add_argument(
            "--name", default="Waco Regional Tennis and Fitness Center"
        )

    def handle(self, *args, **options):
        owner_email = options["owner_email"].strip().lower()
        try:
            owner = User.objects.get(email__iexact=owner_email)
        except User.DoesNotExist as exc:
            raise CommandError(
                f"No account exists for {owner_email}. Create the account first."
            ) from exc

        if not owner.is_superuser:
            raise CommandError(
                "The initial owner must be a superuser created through createsuperuser."
            )

        slug = slugify(options["name"])
        organization, created = Organization.objects.get_or_create(
            slug=slug,
            defaults={"name": options["name"], "timezone": "America/Chicago"},
        )
        if not created and organization.name != options["name"]:
            raise CommandError(
                f"Organization slug '{slug}' already belongs to '{organization.name}'."
            )

        membership, membership_created = Membership.objects.get_or_create(
            organization=organization,
            user=owner,
            defaults={
                "role": Membership.Role.OWNER,
                "status": Membership.Status.ACTIVE,
            },
        )
        if not membership_created and (
            membership.role != Membership.Role.OWNER
            or membership.status != Membership.Status.ACTIVE
        ):
            raise CommandError(
                "The account already has a non-owner or revoked membership. "
                "Resolve it explicitly before bootstrapping."
            )

        action = "Created" if created else "Using existing"
        self.stdout.write(
            self.style.SUCCESS(f"{action} organization '{organization.name}'.")
        )
        if membership_created:
            self.stdout.write(self.style.SUCCESS(f"Granted owner to {owner.email}."))
