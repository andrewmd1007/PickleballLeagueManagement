from dataclasses import dataclass

from competitions.models import PairingMode
from results.models import Submission
from scheduling.services import published_matches


@dataclass
class Standing:
    name: str
    entrant_id: object = None
    wins: int = 0
    losses: int = 0
    points_for: int = 0
    points_against: int = 0
    forfeits: int = 0
    rank: int = 0

    @property
    def played(self):
        return self.wins + self.losses

    @property
    def win_percentage(self):
        return 100 * self.wins / self.played if self.played else None

    @property
    def differential(self):
        return self.points_for - self.points_against

    @property
    def ordering(self):
        return -self.wins, self.losses, -self.points_for, -self.differential


def event_standings(event):
    rows = {}
    individual = event.pairing_mode == PairingMode.INDIVIDUAL_SCRAMBLE
    for match in published_matches(event).filter(fixture__playoff_node__isnull=True):
        scorecard = getattr(match.fixture, "scorecard", None)
        official = scorecard.official if scorecard else None
        totals = [0, 0]
        if official and official.kind == Submission.Kind.SCORED:
            for game in official.games.all():
                totals[0] += game.side_one
                totals[1] += game.side_two

        for side in match.sides.all():
            people = list(side.participants.all())
            entrants = (
                [(person.player_id, person.display_name) for person in people]
                if individual else
                [(side.team_id, side.display_name or " / ".join(person.display_name for person in people))]
            )
            for key, name in entrants:
                row = rows.setdefault(key, Standing(name, entrant_id=key))
                if official is None or official.winner is None:
                    continue
                row.wins += int(side.number == official.winner)
                row.losses += int(side.number != official.winner)
                row.points_for += totals[side.number - 1]
                row.points_against += totals[2 - side.number]
                row.forfeits += int(official.kind == Submission.Kind.FORFEIT)

    standings = sorted(rows.values(), key=lambda row: (*row.ordering, row.name.casefold()))
    previous = None
    rank = 0
    for position, row in enumerate(standings, start=1):
        if row.ordering != previous:
            rank = position
        row.rank = rank
        previous = row.ordering
    return standings
