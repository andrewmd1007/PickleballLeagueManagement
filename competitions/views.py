import base64

import qrcode
from allauth.account.models import EmailAddress
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Min, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from qrcode.image.svg import SvgPathImage

from accounts.models import Membership, Organization
from accounts.forms import InvitationAcceptanceForm
from competitions.forms import (
    AccessCodeForm,
    AdminRegistrationForm,
    ClaimInvitationForm,
    ClaimRequestForm,
    EventDraftForm,
    EventForm,
    EventTemplateForm,
    LeagueDetailsForm,
    LeagueForm,
    PartnerInvitationForm,
    RegistrationForm,
    TeamFormationForm,
)
from competitions.models import (
    AccessToken,
    ClaimInvitation,
    Event,
    EventTemplate,
    League,
    PlayerClaimRequest,
    Registration,
    TeamInvitation,
)
from competitions.services import (
    accept_claim_invitation,
    accept_team_invitation,
    active_session_grant,
    allow_access_attempt,
    create_claim_invitation,
    create_event_from_template,
    create_event_template,
    create_team,
    invite_partner,
    issue_event_access_token,
    redeem_event_access,
    redeem_event_access_code,
    register_player,
    request_player_claim,
    resolve_player_claim,
    review_registration,
    revoke_event_access_token,
    transition_event,
)
from core.services import record_audit
from people.models import Player
from scheduling.services import published_matches


def _staff_membership(user, organization_id):
    try:
        return Membership.objects.get(
            organization_id=organization_id,
            user=user,
            status=Membership.Status.ACTIVE,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        )
    except Membership.DoesNotExist as exc:
        raise Http404 from exc


def _event_for_staff(user, event_id):
    event = get_object_or_404(Event, pk=event_id)
    membership = _staff_membership(user, event.organization_id)
    return event, membership


def _verified_email(user):
    return EmailAddress.objects.filter(
        user=user, email__iexact=user.email, verified=True
    ).exists()


def _send_token_invitation(request, recipient, subject, body, route_name, object_id, token):
    invite_url = (
        request.build_absolute_uri(
            reverse(route_name, kwargs={"invitation_id": object_id})
        )
        + f"#{token}"
    )
    send_mail(
        subject=subject,
        message=f"{body}\n\n{invite_url}\n\nThis single-use link expires in seven days.",
        from_email=None,
        recipient_list=[recipient],
        fail_silently=False,
    )


