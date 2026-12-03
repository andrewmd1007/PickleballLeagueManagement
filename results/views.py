import csv

from allauth.account.models import EmailAddress
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from accounts.models import Membership
from competitions.models import AccessToken, Event, Registration
from competitions.services import active_session_grant, has_approved_password_enrollment
from results.forms import ResultForm, ReviewForm
from results.models import Scorecard, Submission
from results.services import review_score, score_context, submit_score
from results.standings import event_standings
from scheduling.services import published_matches


@login_required(login_url="account_login")
@require_http_methods(["GET", "POST"])
def score_match(request, event_id, fixture_id):
    event, match, staff, side = score_context(request.user, event_id, fixture_id)
    card = getattr(match.fixture, "scorecard", None)
    latest = card.latest if card else None
    can_submit = staff or latest is None or (
        card.status == Scorecard.Status.PENDING and latest.actor_id == request.user.id
    )
    can_review = card is not None and (
        (card.status == Scorecard.Status.PENDING and (staff or latest.submitted_side not in (None, side)))
        or (card.status == Scorecard.Status.DISPUTED and staff)
    )

    if event.status != Event.Status.SCHEDULED:
        if request.method == "POST":
            raise Http404
        can_submit = can_review = False

    submitted = request.method == "POST" and request.POST.get("action") == "submit"
    reviewed = request.method == "POST" and request.POST.get("action") == "review"
    form = ResultForm(
        request.POST if submitted else None,
        series=event.games_per_match, staff=staff, latest=latest,
        initial={"match_revision": match.pk},
    )
    review = ReviewForm(
        request.POST if reviewed else None,
        auto_id="review_%s",
        initial={"expected": latest.id if latest else None},
    )
    if submitted and form.is_valid():
        data = form.cleaned_data
        try:
            submit_score(
                request.user, event.id, fixture_id, data["expected"], data["games"],
                kind=data.get("kind", Submission.Kind.SCORED), winner=data.get("winner"),
                reason=data.get("reason", ""), override=data.get("override", False),
                match_revision=data["match_revision"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Result confirmed." if staff else "Score sent for opposing-side verification.")
            return redirect("score-match", event.id, fixture_id)
    elif reviewed and review.is_valid():
        try:
            review_score(request.user, event.id, fixture_id, **review.cleaned_data)
        except ValidationError as error:
            review.add_error(None, error)
        else:
            messages.success(request, "Review saved.")
            return redirect("score-match", event.id, fixture_id)

    dispute = None
    if card and card.status == Scorecard.Status.DISPUTED:
        dispute = event.audit_entries.filter(action="score.disputed", entity_id=str(latest.id)).first()
    return render(request, "results/score.html", {
        "event": event, "match": match, "card": card, "latest": latest, "staff": staff,
        "can_submit": can_submit or submitted, "can_review": can_review or reviewed,
        "form": form, "review": review, "dispute": dispute,
        "history": Paginator(card.submissions.prefetch_related("games"), 10).get_page(request.GET.get("history"))
        if staff and card else None,
    })


def authorized_results_event(request, event_id):
    event = get_object_or_404(Event, id=event_id, status__in=[Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED], schedules__active=True)
    if active_session_grant(request.session, event.id, AccessToken.Purpose.SPECTATOR):
        return event
    user = request.user
    if user.is_authenticated:
        staff = Membership.objects.filter(
            organization_id=event.organization_id, user=user, status=Membership.Status.ACTIVE,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).exists()
        enrolled = Registration.objects.filter(
            event=event, player__linked_user=user, status=Registration.Status.CONFIRMED,
        ).exists()
        verified = enrolled and EmailAddress.objects.filter(user=user, email__iexact=user.email, verified=True).exists()
        if staff or verified or has_approved_password_enrollment(user, event):
            return event
    raise Http404


@require_GET
def standings(request, event_id):
    event = authorized_results_event(request, event_id)
    rows = event_standings(event)
    return render(request, "results/standings.html", {
        "event": event, "rows": rows,
        "uneven": len({row.played for row in rows}) > 1,
    })


@require_GET
def standings_csv(request, event_id):
    event = authorized_results_event(request, event_id)
    response = _csv_response("standings.csv")
    writer = csv.writer(response)
    writer.writerow(["Rank", "Entrant", "Played", "Wins", "Losses", "Win percentage", "Points for", "Points against", "Differential", "Forfeits"])
    for row in event_standings(event):
        writer.writerow([
            row.rank, _csv_text(row.name), row.played, row.wins, row.losses,
            f"{row.win_percentage:.1f}" if row.played else "",
            row.points_for, row.points_against, row.differential, row.forfeits,
        ])
    return response


def _csv_response(filename):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _csv_text(value):
    if value.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


@require_GET
def scores_csv(request, event_id):
    event = authorized_results_event(request, event_id)
    response = _csv_response("official-scores.csv")
    writer = csv.writer(response)
    writer.writerow([
        "Fixture", "Stage", "Round", "Court", "Side 1", "Side 2", "Result", "Winner",
        "Game", "Side 1 points", "Side 2 points", "Staff override",
    ])
    for match in published_matches(event):
        card = getattr(match.fixture, "scorecard", None)
        if not card or not card.official:
            continue
        submission = card.official
        sides = [
            side.display_name or " / ".join(person.display_name for person in side.participants.all())
            for side in match.sides.all()
        ]
        row = [
            match.fixture_id, "Playoffs" if getattr(match.fixture, "playoff_node", None) else "Round robin",
            match.round_number, _csv_text(match.court.label),
            *map(_csv_text, sides), card.get_status_display(), submission.winner,
        ]
        games = list(submission.games.all())
        if games:
            for game in games:
                writer.writerow([*row, game.number, game.side_one, game.side_two, submission.overridden])
        else:
            writer.writerow([*row, "", "", "", submission.overridden])
    return response


@require_GET
def schedule_csv(request, event_id):
    event = authorized_results_event(request, event_id)
    response = _csv_response("published-schedule.csv")
    writer = csv.writer(response)
    writer.writerow(["Start", "End", "Court", "Stage", "Round", "Side 1", "Side 2"])
    for match in published_matches(event):
        sides = [
            side.display_name or " / ".join(person.display_name for person in side.participants.all())
            for side in match.sides.all()
        ]
        writer.writerow([
            timezone.localtime(match.starts_at).isoformat(),
            timezone.localtime(match.ends_at).isoformat(),
            _csv_text(match.court.label),
            "Playoffs" if getattr(match.fixture, "playoff_node", None) else "Round robin",
            match.round_number,
            *map(_csv_text, sides),
        ])
    return response


@require_GET
def court_schedule(request, event_id):
    event = authorized_results_event(request, event_id)
    courts = {}
    for match in published_matches(event):
        courts.setdefault(match.court.label, []).append(match)
    return render(request, "results/court_schedule.html", {
        "event": event, "courts": sorted(courts.items()),
    })
