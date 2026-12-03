from django import forms
from django.core.exceptions import ValidationError

from results.models import Submission


class ResultForm(forms.Form):
    expected = forms.IntegerField(required=False, widget=forms.HiddenInput())
    match_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput())
    reason = forms.CharField(required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}))
    kind = forms.ChoiceField(choices=Submission.Kind.choices)
    winner = forms.TypedChoiceField(
        required=False, choices=[("", "Choose a side"), (1, "Side 1"), (2, "Side 2")],
        coerce=int, empty_value=None, label="Forfeit winner",
    )
    override = forms.BooleanField(required=False, label="Override normal game ending rules")

    def __init__(self, *args, series, staff, latest, **kwargs):
        super().__init__(*args, **kwargs)
        self.series = series
        self.fields["reason"].help_text = "Required for staff corrections, overrides, forfeits, and cancellations."
        if not staff:
            for name in ("reason", "kind", "winner", "override"):
                del self.fields[name]
        self.initial["expected"] = latest.id if latest else None
        self.initial["kind"] = Submission.Kind.SCORED
        games = list(latest.games.all()) if latest else []
        for number in range(1, series + 1):
            for side in (1, 2):
                key = f"game_{number}_side_{side}"
                self.fields[key] = forms.IntegerField(
                    min_value=0, max_value=32767, required=False, label=f"Game {number}, side {side}",
                    widget=forms.NumberInput(attrs={"inputmode": "numeric", "data-score-input": ""}),
                )
                if number <= len(games):
                    self.initial[key] = getattr(games[number - 1], "side_one" if side == 1 else "side_two")

    @property
    def game_fields(self):
        return [(self[f"game_{number}_side_1"], self[f"game_{number}_side_2"]) for number in range(1, self.series + 1)]

    def clean(self):
        cleaned = super().clean()
        games = []
        gap = False
        for number in range(1, self.series + 1):
            one = cleaned.get(f"game_{number}_side_1")
            two = cleaned.get(f"game_{number}_side_2")
            if one is None and two is None:
                gap = True
            elif one is None or two is None or gap:
                raise ValidationError("Enter both scores for each game in order.")
            else:
                games.append((one, two))
        cleaned["games"] = games
        return cleaned


class ReviewForm(forms.Form):
    expected = forms.IntegerField(min_value=1, widget=forms.HiddenInput())
    decision = forms.ChoiceField(choices=[("confirm", "Confirm"), ("dispute", "Dispute")])
    reason = forms.CharField(required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}))
