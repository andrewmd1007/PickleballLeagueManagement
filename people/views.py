from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from people.directory import merge_unused_duplicate, staff_organization
from people.models import Player


class ProfileChoice(forms.ModelChoiceField):
    def label_from_instance(self, profile):
        if profile.contact_email:
            return f"{profile.display_name} ({profile.contact_email})"
        return profile.display_name


class DuplicateForm(forms.Form):
    keep = ProfileChoice(queryset=Player.objects.none(), label="Profile to keep")
    retire = ProfileChoice(queryset=Player.objects.none(), label="Duplicate profile to retire")
    reason = forms.CharField(max_length=500)

    def __init__(self, *args, organization, **kwargs):
        super().__init__(*args, **kwargs)
        profiles = organization.players.filter(status=Player.Status.ACTIVE)
        self.fields["keep"].queryset = profiles
        self.fields["retire"].queryset = profiles


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def merge_duplicate(request, organization_id):
    organization = staff_organization(request.user, organization_id)
    form = DuplicateForm(
        request.POST if request.method == "POST" else None, organization=organization,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            merge_unused_duplicate(request.user, organization.id, data["keep"].id, data["retire"].id, data["reason"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Duplicate retired. The kept profile remains active.")
            return redirect("organization-dashboard", organization.id)
    return render(request, "people/merge_duplicate.html", {"organization": organization, "form": form})
