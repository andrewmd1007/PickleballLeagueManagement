import csv
from dataclasses import asdict
from secrets import token_urlsafe
from time import time

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.forms.models import model_to_dict
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from competitions.forms import EventForm
from competitions.models import League, Registration
from competitions.roster_ops import (
    ImportRow, MUTABLE_ROSTER, duplicate_event, import_roster, parse_roster,
    preview_decisions, roster_preview,
)
from people.models import Player
from results.views import _csv_response, _csv_text
from scheduling.services import staff_event


STAGING_KEY = "event_roster_csv"
PREVIEW_DURATION_SECONDS = 600


class RosterUploadForm(forms.Form):
    file = forms.FileField(label="CSV roster", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}))
    name_column = forms.CharField(initial="name", max_length=120, label="Name column")
    email_column = forms.CharField(required=False, max_length=120, label="Email column")
    phone_column = forms.CharField(required=False, max_length=120, label="Phone column")


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def duplicate(request, event_id):
    event = staff_event(request.user, event_id)
    selected = request.POST.getlist("players")
    initial = model_to_dict(event, fields=EventForm.Meta.fields)
    initial.update(name=f"{event.name[:153]} copy", registration_opens_at=None, registration_closes_at=None)
    if event.league_id and event.league.status == League.Status.ARCHIVED:
        initial["league"] = None
    form = EventForm(
        request.POST if request.method == "POST" else None,
        initial=initial, organization=event.organization,
    )
    if request.method == "POST" and form.is_valid():
        try:
            copy = duplicate_event(request.user, event.id, request.POST)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Event copied as a new draft.")
            return redirect("event-manage", copy.id)
    roster = [
        (registration.player, str(registration.player_id) in selected)
        for registration in event.registrations.select_related("player").filter(
            status=Registration.Status.CONFIRMED, player__status=Player.Status.ACTIVE,
        )
    ]
    return render(request, "competitions/duplicate_event.html", {
        "event": event, "form": form, "roster": roster,
        "shift_days": request.POST.get("shift_days", ""), "reuse_teams": bool(request.POST.get("reuse_teams")),
    })


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def roster_csv_import(request, event_id):
    event = staff_event(request.user, event_id)
    if event.status not in MUTABLE_ROSTER:
        messages.error(request, "This event is not accepting roster changes.")
        return redirect("event-manage", event.id)
    confirming = request.method == "POST" and request.POST.get("action") == "confirm"
    form = RosterUploadForm(
        request.POST if request.method == "POST" and not confirming else None,
        request.FILES if request.method == "POST" and not confirming else None,
    )
    preview = None
    token = None
    confirmation_errors = []
    if confirming:
        stage = request.session.get(STAGING_KEY) or {}
        if (
            stage.get("event") != str(event.id) or stage.get("actor") != str(request.user.id)
            or stage.get("token") != request.POST.get("token") or stage.get("expires", 0) < time()
        ):
            confirmation_errors = ["This preview expired or belongs to another upload. Upload the CSV again."]
        else:
            request.session.pop(STAGING_KEY, None)
            try:
                count = import_roster(
                    request.user, event.id, [ImportRow(**row) for row in stage["rows"]], stage["decisions"],
                )
            except ValidationError as error:
                confirmation_errors = error.messages
            else:
                noun = "row" if count == 1 else "rows"
                messages.success(request, f"Imported {count} roster {noun}.")
                return redirect("event-manage", event.id)
    elif request.method == "POST" and form.is_valid():
        request.session.pop(STAGING_KEY, None)
        try:
            rows = parse_roster(form.cleaned_data["file"], {
                field: form.cleaned_data[f"{field}_column"] for field in ("name", "email", "phone")
            })
            preview = roster_preview(event, rows)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            token = token_urlsafe(24)
            request.session[STAGING_KEY] = {
                "event": str(event.id), "actor": str(request.user.id), "token": token,
                "expires": time() + PREVIEW_DURATION_SECONDS,
                "rows": [asdict(row) for row in rows], "decisions": preview_decisions(preview),
            }

    return render(request, "competitions/roster_import.html", {
        "event": event, "form": form, "preview": preview, "token": token,
        "confirmation_errors": confirmation_errors,
    })


@login_required
@require_GET
@never_cache
def roster_csv(request, event_id):
    event = staff_event(request.user, event_id)
    teams = {
        member.player_id: member.team.name
        for member in event.team_members.select_related("team")
    }
    response = _csv_response("roster.csv")
    writer = csv.writer(response)
    writer.writerow(["Name", "Email", "Phone", "Registration status", "Team"])
    for registration in event.registrations.select_related("player"):
        player = registration.player
        writer.writerow([
            _csv_text(player.display_name), _csv_text(player.contact_email), _csv_text(player.contact_phone),
            registration.get_status_display(), _csv_text(teams.get(player.id, "")),
        ])
    return response
