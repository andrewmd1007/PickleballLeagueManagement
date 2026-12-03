from django import forms
from django.core.exceptions import ValidationError

from competitions.models import (
    Division,
    Event,
    League,
    PairingMode,
    PlayerClaimRequest,
    Registration,
)
from people.models import Player


class LeagueForm(forms.ModelForm):
    class Meta:
        model = League
        fields = ["name", "skill_level", "start_date", "end_date"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }


class LeagueDetailsForm(LeagueForm):
    class Meta(LeagueForm.Meta):
        fields = ["name", "start_date", "end_date"]


class EventForm(forms.ModelForm):
    class Meta:
        model = Event
        fields = [
            "name",
            "description",
            "league",
            "skill_level",
            "division",
            "pairing_mode",
            "competition_format",
            "registration_mode",
            "max_players",
            "waitlist_enabled",
            "registration_opens_at",
            "registration_closes_at",
            "target_score",
            "win_by",
            "games_per_match",
            "score_entry_mode",
            "score_cap",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "registration_opens_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}
            ),
            "registration_closes_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}
            ),
        }

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.fields["league"].queryset = League.objects.filter(
            organization=organization,
            status__in=[League.Status.DRAFT, League.Status.ACTIVE],
        )

    def clean(self):
        cleaned_data = super().clean()
        league = cleaned_data.get("league")
        skill_level = cleaned_data.get("skill_level")
        division = cleaned_data.get("division")
        pairing_mode = cleaned_data.get("pairing_mode")
        if league and league.organization_id != self.organization.id:
            self.add_error("league", "Choose a league from this organization.")
        if league and skill_level and league.skill_level != skill_level:
            self.add_error("skill_level", "Match the skill level of the selected league.")
        if division == Division.SCRAMBLE and pairing_mode == PairingMode.FIXED_DOUBLES:
            self.add_error(
                "pairing_mode", "Choose Individual or Team Scramble for this division."
            )
        if division != Division.SCRAMBLE and pairing_mode != PairingMode.FIXED_DOUBLES:
            self.add_error(
                "pairing_mode", "Scramble pairing modes require the Scramble division."
            )
        if self.instance.pk and self.instance.registrations.exists():
            immutable_fields = (
                "skill_level",
                "division",
                "pairing_mode",
                "competition_format",
                "target_score",
                "win_by",
                "games_per_match",
                "score_entry_mode",
                "score_cap",
            )
            for field_name in immutable_fields:
                submitted = cleaned_data.get(field_name)
                current = getattr(self.instance, field_name)
                if submitted != current:
                    self.add_error(
                        field_name,
                        "Competition rules cannot be changed after participants register.",
                    )
        return cleaned_data


class EventDraftForm(EventForm):
    class Meta(EventForm.Meta):
        fields = [
            "name",
            "description",
            "league",
            "skill_level",
            "division",
            "pairing_mode",
        ]


class RegistrationForm(forms.Form):
    display_name = forms.CharField(max_length=120, label="Name shown to participants")


class AdminRegistrationForm(forms.Form):
    player = forms.ModelChoiceField(queryset=Player.objects.none())

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["player"].queryset = Player.objects.filter(
            organization=organization,
            status=Player.Status.ACTIVE,
        )


class ClaimRequestForm(forms.Form):
    player = forms.ModelChoiceField(
        queryset=Player.objects.none(),
        label="Roster entry",
        empty_label="Choose your existing roster entry",
    )

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["player"].queryset = (
            Player.objects.filter(
                organization=event.organization,
                status=Player.Status.ACTIVE,
                linked_user__isnull=True,
                event_registrations__event=event,
                event_registrations__status__in=[
                    Registration.Status.PENDING,
                    Registration.Status.CONFIRMED,
                    Registration.Status.WAITLISTED,
                ],
            )
            .distinct()
        )

    def clean_player(self):
        player = self.cleaned_data["player"]
        if PlayerClaimRequest.objects.filter(
            player=player,
            status=PlayerClaimRequest.Status.PENDING,
        ).exists():
            raise ValidationError("A claim request is already being reviewed.")
        return player


class TeamFormationForm(forms.Form):
    name = forms.CharField(max_length=120, required=False, label="Team name")
    players = forms.ModelMultipleChoiceField(
        queryset=Player.objects.none(),
        label="Confirmed participants",
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["players"].queryset = Player.objects.filter(
            event_registrations__event=event,
            event_registrations__status=Registration.Status.CONFIRMED,
        ).exclude(event_teams__event=event)


class PartnerInvitationForm(forms.Form):
    email = forms.EmailField(label="Partner's email address")


class ClaimInvitationForm(forms.Form):
    email = forms.EmailField(label="Player's email address")


class AccessCodeForm(forms.Form):
    code = forms.CharField(
        min_length=8,
        max_length=8,
        label="Access code",
        strip=True,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "autocapitalize": "characters",
                "spellcheck": "false",
                "data-fragment-access-input": "",
            }
        ),
    )


class EventTemplateForm(forms.Form):
    name = forms.CharField(max_length=120, label="Template name")