@login_required
def league_list(request, organization_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        memberships__user=request.user,
        memberships__status=Membership.Status.ACTIVE,
        memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    )
    return render(
        request,
        "competitions/league_list.html",
        {
            "organization": organization,
            "leagues": League.objects.filter(organization=organization).prefetch_related("events"),
            "events": organization.events.exclude(status=Event.Status.ARCHIVED).annotate(
                next_session=Min(
                    "play_sessions__starts_at",
                    filter=Q(play_sessions__cancelled=False, play_sessions__starts_at__gte=timezone.now()),
                ),
            ),
            "archived_events": organization.events.filter(status=Event.Status.ARCHIVED),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def create_league(request, organization_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        memberships__user=request.user,
        memberships__status=Membership.Status.ACTIVE,
        memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    )
    form = LeagueForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        league = form.save(commit=False)
        league.organization = organization
        league.created_by = request.user
        league.save()
        messages.success(request, "League draft created.")
        return redirect("league-list", organization_id=organization.id)
    return render(
        request,
        "competitions/league_form.html",
        {"organization": organization, "form": form, "heading": "Create league"},
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def edit_league(request, organization_id, league_id):
    membership = _staff_membership(request.user, organization_id)
    leagues = League.objects.filter(
        organization_id=organization_id,
        status__in=[League.Status.DRAFT, League.Status.ACTIVE],
    )
    if request.method == "POST":
        leagues = leagues.select_for_update()
    league = get_object_or_404(leagues, pk=league_id)
    if request.method == "POST" and request.POST.get("action") == "archive":
        if league.events.exclude(status__in=[Event.Status.ARCHIVED, Event.Status.CANCELLED]).exists():
            messages.error(request, "Archive or cancel this league's events first.")
            return redirect("league-edit", organization_id=organization_id, league_id=league.id)
        league.status = League.Status.ARCHIVED
        league.save(update_fields=["status", "updated_at"])
        record_audit(
            organization_id=organization_id,
            actor_id=membership.user_id,
            action="league.archived",
            entity_type="league",
            entity_id=league.id,
        )
        messages.success(request, "League archived.")
        return redirect("league-list", organization_id=organization_id)

    form = LeagueDetailsForm(
        request.POST if request.method == "POST" else None, instance=league
    )
    if request.method == "POST" and form.is_valid():
        if form.has_changed():
            form.save()
            record_audit(
                organization_id=organization_id,
                actor_id=membership.user_id,
                action="league.edited",
                entity_type="league",
                entity_id=league.id,
                details={"fields": form.changed_data},
            )
        messages.success(request, "League details saved.")
        return redirect("league-list", organization_id=organization_id)
    return render(
        request,
        "competitions/league_form.html",
        {
            "organization": league.organization,
            "league": league,
            "form": form,
            "heading": "Edit league",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def create_event(request, organization_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        memberships__user=request.user,
        memberships__status=Membership.Status.ACTIVE,
        memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    )
    form = EventDraftForm(
        request.POST if request.method == "POST" else None, organization=organization
    )
    if request.method == "POST" and form.is_valid():
        event = form.save(commit=False)
        event.organization = organization
        event.created_by = request.user
        event.full_clean()
        event.save()
        messages.success(request, "Event draft saved. Review the rules before opening registration.")
        return redirect(reverse("event-manage", kwargs={"event_id": event.id}) + "#event-settings-heading")
    return render(
        request,
        "competitions/event_form.html",
        {
            "organization": organization,
            "form": form,
            "heading": "Create event draft",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def event_manage(request, event_id):
    event, membership = _event_for_staff(request.user, event_id)
    if request.method == "POST":
        event = Event.objects.select_for_update().select_related("organization").get(pk=event.id)
        if event.status in {Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.CANCELLED, Event.Status.ARCHIVED}:
            messages.error(request, "Event settings are locked.")
            return redirect("event-manage", event_id=event.id)
    form = EventForm(request.POST or None, instance=event, organization=event.organization)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        updated.full_clean()
        updated.save()
        messages.success(request, "Event settings saved.")
        return redirect("event-manage", event_id=event.id)

    registrations = event.registrations.select_related("player").order_by(
        "registered_at"
    )
    claims = PlayerClaimRequest.objects.filter(
        player__organization=event.organization,
        player__event_registrations__event=event,
        player__event_registrations__status__in=[
            Registration.Status.PENDING,
            Registration.Status.CONFIRMED,
            Registration.Status.WAITLISTED,
        ],
        status=PlayerClaimRequest.Status.PENDING,
    ).select_related("player", "user").distinct()
    tokens = event.access_tokens.filter(is_active=True)
    templates = EventTemplate.objects.filter(organization=event.organization)
    registration_form = AdminRegistrationForm(organization=event.organization)
    team_form = TeamFormationForm(event=event)
    template_form = EventTemplateForm()
    return render(
        request,
        "competitions/event_manage.html",
        {
            "event": event,
            "membership": membership,
            "has_published_schedule": event.schedules.filter(active=True).exists(),
            "form": form,
            "registrations": registrations,
            "claims": claims,
            "tokens": tokens,
            "templates": templates,
            "registration_form": registration_form,
            "team_form": team_form,
            "template_form": template_form,
            "teams": event.teams.prefetch_related("members__player"),
            "active_count": registrations.filter(
                status__in=[Registration.Status.CONFIRMED, Registration.Status.PENDING]
            ).count(),
        },
    )


@login_required
@require_POST
def event_transition(request, event_id, new_status):
    event, membership = _event_for_staff(request.user, event_id)
    try:
        transition_event(event.id, membership.id, new_status, request.POST.get("reason", ""))
    except (ValueError, ValidationError) as exc:
        message = exc.message if isinstance(exc, ValidationError) else str(exc)
        messages.error(request, message)
    else:
        messages.success(request, "Event status updated.")
    return redirect("event-manage", event_id=event.id)


@login_required
@require_POST
def admin_register_player(request, event_id):
    event, membership = _event_for_staff(request.user, event_id)
    form = AdminRegistrationForm(
        request.POST,
        organization=event.organization,
    )
    if form.is_valid():
        try:
            registration = register_player(
                event.id,
                form.cleaned_data["player"].id,
                request.user,
                admin_membership_id=membership.id,
            )
        except ValidationError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(
                request,
                f"Registration recorded as {registration.get_status_display().lower()}.",
            )
    else:
        messages.error(request, "Choose an active player from this organization.")
    return redirect("event-manage", event_id=event.id)


@login_required
@require_POST
def registration_review(request, event_id, registration_id):
    event, membership = _event_for_staff(request.user, event_id)
    status = request.POST.get("status", "")
    get_object_or_404(Registration, pk=registration_id, event=event)
    try:
        review_registration(
            membership.id, registration_id, status,
            identity_confirmed=request.POST.get("identity_confirmed") == "yes",
        )
    except Registration.DoesNotExist as exc:
        raise Http404 from exc
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Registration review saved.")
    return redirect("event-manage", event_id=event.id)


@login_required
@require_POST
def form_team(request, event_id):
    event, membership = _event_for_staff(request.user, event_id)
    form = TeamFormationForm(request.POST, event=event)
    if not form.is_valid():
        messages.error(request, "Choose exactly two confirmed participants.")
    else:
        try:
            create_team(
                membership.id,
                event.id,
                list(form.cleaned_data["players"].values_list("id", flat=True)),
                form.cleaned_data["name"],
            )
        except ValidationError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(request, "Fixed team created.")
    return redirect("event-manage", event_id=event.id)


@login_required
@require_POST
def review_claim(request, event_id, claim_id):
    event, membership = _event_for_staff(request.user, event_id)
    get_object_or_404(
        PlayerClaimRequest,
        pk=claim_id,
        player__event_registrations__event=event,
        player__event_registrations__status__in=[
            Registration.Status.PENDING,
            Registration.Status.CONFIRMED,
            Registration.Status.WAITLISTED,
        ],
    )
    approve = request.POST.get("decision") == "approve"
    try:
        claim = resolve_player_claim(
            membership.id,
            claim_id,
            approve,
            request.POST.get("reason", ""),
        )
    except PlayerClaimRequest.DoesNotExist as exc:
        raise Http404 from exc
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Player claim {claim.get_status_display().lower()}.")
    return redirect("event-manage", event_id=event.id)


@login_required
@require_POST
def create_event_template_view(request, event_id):
    event, membership = _event_for_staff(request.user, event_id)
    form = EventTemplateForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a template name.")
    else:
        try:
            create_event_template(
                membership.id,
                event.id,
                form.cleaned_data["name"],
            )
        except ValidationError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(request, "Event settings saved as a template.")
    return redirect("event-manage", event_id=event.id)


@login_required
@require_http_methods(["GET", "POST"])
def create_event_from_template_view(request, organization_id, template_id):
    organization = get_object_or_404(
        Organization,
        pk=organization_id,
        memberships__user=request.user,
        memberships__status=Membership.Status.ACTIVE,
        memberships__role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
    )
    template = get_object_or_404(
        EventTemplate, pk=template_id, organization=organization
    )
    form = EventTemplateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        membership = _staff_membership(request.user, organization.id)
        try:
            event = create_event_from_template(
                membership.id,
                template.id,
                form.cleaned_data["name"],
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
        else:
            messages.success(request, "New event draft created from the template.")
            return redirect("event-manage", event_id=event.id)
    return render(
        request,
        "competitions/template_event_form.html",
        {
            "organization": organization,
            "template": template,
            "form": form,
        },
    )


@login_required
@require_POST
def issue_event_access_view(request, event_id, purpose):
    event, membership = _event_for_staff(request.user, event_id)
    try:
        token, raw_token = issue_event_access_token(
            event.id, membership.id, purpose
        )
    except ValidationError as exc:
        messages.error(request, exc.message)
        return redirect("event-manage", event_id=event.id)

    access_url = request.build_absolute_uri(
        reverse(
            "event-access",
            kwargs={"event_id": event.id, "purpose": token.purpose},
        )
    )
    qr_url = f"{access_url}#{raw_token}"
    qr = qrcode.QRCode(box_size=5, border=3)
    qr.add_data(qr_url)
    qr.make(fit=True)
    image = qr.make_image(image_factory=SvgPathImage)
    qr_data = base64.b64encode(image.to_string(encoding="utf-8")).decode("ascii")
    return render(
        request,
        "competitions/access_issued.html",
        {
            "event": event,
            "purpose": token.purpose,
            "code": raw_token,
            "qr_url": qr_url,
            "qr_data": qr_data,
            "access_path": reverse(
                "event-access",
                kwargs={"event_id": event.id, "purpose": token.purpose},
            ),
        },
    )


@login_required
@require_POST
def revoke_event_access_view(request, event_id, token_id):
    event, membership = _event_for_staff(request.user, event_id)
    try:
        revoke_event_access_token(event.id, membership.id, token_id)
    except AccessToken.DoesNotExist as exc:
        raise Http404 from exc
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Access code revoked.")
    return redirect("event-manage", event_id=event.id)


@require_http_methods(["GET", "POST"])
def event_access(request, event_id, purpose):
    if purpose not in AccessToken.Purpose.values:
        raise Http404
    visible_statuses = (
        [Event.Status.REGISTRATION_OPEN]
        if purpose == AccessToken.Purpose.PLAYER
        else [Event.Status.REGISTRATION_OPEN, Event.Status.REGISTRATION_CLOSED, Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED]
    )
    event = get_object_or_404(Event, pk=event_id, status__in=visible_statuses)
    if event.status == Event.Status.ARCHIVED and not event.schedules.filter(active=True).exists():
        raise Http404
    form = AccessCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client_address = request.META.get("REMOTE_ADDR", "unknown")
        if not allow_access_attempt(client_address):
            form = AccessCodeForm()
            form.add_error(None, "Too many attempts. Wait a minute and try again.")
        else:
            try:
                token = redeem_event_access(
                    event.id, purpose, form.cleaned_data["code"]
                )
            except ValidationError:
                form = AccessCodeForm()
                form.add_error(None, "This access code is invalid or unavailable.")
            else:
                grants = request.session.get("event_access", {})
                event_grants = grants.get(str(event.id), {})
                event_grants[purpose] = str(token.id)
                grants[str(event.id)] = event_grants
                request.session["event_access"] = grants
                destination = (
                    "player-join"
                    if purpose == AccessToken.Purpose.PLAYER
                    else "spectator-event"
                )
                return redirect(destination, event_id=event.id)
    return render(
        request,
        "competitions/event_access.html",
        {
            "event": event,
            "purpose": purpose,
            "form": form,
        },
    )


@require_http_methods(["GET", "POST"])
def access_code_lookup(request):
    form = AccessCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client_address = request.META.get("REMOTE_ADDR", "unknown")
        if not allow_access_attempt(client_address):
            form = AccessCodeForm()
            form.add_error(None, "Too many attempts. Wait a minute and try again.")
        else:
            try:
                token = redeem_event_access_code(form.cleaned_data["code"])
            except ValidationError:
                form = AccessCodeForm()
                form.add_error(None, "This access code is invalid or unavailable.")
            else:
                grants = request.session.get("event_access", {})
                event_grants = grants.get(str(token.event_id), {})
                event_grants[token.purpose] = str(token.id)
                grants[str(token.event_id)] = event_grants
                request.session["event_access"] = grants
                destination = (
                    "player-join"
                    if token.purpose == AccessToken.Purpose.PLAYER
                    else "spectator-event"
                )
                return redirect(destination, event_id=token.event_id)
    return render(request, "competitions/access_lookup.html", {"form": form})


@login_required(login_url="account_login")
@require_http_methods(["GET", "POST"])
def player_join(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    player = Player.objects.filter(
        organization=event.organization, linked_user=request.user
    ).first()
    existing = None
    if player:
        existing = Registration.objects.filter(event=event, player=player).first()
    has_player_grant = (
        active_session_grant(
            request.session, event.id, AccessToken.Purpose.PLAYER
        )
        is not None
    )
    already_enrolled = existing is not None and existing.status in {
        Registration.Status.PENDING,
        Registration.Status.CONFIRMED,
        Registration.Status.WAITLISTED,
    }
    if not has_player_grant and not already_enrolled:
        return redirect(
            "event-access",
            event_id=event.id,
            purpose=AccessToken.Purpose.PLAYER,
        )
    verified_email = _verified_email(request.user)
    password_request = not verified_email
    approved_for_event = verified_email or (
        existing is not None and existing.status == Registration.Status.CONFIRMED
        and existing.approved_password_account_id == request.user.id and player.status == Player.Status.ACTIVE
    )
    if existing and not approved_for_event and not existing.password_approval_requested:
        messages.error(request, "Verify your email to access this existing registration.")
        return redirect("account_email")

    can_register = (
        existing is None
        and has_player_grant
        and event.registration_is_open
        and event.registration_mode != Event.RegistrationMode.ADMIN_ONLY
    )
    pending_claim = (
        PlayerClaimRequest.objects.filter(
            user=request.user,
            status=PlayerClaimRequest.Status.PENDING,
            player__event_registrations__event=event,
            player__event_registrations__status__in=[
                Registration.Status.PENDING,
                Registration.Status.CONFIRMED,
                Registration.Status.WAITLISTED,
            ],
        )
        .select_related("player")
        .first()
    )
    form = RegistrationForm(
        request.POST or None,
        initial={"display_name": player.display_name if player else ""},
    )
    if request.method == "POST" and form.is_valid():
        if existing is not None:
            form.add_error(None, "You already have a registration for this event.")
        elif not can_register:
            form.add_error(None, "Registration is not open for this event.")
        else:
            try:
                with transaction.atomic():
                    if player is None:
                        player, _ = Player.objects.get_or_create(
                            organization=event.organization,
                            linked_user=request.user,
                            defaults={
                                "display_name": form.cleaned_data["display_name"],
                            },
                        )
                    elif not password_request:
                        player.display_name = form.cleaned_data["display_name"].strip()
                        player.save(update_fields=["display_name", "updated_at"])
                    registration = register_player(
                        event.id, player.id, request.user, request_staff_approval=password_request,
                    )
            except ValidationError as exc:
                form.add_error(None, exc.message)
            else:
                messages.success(
                    request,
                    f"Your registration is {registration.get_status_display().lower()}.",
                )
                return redirect("player-join", event_id=event.id)

    return render(
        request,
        "competitions/player_join.html",
        {
            "event": event,
            "form": form,
            "registration": existing,
            "pending_claim": pending_claim,
            "can_register": can_register,
            "password_request": password_request,
            "approved_for_event": approved_for_event,
            "matches": published_matches(event, player.id)
            if approved_for_event and existing and existing.status == Registration.Status.CONFIRMED and event.status in {Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED}
            else [],
        },
    )


@login_required(login_url="account_login")
@require_http_methods(["GET", "POST"])
def player_claim(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    if active_session_grant(
        request.session, event.id, AccessToken.Purpose.PLAYER
    ) is None:
        return redirect(
            "event-access",
            event_id=event.id,
            purpose=AccessToken.Purpose.PLAYER,
        )
    form = ClaimRequestForm(
        request.POST or None,
        event=event,
    )
    if request.method == "POST" and form.is_valid():
        try:
            request_player_claim(
                event.id,
                form.cleaned_data["player"].id,
                request.user,
            )
        except ValidationError as exc:
            form.add_error(None, exc.message)
        else:
            messages.success(
                request,
                "Claim request submitted for administrator review.",
            )
            return redirect("player-join", event_id=event.id)
    return render(
        request,
        "competitions/player_claim.html",
        {"event": event, "form": form},
    )


@login_required(login_url="account_login")
@require_POST
def invite_partner_view(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    if active_session_grant(
        request.session, event.id, AccessToken.Purpose.PLAYER
    ) is None:
        return redirect(
            "event-access",
            event_id=event.id,
            purpose=AccessToken.Purpose.PLAYER,
        )
    form = PartnerInvitationForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid partner email address.")
        return redirect("player-join", event_id=event.id)
    try:
        invitation, raw_token = invite_partner(
            event.id,
            request.user,
            form.cleaned_data["email"],
        )
    except ValidationError as exc:
        messages.error(request, exc.message)
        return redirect("player-join", event_id=event.id)
    _send_token_invitation(
        request,
        invitation.email,
        f"Pickleball partner invitation — {event.name}",
        f"You have been invited to join a fixed team for {event.name}.",
        "team-invitation-accept",
        invitation.id,
        raw_token,
    )
    messages.success(request, "Partner invitation sent.")
    return redirect("player-join", event_id=event.id)


@require_http_methods(["GET", "POST"])
def accept_team_invitation_view(request, invitation_id):
    invitation = get_object_or_404(
        TeamInvitation.objects.select_related("team__event"),
        pk=invitation_id,
    )
    form = InvitationAcceptanceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not request.user.is_authenticated:
            form.add_error(None, "Sign in with the invited email before accepting.")
        else:
            try:
                accept_team_invitation(
                    invitation.id,
                    form.cleaned_data["token"],
                    request.user,
                )
            except ValidationError as exc:
                form = InvitationAcceptanceForm()
                form.add_error(None, exc.message)
            else:
                messages.success(request, "You joined the team.")
                return redirect("home")
    return render(
        request,
        "competitions/invitation_accept.html",
        {
            "form": form,
            "invitation": invitation,
            "invitation_type": "team",
            "is_authenticated": request.user.is_authenticated,
            "login_url": reverse("account_login")
            + "?next="
            + reverse("team-invitation-accept", kwargs={"invitation_id": invitation.id}),
        },
    )


@login_required
@require_POST
def create_claim_invitation_view(request, event_id, player_id):
    event, membership = _event_for_staff(request.user, event_id)
    player = get_object_or_404(
        Player,
        pk=player_id,
        organization=event.organization,
        linked_user__isnull=True,
        event_registrations__event=event,
        event_registrations__status__in=[
            Registration.Status.PENDING,
            Registration.Status.CONFIRMED,
            Registration.Status.WAITLISTED,
        ],
    )
    form = ClaimInvitationForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid email address for the player.")
        return redirect("event-manage", event_id=event.id)
    try:
        invitation, raw_token = create_claim_invitation(
            membership.id,
            player.id,
            form.cleaned_data["email"],
        )
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        recipient = invitation.email
        _send_token_invitation(
            request,
            recipient,
            f"Claim your pickleball roster profile — {event.name}",
            f"An administrator invited you to claim {player.display_name}.",
            "claim-invitation-accept",
            invitation.id,
            raw_token,
        )
        messages.success(request, f"Claim invitation sent to {recipient}.")
    return redirect("event-manage", event_id=event.id)


@require_http_methods(["GET", "POST"])
def accept_claim_invitation_view(request, invitation_id):
    invitation = get_object_or_404(
        ClaimInvitation.objects.select_related("player"),
        pk=invitation_id,
    )
    form = InvitationAcceptanceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not request.user.is_authenticated:
            form.add_error(None, "Sign in with the invited email before accepting.")
        else:
            try:
                player = accept_claim_invitation(
                    invitation.id,
                    form.cleaned_data["token"],
                    request.user,
                )
            except ValidationError as exc:
                form = InvitationAcceptanceForm()
                form.add_error(None, exc.message)
            else:
                messages.success(
                    request,
                    f"You claimed the roster entry for {player.display_name}.",
                )
                return redirect("home")
    return render(
        request,
        "competitions/invitation_accept.html",
        {
            "form": form,
            "invitation": invitation,
            "invitation_type": "claim",
            "is_authenticated": request.user.is_authenticated,
            "login_url": reverse("account_login")
            + "?next="
            + reverse("claim-invitation-accept", kwargs={"invitation_id": invitation.id}),
        },
    )


@require_GET
def spectator_event(request, event_id):
    event = get_object_or_404(Event.objects.select_related("bracket"), pk=event_id)
    if event.status == Event.Status.ARCHIVED and not event.schedules.filter(active=True).exists():
        raise Http404
    if active_session_grant(
        request.session, event.id, AccessToken.Purpose.SPECTATOR
    ) is None:
        return redirect(
            "event-access",
            event_id=event.id,
            purpose=AccessToken.Purpose.SPECTATOR,
        )
    page = None
    if event.status in {Event.Status.SCHEDULED, Event.Status.COMPLETED, Event.Status.ARCHIVED}:
        page = Paginator(published_matches(event), 24).get_page(request.GET.get("page"))
    return render(
        request,
        "competitions/spectator_event.html",
        {
            "event": {
                "id": event.id,
                "has_bracket": hasattr(event, "bracket"),
                "name": event.name,
                "description": event.description,
                "skill_level": event.get_skill_level_display(),
                "division": event.get_division_display(),
                "status": event.get_status_display(),
            },
            "matches": page.object_list if page else [],
            "schedule_page": page,
        },
    )
