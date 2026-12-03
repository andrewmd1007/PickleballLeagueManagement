from django import forms
from django.utils import timezone

from venues.models import Court, PlaySession


class LocalDateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self):
        super().__init__(format="%Y-%m-%dT%H:%M")


class SessionForm(forms.ModelForm):
    class Meta:
        model = PlaySession
        fields = ["starts_at", "ends_at", "courts", "match_minutes", "turnover_minutes", "rest_minutes"]
        widgets = {
            "starts_at": LocalDateTimeInput(),
            "ends_at": LocalDateTimeInput(),
            "courts": forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["courts"].queryset = event.organization.courts.filter(is_active=True)

    def clean(self):
        data = super().clean()
        start = data.get("starts_at")
        end = data.get("ends_at")
        if start and end and end <= start:
            self.add_error("ends_at", "Enter an end time after the start.")
        if end and end <= timezone.now():
            self.add_error("ends_at", "Choose a session that ends in the future.")
        return data


class PreviewForm(forms.Form):
    seed = forms.IntegerField(
        initial=1, min_value=-(2 ** 63), max_value=2 ** 63 - 1,
        help_text="Use the same seed to reproduce pairings.",
    )
    target = forms.IntegerField(
        label="Matches per team or player", required=False, min_value=1, max_value=127,
        help_text="Leave blank for full fixed-team round robin. Individual Scramble requires a target.",
    )


class MoveForm(forms.Form):
    session = forms.ModelChoiceField(queryset=PlaySession.objects.none())
    court = forms.ModelChoiceField(queryset=Court.objects.none())
    starts_at = forms.DateTimeField(widget=LocalDateTimeInput())

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].queryset = event.play_sessions.filter(cancelled=False)
        self.fields["court"].queryset = event.organization.courts.filter(
            is_active=True, play_sessions__event=event, play_sessions__cancelled=False,
        ).distinct()
