from django import forms

from competitions.models import CompetitionFormat, Team


def team_name(team):
    return team.name or " / ".join(member.player.display_name for member in team.members.all())


class TeamChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, team):
        return team_name(team)


class BracketForm(forms.Form):
    third_place = forms.BooleanField(required=False, label="Schedule a third-place match")
    advance = forms.IntegerField(required=False, min_value=2, label="Teams advancing")
    tie_teams = TeamChoices(
        queryset=Team.objects.none(), required=False, label="Select teams to advance from a cutoff tie",
        widget=forms.CheckboxSelectMultiple(),
    )
    reason = forms.CharField(max_length=500, required=False, label="Cutoff tie decision reason")
    random_seed = forms.IntegerField(
        required=False, min_value=-(2**63), max_value=2**63 - 1,
        help_text="Leave blank for the seed order shown below.",
    )

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        teams = event.teams.order_by("seed", "name", "id").prefetch_related("members__player")
        self.hybrid = event.competition_format == CompetitionFormat.HYBRID
        self.seed_fields = []
        if self.hybrid:
            self.fields.pop("random_seed")
            self.fields["tie_teams"].queryset = teams
        else:
            for name in ("advance", "tie_teams", "reason"):
                self.fields.pop(name)
            for index, team in enumerate(teams, start=1):
                key = f"team_{team.id}"
                self.fields[key] = forms.IntegerField(
                    initial=index, min_value=1, max_value=len(teams), label=team_name(team),
                )
                self.seed_fields.append((key, team.id))

    def clean(self):
        data = super().clean()
        if not self.hybrid:
            seeds = [(data[key], team) for key, team in self.seed_fields if key in data]
            if len({seed for seed, _ in seeds}) != len(seeds):
                self.add_error(None, "Use each seed number once.")
            data["order"] = [team for _, team in sorted(seeds)]
        return data

    def options(self):
        data = self.cleaned_data
        return {
            "advance": data.get("advance"),
            "order": data.get("order"),
            "random_seed": data.get("random_seed"),
            "third_place": data["third_place"],
            "tie_teams": [team.id for team in data.get("tie_teams", [])],
            "reason": data.get("reason", ""),
        }
