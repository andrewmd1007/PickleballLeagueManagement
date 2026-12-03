from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import Membership, Organization
from competitions.models import Event, PairingMode, Registration, Team, TeamMember
from people.models import Player
from venues.models import Court, PlaySession


class Command(BaseCommand):
    help = "Load synthetic facility, court, and player data for local development."

    def add_arguments(self, parser):
        parser.add_argument("--competitions", action="store_true", help="Add three synthetic draft events.")

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo data can only be loaded when DJANGO_DEBUG=True.")

        organization, _ = Organization.objects.get_or_create(
            slug=slugify("Waco Regional Tennis and Fitness Center"),
            defaults={
                "name": "Waco Regional Tennis and Fitness Center",
                "timezone": "America/Chicago",
            },
        )

        for label in ("Court 1", "Court 2", "Court 7"):
            Court.objects.get_or_create(organization=organization, label=label)

        for number in range(1, 7):
            display_name = f"Demo Player {number:02d}"
            Player.objects.get_or_create(
                organization=organization,
                display_name=display_name,
                defaults={"status": Player.Status.ACTIVE},
            )

        if options["competitions"]:
            self._load_competitions(organization)

        self.stdout.write(
            self.style.SUCCESS(
                f"Loaded synthetic courts and players for {organization.name}."
            )
        )


    def _load_competitions(self, organization):
        Organization.objects.select_for_update().get(pk=organization.id)
        membership = organization.memberships.filter(
            role=Membership.Role.OWNER, status=Membership.Status.ACTIVE,
        ).select_related("user").first()
        if membership is None:
            raise CommandError("Bootstrap a local organization owner before loading sample competitions.")

        examples = (
            ("Demo Beginner Mixed", "beginner", "mixed", "fixed_doubles", "round_robin", 12),
            ("Demo Intermediate Scramble", "intermediate", "scramble", "individual_scramble", "round_robin", 10),
            ("Demo Advanced Men", "advanced", "mens", "fixed_doubles", "hybrid", 8),
        )
        start = timezone.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=7)
        courts = list(organization.courts.filter(label__in=["Court 1", "Court 2", "Court 7"], is_active=True))
        for offset, (name, skill, division, pairing, format_name, count) in enumerate(examples):
            if organization.events.filter(name=name).exists():
                continue
            event = Event.objects.create(
                organization=organization, created_by=membership.user, name=name,
                skill_level=skill, division=division, pairing_mode=pairing, competition_format=format_name,
            )
            players = [
                Player.objects.get_or_create(
                    organization=organization, display_name=f"{name} Player {number:02d}",
                )[0]
                for number in range(1, count + 1)
            ]
            Registration.objects.bulk_create([
                Registration(event=event, player=player, created_by=membership.user) for player in players
            ])
            if pairing == PairingMode.FIXED_DOUBLES:
                for number, index in enumerate(range(0, count, 2), start=1):
                    team = Team.objects.create(event=event, name=f"Demo Team {number}", seed=number)
                    TeamMember.objects.bulk_create([
                        TeamMember(team=team, event=event, player=player) for player in players[index:index + 2]
                    ])
            session_start = start + timedelta(days=offset)
            session = PlaySession.objects.create(event=event, starts_at=session_start, ends_at=session_start + timedelta(hours=5))
            session.courts.set(courts)
        self.stdout.write(self.style.SUCCESS("Loaded three synthetic draft competitions."))
