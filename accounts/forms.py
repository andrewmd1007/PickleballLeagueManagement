from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django import forms

from accounts.models import User


class EmailUserCreationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("email",)


class EmailUserChangeForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"


class StaffInvitationForm(forms.Form):
    email = forms.EmailField(label="Staff member email")


class InvitationAcceptanceForm(forms.Form):
    token = forms.CharField(
        min_length=40,
        max_length=128,
        widget=forms.HiddenInput(attrs={"data-fragment-token-input": ""}),
    )
