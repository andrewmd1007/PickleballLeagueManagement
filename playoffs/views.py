from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from accounts.models import Membership
from playoffs.forms import BracketForm
from playoffs.models import Bracket
from playoffs.services import allocate_ready, bracket_rows, preview_bracket, publish_bracket
from results.views import authorized_results_event
from scheduling.services import staff_event


@login_required
@require_http_methods(["GET", "POST"])
def manage(request, event_id):
    event = staff_event(request.user, event_id)
    if Bracket.objects.filter(event=event).exists():
        return redirect("playoff-bracket", event.id)
    form = BracketForm(request.POST if request.method == "POST" else None, event=event)
    preview = None
    if request.method == "POST" and form.is_valid():
        try:
            if request.POST.get("action") == "publish":
                publish_bracket(request.user, event.id, request.POST.get("fingerprint"), **form.options())
                messages.success(request, "Playoff bracket published.")
                return redirect("playoff-bracket", event.id)
            preview = preview_bracket(event, **form.options())
        except ValidationError as error:
            form.add_error(None, error)
    return render(request, "playoffs/manage.html", {"event": event, "form": form, "preview": preview})


@require_GET
def bracket(request, event_id):
    event = authorized_results_event(request, event_id)
    stage = get_object_or_404(Bracket, event=event)
    rows = bracket_rows(stage)
    final = next(row for row in reversed(rows) if not row["node"].third_place)
    third = next((row for row in rows if row["node"].third_place), None)
    return render(request, "playoffs/bracket.html", {
        "event": event, "bracket": stage, "rows": rows,
        "is_staff": request.user.is_authenticated and Membership.objects.filter(
            organization_id=event.organization_id, user=request.user, status=Membership.Status.ACTIVE,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).exists(),
        "champion": final["winner"].seed, "third_place": third["winner"].seed if third else None,
        "runner_up": (
            final["right"].seed if final["winner"].seed == final["left"].seed else final["left"].seed
        ) if final["winner"].seed else None,
    })


@login_required
@require_POST
def allocate(request, event_id):
    event = staff_event(request.user, event_id)
    try:
        remaining = allocate_ready(request.user, event.id)
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect("schedule-manage", event.id)
    if remaining:
        messages.warning(request, f"{remaining} ready playoff matches still need more session time.")
    else:
        messages.success(request, "Ready playoff matches are scheduled.")
    return redirect("playoff-bracket", event.id)
