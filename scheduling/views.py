from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from competitions.models import CompetitionFormat, Event
from core.services import record_audit
from results.models import Scorecard
from scheduling.forms import MoveForm, PreviewForm, SessionForm
from scheduling.models import Match
from scheduling.services import (
    generate_preview, locked_event, move_match, publish_schedule, staff_event,
)


SESSION_EDITABLE_STATUSES = {
    Event.Status.DRAFT,
    Event.Status.REGISTRATION_OPEN,
    Event.Status.REGISTRATION_CLOSED,
    Event.Status.SCHEDULED,
}


def _published_matches_on_session():
    return Match.objects.filter(version__active=True)


def _back(event):
    return redirect("schedule-manage", event_id=event.id)


def _error(request, error):
    for message in error.messages:
        messages.error(request, message)


@login_required
@require_GET
def manage(request, event_id):
    event = staff_event(request.user, event_id)
    active = event.schedules.filter(active=True).first()
    version = active or event.schedules.order_by("-created_at", "-id").first()
    matches = (
        version.matches.select_related("court").prefetch_related("sides__participants", "fixture__scorecard__official__games", "fixture__playoff_node")
        if version else []
    )
    pending = []
    disputed = []
    if active:
        for match in matches:
            card = getattr(match.fixture, "scorecard", None)
            if card and card.status == Scorecard.Status.PENDING:
                pending.append(match)
            elif card and card.status == Scorecard.Status.DISPUTED:
                disputed.append(match)
    return render(request, "scheduling/manage.html", {
        "event": event,
        "sessions": event.play_sessions.filter(cancelled=False).annotate(
            has_matches=Exists(_published_matches_on_session().filter(session_id=OuterRef("pk"))),
        ).prefetch_related("courts"),
        "editable": event.status in SESSION_EDITABLE_STATUSES,
        "can_preview": event.status in {Event.Status.DRAFT, Event.Status.REGISTRATION_CLOSED}
        and event.competition_format != CompetitionFormat.BRACKET,
        "preview_form": PreviewForm(),
        "version": version,
        "completion": parse_datetime(version.diagnostics["estimated_completion"])
        if version and version.diagnostics.get("estimated_completion") else None,
        "matches": matches,
        "pending": pending,
        "disputed": disputed,
        "now": timezone.now(),
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def session_form(request, event_id, session_id=None):
    event = locked_event(request.user, event_id)
    if event.status not in SESSION_EDITABLE_STATUSES:
        messages.error(request, "Sessions are locked for this event.")
        return _back(event)
    sessions = event.play_sessions.filter(cancelled=False)
    session = get_object_or_404(sessions, pk=session_id) if session_id is not None else None
    if session is not None and _published_matches_on_session().filter(session=session).exists():
        messages.error(request, "Move the scheduled matches before changing this session.")
        return _back(event)
    form = SessionForm(
        request.POST if request.method == "POST" else None,
        event=event,
        instance=session,
    )
    if request.method == "POST" and form.is_valid():
        session = form.save(commit=False)
        session.event = event
        session.save()
        form.save_m2m()
        record_audit(
            organization_id=event.organization_id,
            event_id=event.id,
            actor_id=request.user.id,
            action="schedule.session_edited" if session_id is not None else "schedule.session_created",
            entity_type="play_session",
            entity_id=session.id,
        )
        messages.success(request, "Session saved.")
        if event.status != Event.Status.SCHEDULED:
            messages.info(request, "Generate a fresh preview to use these settings.")
        return _back(event)
    return render(request, "scheduling/form.html", {
        "event": event,
        "form": form,
        "heading": "Edit session" if session_id is not None else "Add session",
        "session": session,
    })


@login_required
@require_POST
@transaction.atomic
def cancel_session(request, event_id, session_id):
    event = locked_event(request.user, event_id)
    session = get_object_or_404(event.play_sessions, pk=session_id, cancelled=False)
    if event.status not in SESSION_EDITABLE_STATUSES:
        messages.error(request, "Sessions are locked for this event.")
    elif _published_matches_on_session().filter(session=session).exists():
        messages.error(request, "Move the scheduled matches before cancelling this session.")
    else:
        session.cancelled = True
        session.save(update_fields=["cancelled"])
        record_audit(
            organization_id=event.organization_id, event_id=event.id, actor_id=request.user.id,
            action="schedule.session_cancelled", entity_type="play_session", entity_id=session.id,
        )
        messages.success(request, "Session cancelled.")
        if event.status != Event.Status.SCHEDULED:
            messages.info(request, "Generate a fresh preview to use these settings.")
    return _back(event)


@login_required
@require_POST
def preview(request, event_id):
    event = staff_event(request.user, event_id)
    form = PreviewForm(request.POST)
    if not form.is_valid():
        return render(request, "scheduling/form.html", {
            "event": event, "form": form, "heading": "Generate schedule preview",
            "action": reverse("schedule-preview", args=[event.id]),
        }, status=400)
    try:
        generate_preview(request.user, event.id, **form.cleaned_data)
    except ValidationError as error:
        _error(request, error)
    else:
        messages.success(request, "Schedule preview saved.")
    return _back(event)


@login_required
@require_POST
def publish(request, event_id, version_id):
    event = staff_event(request.user, event_id)
    try:
        publish_schedule(request.user, event_id, version_id)
    except ValidationError as error:
        _error(request, error)
    else:
        messages.success(request, "Schedule published.")
    return _back(event)


@login_required
@require_http_methods(["GET", "POST"])
def reschedule(request, event_id, match_id):
    event = staff_event(request.user, event_id)
    match = get_object_or_404(
        Match, version__event=event, version__active=True, pk=match_id,
    )
    form = MoveForm(
        request.POST if request.method == "POST" else None, event=event,
        initial={"session": match.session_id, "court": match.court_id, "starts_at": match.starts_at},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            move_match(request.user, event_id, match_id, data["session"].id, data["court"].id, data["starts_at"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Match moved and schedule updated.")
            return _back(event)
    return render(request, "scheduling/form.html", {
        "event": event, "form": form, "heading": "Move match",
    })
