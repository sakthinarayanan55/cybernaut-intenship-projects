"""Views, role-separated dedicated portals, live sync APIs, and safe error handlers."""
import csv
import functools
import json
import os
from datetime import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from .forms import PortalLoginForm, SyntheticVolunteerRegistrationForm
from .models import (
    Announcement,
    Attendance,
    AuditLog,
    Event,
    PortalRole,
    Shift,
    ShiftRoleType,
    Signup,
    Volunteer,
    Zone,
    canonical_role_label,
    normalize_role_key,
)
from .permissions import (
    can_delete_announcement,
    can_export_roster,
    can_manage_zone,
    get_volunteer_profile,
    is_admin,
    is_coordinator,
    is_organizer_or_admin,
    manageable_zone_ids,
)
from .services import (
    ServiceError,
    admin_create_user,
    admin_delete_user,
    admin_update_user,
    create_announcement,
    create_event,
    create_shift,
    create_signup,
    create_zone,
    delete_announcement,
    get_live_sync_state,
    mark_attendance,
    record_rejected_action,
    review_signup,
    update_event,
    update_shift,
    update_volunteer_roles,
    update_zone,
    withdraw_signup,
)


def api_login_required(view_func):
    """Ensure API callers receive structured 401 JSON instead of HTML login redirects."""

    @functools.wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse(
                {"ok": False, "error": "AUTH_REQUIRED", "message": "Authentication is required."},
                status=401,
            )
        try:
            get_volunteer_profile(request.user)
        except PermissionDenied as exc:
            return JsonResponse(
                {"ok": False, "error": "PERMISSION_DENIED", "message": str(exc)},
                status=403,
            )
        return view_func(request, *args, **kwargs)

    return _wrapped


def _role_home_url_name(profile: Volunteer) -> str:
    if is_admin(profile):
        return "admin_console"
    if is_organizer_or_admin(profile):
        return "organizer_console"
    if is_coordinator(profile):
        return "zone_control"
    return "volunteer_portal"


def _parse_payload(request) -> dict:
    """Parse JSON body or fallback to POST form dict."""
    if request.content_type and "application/json" in request.content_type:
        if not request.body:
            return {}
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServiceError(
                400,
                "INVALID_JSON",
                "Request body contains invalid JSON.",
                action="INVALID_JSON",
            ) from exc
        if not isinstance(data, dict):
            raise ServiceError(
                400,
                "INVALID_JSON",
                "JSON payload must be an object.",
                action="INVALID_JSON",
            )
        return data
    return request.POST.dict()


def _parse_dt(value: str | None):
    if not value:
        return None
    dt = parse_datetime(value)
    if dt is None:
        try:
            dt = datetime.strptime(value, "%Y-%m-%dT%H:%M")
        except ValueError:
            return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _parse_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _idempotency_key(request, payload: dict) -> str:
    return (
        request.headers.get("X-Idempotency-Key")
        or payload.get("idempotency_key")
        or ""
    )


def _service_error_response(err: ServiceError) -> JsonResponse:
    return JsonResponse(
        {
            "ok": False,
            "error": err.error_code,
            "message": err.message,
            "details": err.details,
        },
        status=err.status_code,
    )


def _known_role_options() -> list[tuple[str, str]]:
    """Combine built-in preset roles and any custom typed roles currently used in DB."""
    seen = {}
    for val, label in ShiftRoleType.choices:
        seen[normalize_role_key(val)] = (label, label)

    for raw_role in Shift.objects.values_list("required_role", flat=True).distinct():
        label = canonical_role_label(raw_role)
        norm = normalize_role_key(label)
        if label and norm not in seen:
            seen[norm] = (label, label)

    for roles_list in Volunteer.objects.values_list("approved_roles", flat=True):
        for raw_role in (roles_list or []):
            label = canonical_role_label(raw_role)
            norm = normalize_role_key(label)
            if label and norm not in seen:
                seen[norm] = (label, label)

    return sorted(seen.values(), key=lambda x: x[1].lower())


def _combine_approved_roles(payload: dict) -> list[str]:
    """Merge checkbox-selected approved_roles and optional comma-separated custom_roles."""
    roles = []
    raw_roles = payload.get("approved_roles")
    if isinstance(raw_roles, list):
        roles.extend(str(r).strip() for r in raw_roles if str(r).strip())
    elif isinstance(raw_roles, str) and raw_roles.strip():
        roles.extend(r.strip() for r in raw_roles.split(",") if r.strip())

    custom_raw = str(payload.get("custom_roles") or "").strip()
    if custom_raw:
        roles.extend(r.strip() for r in custom_raw.split(",") if r.strip())
    return roles


def _serialize_shift_for_profile(
    shift: Shift,
    profile: Volunteer,
    my_active_signups_by_shift: dict[int, Signup],
    my_active_windows: list[tuple[int, datetime, datetime, str]],
) -> dict:
    confirmed = int(getattr(shift, "confirmed_cnt", None) or shift.confirmed_count)
    pending = int(getattr(shift, "pending_cnt", None) or shift.pending_count)
    vacancies = max(0, shift.capacity - confirmed)
    fill_pct = min(100, round((confirmed / shift.capacity) * 100)) if shift.capacity else 100

    my_signup = my_active_signups_by_shift.get(shift.id)
    clashing_code = None
    if not my_signup:
        for other_shift_id, other_start, other_end, other_code in my_active_windows:
            if other_shift_id != shift.id and other_start < shift.end_time and other_end > shift.start_time:
                clashing_code = other_code
                break

    role_eligible = (not shift.requires_role_approval) or profile.has_approved_shift_role(shift.required_role)
    can_manage = can_manage_zone(profile, shift.zone)

    local_start = timezone.localtime(shift.start_time)
    local_end = timezone.localtime(shift.end_time)

    return {
        "id": shift.id,
        "code": shift.code,
        "title": shift.title,
        "event_code": shift.event.code,
        "event_title": shift.event.title,
        "zone_code": shift.zone.code,
        "zone_name": shift.zone.name,
        "required_role": shift.required_role,
        "required_role_label": shift.get_required_role_display(),
        "requires_role_approval": shift.requires_role_approval,
        "requires_signup_approval": shift.requires_signup_approval,
        "start_iso": local_start.isoformat(),
        "end_iso": local_end.isoformat(),
        "date_display": local_start.strftime("%a, %d %b %Y"),
        "time_display": f"{local_start.strftime('%H:%M')} - {local_end.strftime('%H:%M')}",
        "capacity": shift.capacity,
        "confirmed_count": confirmed,
        "pending_count": pending,
        "vacancies": vacancies,
        "fill_pct": fill_pct,
        "status": shift.status,
        "status_label": shift.get_status_display(),
        "version": shift.version,
        "notes": shift.notes,
        "my_signup_code": my_signup.code if my_signup else None,
        "my_signup_status": my_signup.status if my_signup else None,
        "my_signup_status_label": my_signup.get_status_display() if my_signup else None,
        "clashing_shift_code": clashing_code,
        "role_eligible": role_eligible,
        "can_manage": can_manage,
    }


def _build_filtered_dashboard_data(request, profile: Volunteer) -> dict:
    q = (request.GET.get("q") or "").strip()
    zone_code = (request.GET.get("zone") or "").strip()
    event_code = (request.GET.get("event") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    role_filter = (request.GET.get("role") or "").strip()
    availability = (request.GET.get("availability") or "").strip()

    base_qs = (
        Shift.objects.select_related("event", "zone")
        .annotate(
            confirmed_cnt=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED), distinct=True),
            pending_cnt=Count("signups", filter=Q(signups__status=Signup.Status.PENDING), distinct=True),
        )
    )

    if not is_coordinator(profile):
        base_qs = base_qs.exclude(status=Shift.Status.DRAFT)

    filtered_qs = base_qs
    if q:
        filtered_qs = filtered_qs.filter(
            Q(code__icontains=q)
            | Q(title__icontains=q)
            | Q(required_role__icontains=q)
            | Q(event__title__icontains=q)
            | Q(event__code__icontains=q)
            | Q(zone__name__icontains=q)
            | Q(zone__code__icontains=q)
        )
    if zone_code:
        filtered_qs = filtered_qs.filter(zone__code=zone_code)
    if event_code:
        filtered_qs = filtered_qs.filter(event__code=event_code)
    if status_filter:
        filtered_qs = filtered_qs.filter(status=status_filter)

    my_active_signups = list(
        Signup.objects.select_related("shift")
        .filter(
            volunteer=profile,
            status__in=[Signup.Status.CONFIRMED, Signup.Status.PENDING],
            shift__status__in=[Shift.Status.PUBLISHED, Shift.Status.DRAFT],
        )
    )
    my_signups_by_shift = {s.shift_id: s for s in my_active_signups}
    my_active_windows = [
        (s.shift_id, s.shift.start_time, s.shift.end_time, s.shift.code)
        for s in my_active_signups
    ]

    if availability == "mine":
        filtered_qs = filtered_qs.filter(id__in=list(my_signups_by_shift.keys()))

    role_filter_norm = normalize_role_key(role_filter) if role_filter else ""

    serialized_shifts = []
    for shift in filtered_qs.order_by("start_time", "code"):
        if role_filter_norm and normalize_role_key(shift.required_role) != role_filter_norm:
            continue
        item = _serialize_shift_for_profile(shift, profile, my_signups_by_shift, my_active_windows)
        if availability == "open" and (item["vacancies"] <= 0 or item["status"] != Shift.Status.PUBLISHED):
            continue
        serialized_shifts.append(item)

    published_shifts = Shift.objects.filter(status=Shift.Status.PUBLISHED).annotate(
        confirmed_cnt=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED), distinct=True),
        pending_cnt=Count("signups", filter=Q(signups__status=Signup.Status.PENDING), distinct=True),
    )
    total_published = 0
    open_shifts = 0
    total_vacancies = 0
    confirmed_total = 0
    pending_total = 0
    for s in published_shifts:
        total_published += 1
        c = int(s.confirmed_cnt or 0)
        p = int(s.pending_cnt or 0)
        v = max(0, s.capacity - c)
        confirmed_total += c
        pending_total += p
        total_vacancies += v
        if v > 0:
            open_shifts += 1

    announcements = [
        {
            "code": a.code,
            "title": a.title,
            "message": a.message,
            "severity": a.severity,
            "severity_label": a.get_severity_display(),
            "zone_code": a.zone.code if a.zone else None,
            "shift_code": a.shift.code if a.shift else None,
            "can_delete": can_delete_announcement(profile, a),
            "created_display": timezone.localtime(a.created_at).strftime("%d %b %H:%M:%S"),
        }
        for a in Announcement.objects.select_related("zone", "shift__zone").filter(is_active=True)[:6]
    ]

    recent_audit = [
        {
            "code": log.code,
            "action": log.action,
            "actor_username": log.actor_username,
            "actor_role": log.actor_role,
            "target_type": log.target_type,
            "target_id": log.target_id,
            "result": log.result,
            "reason": log.reason,
            "created_display": timezone.localtime(log.created_at).strftime("%H:%M:%S"),
        }
        for log in AuditLog.objects.all()[:8]
    ]

    sync_state = get_live_sync_state()
    now_local = timezone.localtime(timezone.now())

    return {
        "revision": sync_state.revision,
        "last_event_summary": sync_state.last_event_summary,
        "server_time_iso": now_local.isoformat(),
        "server_time_display": now_local.strftime("%H:%M:%S"),
        "kpis": {
            "published_shifts": total_published,
            "open_shifts": open_shifts,
            "total_vacancies": total_vacancies,
            "confirmed_signups": confirmed_total,
            "pending_approvals": pending_total,
            "my_assignments": len(my_active_signups),
        },
        "shifts": serialized_shifts,
        "announcements": announcements,
        "recent_audit": recent_audit,
        "filters": {
            "q": q,
            "zone": zone_code,
            "event": event_code,
            "status": status_filter,
            "role": role_filter,
            "availability": availability,
        },
    }


@never_cache
@ensure_csrf_cookie
def login_view(request):
    """Role-based portal entry screen redirecting each user directly to their role page."""
    if request.user.is_authenticated:
        try:
            profile = get_volunteer_profile(request.user)
            return redirect(_role_home_url_name(profile))
        except PermissionDenied:
            pass

    form = PortalLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = form.cleaned_data["username"].strip()
        password = form.cleaned_data["password"]
        portal_choice = (form.cleaned_data.get("portal_choice") or "auto").strip()
        user = authenticate(request, username=username, password=password)
        if user is not None:
            try:
                profile = get_volunteer_profile(user)
            except PermissionDenied:
                messages.error(request, "Account is missing an active portal profile.")
            else:
                if portal_choice and portal_choice != "auto" and profile.role != portal_choice:
                    record_rejected_action(
                        actor_profile=profile,
                        action="ROLE_PORTAL_MISMATCH",
                        target_type="Auth",
                        target_id=portal_choice,
                        reason=f"Account {profile.volunteer_code} ({profile.get_role_display()}) attempted sign-in on {portal_choice} portal.",
                    )
                    messages.error(
                        request,
                        f"Your account is registered as {profile.get_role_display()}. Select '{profile.get_role_display()}' or 'All Roles'.",
                    )
                else:
                    login(request, user)
                    return redirect(_role_home_url_name(profile))
        else:
            record_rejected_action(
                actor_profile=None,
                actor_user=None,
                action="LOGIN_FAILED",
                target_type="Auth",
                target_id=username[:40] or "-",
                reason="Invalid username or password.",
            )
            messages.error(request, "Invalid username or password.")

    demo_accounts = []
    demo_enabled = settings.DEBUG or getattr(settings, "DEMO_PORTAL_MODE", False)
    if "DEMO_SEED_PASSWORD" in os.environ:
        demo_password = os.environ.get("DEMO_SEED_PASSWORD", "").strip()
    elif demo_enabled:
        demo_password = getattr(settings, "DEFAULT_DEMO_PASSWORD", "").strip()
    else:
        demo_password = ""
    if demo_enabled and demo_password:
        seeded_order = ["admin_vc", "raj_org", "maya_lead", "alice_vol", "bob_vol", "neha_vol"]
        by_username = {
            v.user.username: v
            for v in Volunteer.objects.select_related("user").filter(user__username__in=seeded_order)
        }
        for uname in seeded_order:
            if uname in by_username:
                v = by_username[uname]
                demo_accounts.append(
                    {
                        "username": uname,
                        "password": demo_password,
                        "display_name": v.display_name,
                        "role": v.role,
                        "role_label": v.get_role_display(),
                    }
                )

    return render(
        request,
        "auth/login.html",
        {
            "form": form,
            "demo_accounts": demo_accounts,
            "role_portals": [
                {
                    "key": PortalRole.ADMIN,
                    "label": "Administrator",
                    "badge": "Admin Console",
                    "desc": "Full access to manage all roles, organizers, credentials, and audits.",
                },
                {
                    "key": PortalRole.ORGANIZER,
                    "label": "Organizer",
                    "badge": "Coordinator Hub",
                    "desc": "Manage events, zones, team leaders, custom shift roles, and exports.",
                },
                {
                    "key": PortalRole.ZONE_LEAD,
                    "label": "Team Leader",
                    "badge": "Zone Portal",
                    "desc": "Lead assigned zones, control volunteers, approve signups, and check-ins.",
                },
                {
                    "key": PortalRole.VOLUNTEER,
                    "label": "Volunteer",
                    "badge": "Shift Portal",
                    "desc": "Browse open shifts, sign up with conflict checks, and track schedule.",
                },
            ],
        },
    )


@never_cache
@ensure_csrf_cookie
def register_view(request):
    """Create a portal account with role and zone selection."""
    if request.user.is_authenticated and hasattr(request.user, "profile"):
        return redirect(_role_home_url_name(request.user.profile))

    form = SyntheticVolunteerRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        volunteer = form.save()
        login(request, volunteer.user)
        messages.success(
            request,
            f"Welcome {volunteer.display_name} ({volunteer.volunteer_code}) — {volunteer.get_role_display()} account created.",
        )
        return redirect(_role_home_url_name(volunteer))

    return render(
        request,
        "auth/register.html",
        {
            "form": form,
            "zones": Zone.objects.filter(is_active=True).order_by("code"),
            "role_choices": _known_role_options(),
            "debug_mode": settings.DEBUG or getattr(settings, "DEMO_PORTAL_MODE", False),
        },
    )


@require_POST
def logout_view(request):
    """CSRF-protected POST logout."""
    logout(request)
    return redirect("login")


@login_required
@require_GET
def home_redirect_view(request):
    """Route authenticated users straight to their dedicated role webpage."""
    profile = get_volunteer_profile(request.user)
    return redirect(_role_home_url_name(profile))


@login_required
@require_GET
def dashboard_view(request):
    """Dedicated Volunteer Shift Portal & Live Vacancy Board."""
    profile = get_volunteer_profile(request.user)
    payload = _build_filtered_dashboard_data(request, profile)
    zones = Zone.objects.filter(is_active=True)
    events = Event.objects.exclude(status=Event.Status.CANCELLED)

    my_active_signups = list(
        Signup.objects.select_related("shift", "shift__zone", "attendance")
        .filter(
            volunteer=profile,
            status__in=[Signup.Status.CONFIRMED, Signup.Status.PENDING],
        )
        .order_by("shift__start_time")
    )

    return render(
        request,
        "planner/dashboard.html",
        {
            "active_nav": "volunteer_portal",
            "dashboard_data": payload,
            "zones": zones,
            "events": events,
            "role_choices": _known_role_options(),
            "status_choices": Shift.Status.choices,
            "my_active_signups": my_active_signups,
            "approved_role_labels": profile.approved_roles_display(),
        },
    )


@login_required
@require_GET
def my_schedule_view(request):
    profile = get_volunteer_profile(request.user)
    signups = list(
        Signup.objects.select_related("shift", "shift__event", "shift__zone", "attendance")
        .filter(volunteer=profile)
        .order_by("-shift__start_time", "-created_at")
    )
    active_signups = [s for s in signups if s.status in {Signup.Status.CONFIRMED, Signup.Status.PENDING}]
    history_signups = [s for s in signups if s.status in {Signup.Status.WITHDRAWN, Signup.Status.REJECTED}]

    return render(
        request,
        "planner/my_schedule.html",
        {
            "active_nav": "schedule",
            "active_signups": active_signups,
            "history_signups": history_signups,
            "approved_role_labels": profile.approved_roles_display(),
        },
    )


@login_required
@require_GET
def zone_control_view(request):
    """Dedicated Zone Lead operations webpage scoped strictly to manageable zones."""
    profile = get_volunteer_profile(request.user)
    if not is_coordinator(profile):
        record_rejected_action(
            actor_profile=profile,
            action="UNAUTHORIZED_PAGE_ACCESS",
            target_type="Page",
            target_id="/zone-control/",
            reason="Volunteer attempted direct access to Zone Lead control page.",
        )
        raise PermissionDenied("Zone Lead, Organizer, or Administrator access is required.")

    allowed_zone_ids = manageable_zone_ids(profile)
    manageable_zones = Zone.objects.filter(id__in=allowed_zone_ids, is_active=True)
    zone_filter = (request.GET.get("zone") or "").strip()

    zone_qs_ids = allowed_zone_ids
    if zone_filter:
        selected_zone = manageable_zones.filter(code=zone_filter).first()
        if selected_zone:
            zone_qs_ids = [selected_zone.id]

    zone_shifts = list(
        Shift.objects.select_related("event", "zone")
        .filter(zone_id__in=zone_qs_ids)
        .annotate(
            confirmed_cnt=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED), distinct=True),
            pending_cnt=Count("signups", filter=Q(signups__status=Signup.Status.PENDING), distinct=True),
        )
        .order_by("start_time", "code")
    )
    pending_signups = list(
        Signup.objects.select_related("shift", "shift__zone", "volunteer")
        .filter(shift__zone_id__in=zone_qs_ids, status=Signup.Status.PENDING)
        .order_by("created_at")
    )
    confirmed_signups = list(
        Signup.objects.select_related("shift", "shift__zone", "volunteer", "attendance")
        .filter(
            shift__zone_id__in=zone_qs_ids,
            status=Signup.Status.CONFIRMED,
            shift__status=Shift.Status.PUBLISHED,
        )
        .order_by("shift__start_time", "volunteer__volunteer_code")
    )
    zone_notices = list(
        Announcement.objects.select_related("zone", "shift__zone")
        .filter(Q(zone_id__in=zone_qs_ids) | Q(zone__isnull=True), is_active=True)[:8]
    )
    for notice in zone_notices:
        notice.can_delete = can_delete_announcement(profile, notice)
    total_zone_vacancies = sum(max(0, s.capacity - int(s.confirmed_cnt or 0)) for s in zone_shifts if s.status == Shift.Status.PUBLISHED)

    return render(
        request,
        "planner/zone_control.html",
        {
            "active_nav": "zone_control",
            "manageable_zones": manageable_zones,
            "selected_zone_code": zone_filter,
            "events": Event.objects.exclude(status=Event.Status.CANCELLED),
            "zone_shifts": zone_shifts,
            "pending_signups": pending_signups,
            "confirmed_signups": confirmed_signups,
            "zone_notices": zone_notices,
            "total_zone_vacancies": total_zone_vacancies,
            "volunteers": Volunteer.objects.filter(is_active_member=True),
            "managed_volunteers": Volunteer.objects.filter(role=PortalRole.VOLUNTEER, is_active_member=True),
            "role_choices": _known_role_options(),
            "shift_status_choices": Shift.Status.choices,
            "severity_choices": Announcement.Severity.choices,
        },
    )


@login_required
@require_GET
def organizer_console_view(request):
    """Dedicated Organizer control webpage for events, zones, shifts, custom roles, and exports."""
    profile = get_volunteer_profile(request.user)
    if not is_organizer_or_admin(profile):
        record_rejected_action(
            actor_profile=profile,
            action="UNAUTHORIZED_PAGE_ACCESS",
            target_type="Page",
            target_id="/organizer/",
            reason="Non-organizer attempted direct access to Organizer Hub.",
        )
        raise PermissionDenied("Organizer or Administrator privileges are required.")

    zones = list(Zone.objects.annotate(shift_count=Count("shifts")).order_by("code"))
    active_zones = [z for z in zones if z.is_active]
    events = list(Event.objects.annotate(shift_count=Count("shifts")).order_by("event_date", "code"))
    shifts = list(
        Shift.objects.select_related("event", "zone")
        .annotate(
            confirmed_cnt=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED), distinct=True),
            pending_cnt=Count("signups", filter=Q(signups__status=Signup.Status.PENDING), distinct=True),
        )
        .order_by("start_time", "code")
    )
    pending_signups = list(
        Signup.objects.select_related("shift", "shift__zone", "volunteer")
        .filter(status=Signup.Status.PENDING)
        .order_by("created_at")
    )
    volunteers = list(Volunteer.objects.prefetch_related("assigned_zones").filter(is_active_member=True))
    announcements = list(Announcement.objects.select_related("zone", "shift__zone").filter(is_active=True)[:8])
    for notice in announcements:
        notice.can_delete = can_delete_announcement(profile, notice)
    total_vacancies = sum(max(0, s.capacity - int(s.confirmed_cnt or 0)) for s in shifts if s.status == Shift.Status.PUBLISHED)

    return render(
        request,
        "planner/organizer_console.html",
        {
            "active_nav": "organizer",
            "zones": zones,
            "active_zones": active_zones,
            "events": events,
            "shifts": shifts,
            "pending_signups": pending_signups,
            "volunteers": volunteers,
            "team_members": [v for v in volunteers if v.role in {PortalRole.ZONE_LEAD, PortalRole.VOLUNTEER}],
            "team_portal_choices": [
                (PortalRole.VOLUNTEER, "Volunteer"),
                (PortalRole.ZONE_LEAD, "Team Leader (Zone Lead)"),
            ],
            "announcements": announcements,
            "total_vacancies": total_vacancies,
            "role_choices": _known_role_options(),
            "event_status_choices": Event.Status.choices,
            "shift_status_choices": Shift.Status.choices,
            "severity_choices": Announcement.Severity.choices,
        },
    )


@login_required
@require_GET
def admin_console_view(request):
    """Dedicated Administrator governance webpage for credentials, roles, zones, and security."""
    profile = get_volunteer_profile(request.user)
    if not is_admin(profile):
        record_rejected_action(
            actor_profile=profile,
            action="UNAUTHORIZED_PAGE_ACCESS",
            target_type="Page",
            target_id="/admin-console/",
            reason="Non-administrator attempted direct access to Admin Console.",
        )
        raise PermissionDenied("Administrator privileges are required.")

    accounts = list(Volunteer.objects.select_related("user").prefetch_related("assigned_zones").all())
    zones = list(Zone.objects.annotate(shift_count=Count("shifts")).order_by("code"))
    events = list(Event.objects.annotate(shift_count=Count("shifts")).order_by("event_date", "code"))
    rejected_logs = list(AuditLog.objects.filter(result=AuditLog.Result.REJECTED)[:20])
    recent_logs = list(AuditLog.objects.all()[:20])
    announcements = list(Announcement.objects.select_related("zone", "shift__zone").filter(is_active=True)[:10])
    for notice in announcements:
        notice.can_delete = can_delete_announcement(profile, notice)

    return render(
        request,
        "planner/admin_console.html",
        {
            "active_nav": "admin_console",
            "accounts": accounts,
            "zones": zones,
            "active_zones": [z for z in zones if z.is_active],
            "events": events,
            "announcements": announcements,
            "rejected_logs": rejected_logs,
            "recent_logs": recent_logs,
            "role_choices": _known_role_options(),
            "portal_role_choices": PortalRole.choices,
            "event_status_choices": Event.Status.choices,
            "severity_choices": Announcement.Severity.choices,
            "stats": {
                "total_accounts": len(accounts),
                "active_accounts": sum(1 for a in accounts if a.is_active_member),
                "total_zones": len(zones),
                "total_events": len(events),
                "rejected_events": AuditLog.objects.filter(result=AuditLog.Result.REJECTED).count(),
            },
        },
    )


@login_required
@require_GET
def operations_view(request):
    """Backward-compatible operations entrypoint redirecting coordinators to their control page."""
    profile = get_volunteer_profile(request.user)
    if not is_coordinator(profile):
        record_rejected_action(
            actor_profile=profile,
            action="UNAUTHORIZED_PAGE_ACCESS",
            target_type="Page",
            target_id="/operations/",
            reason="Volunteer attempted direct access to coordinator operations console.",
        )
        raise PermissionDenied("Coordinator privileges (Zone Lead, Organizer, or Admin) are required.")
    return redirect(_role_home_url_name(profile))


@login_required
@require_GET
def shift_detail_view(request, code: str):
    profile = get_volunteer_profile(request.user)
    shift = get_object_or_404(
        Shift.objects.select_related("event", "zone", "created_by"),
        code=code,
    )
    if shift.status == Shift.Status.DRAFT and not is_coordinator(profile):
        raise PermissionDenied("Draft shifts are only visible to coordinators.")

    can_manage = can_manage_zone(profile, shift.zone)
    signups_qs = shift.signups.select_related("volunteer", "attendance").order_by("status", "created_at")
    my_signup = signups_qs.filter(
        volunteer=profile,
        status__in=[Signup.Status.CONFIRMED, Signup.Status.PENDING],
    ).first()

    clashing_signup = None
    if not my_signup:
        clashing_signup = (
            Signup.objects.select_related("shift")
            .filter(
                volunteer=profile,
                status__in=[Signup.Status.CONFIRMED, Signup.Status.PENDING],
                shift__status__in=[Shift.Status.PUBLISHED, Shift.Status.DRAFT],
                shift__start_time__lt=shift.end_time,
                shift__end_time__gt=shift.start_time,
            )
            .exclude(shift=shift)
            .first()
        )

    shift_audit = AuditLog.objects.filter(
        Q(target_type="Shift", target_id=shift.code)
        | Q(target_type="Signup", target_id__in=list(signups_qs.values_list("code", flat=True)))
    )[:20]

    volunteers = Volunteer.objects.filter(is_active_member=True) if can_manage else []

    return render(
        request,
        "planner/shift_detail.html",
        {
            "active_nav": "volunteer_portal",
            "shift": shift,
            "can_manage": can_manage,
            "my_signup": my_signup,
            "clashing_signup": clashing_signup,
            "role_eligible": (not shift.requires_role_approval) or profile.has_approved_shift_role(shift.required_role),
            "confirmed_roster": [s for s in signups_qs if s.status == Signup.Status.CONFIRMED],
            "pending_roster": [s for s in signups_qs if s.status == Signup.Status.PENDING],
            "shift_audit": shift_audit,
            "volunteers": volunteers,
            "role_choices": _known_role_options(),
            "shift_status_choices": Shift.Status.choices,
        },
    )


@login_required
@require_GET
def audit_log_view(request):
    profile = get_volunteer_profile(request.user)
    result_filter = (request.GET.get("result") or "").strip()
    action_filter = (request.GET.get("action") or "").strip()
    q = (request.GET.get("q") or "").strip()

    logs = AuditLog.objects.all()
    if not is_coordinator(profile):
        logs = logs.filter(
            Q(actor=request.user)
            | Q(target_type__in=["Shift", "Announcement", "Event"], result=AuditLog.Result.ACCEPTED)
        )

    if result_filter in {AuditLog.Result.ACCEPTED, AuditLog.Result.REJECTED}:
        logs = logs.filter(result=result_filter)
    if action_filter:
        logs = logs.filter(action=action_filter)
    if q:
        logs = logs.filter(
            Q(code__icontains=q)
            | Q(target_id__icontains=q)
            | Q(actor_username__icontains=q)
            | Q(reason__icontains=q)
            | Q(action__icontains=q)
        )

    distinct_actions = sorted(set(AuditLog.objects.values_list("action", flat=True)))

    return render(
        request,
        "planner/audit_log.html",
        {
            "active_nav": "audit",
            "logs": logs[:100],
            "distinct_actions": distinct_actions,
            "filters": {
                "result": result_filter,
                "action": action_filter,
                "q": q,
            },
        },
    )


@api_login_required
@require_GET
def api_live_state(request):
    profile = get_volunteer_profile(request.user)
    data = _build_filtered_dashboard_data(request, profile)
    return JsonResponse({"ok": True, **data})


@api_login_required
@require_POST
def api_create_zone(request):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        status_code, data = create_zone(
            profile,
            code=payload.get("code", ""),
            name=payload.get("name", ""),
            description=payload.get("description", ""),
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_update_zone(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        status_code, data = update_zone(
            profile,
            code,
            name=payload.get("name"),
            description=payload.get("description"),
            is_active=_parse_bool(payload["is_active"]) if "is_active" in payload else None,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_create_event(request):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        parsed_date = parse_date(str(payload.get("event_date") or ""))
        if not parsed_date:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Please provide a valid event date (YYYY-MM-DD).",
                target_type="Event",
                target_id="NEW",
                action="EVENT_CREATE_INVALID",
            )
        status_code, data = create_event(
            profile,
            title=payload.get("title", ""),
            event_date=parsed_date,
            summary=payload.get("summary", ""),
            status=payload.get("status", Event.Status.ACTIVE),
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_update_event(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        parsed_date = None
        if payload.get("event_date"):
            parsed_date = parse_date(str(payload.get("event_date")))
            if not parsed_date:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Please provide a valid event date (YYYY-MM-DD).",
                    target_type="Event",
                    target_id=code,
                    action="EVENT_UPDATE_INVALID",
                )
        status_code, data = update_event(
            profile,
            code,
            title=payload.get("title"),
            event_date=parsed_date,
            summary=payload.get("summary"),
            status=payload.get("status") or None,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_create_shift(request):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        try:
            event_id = int(payload.get("event_id"))
            zone_id = int(payload.get("zone_id"))
            capacity = int(payload.get("capacity"))
        except (TypeError, ValueError) as exc:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Event, zone, and numeric capacity are required.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            ) from exc

        start_dt = _parse_dt(payload.get("start_time"))
        end_dt = _parse_dt(payload.get("end_time"))
        status_code, data = create_shift(
            profile,
            event_id=event_id,
            zone_id=zone_id,
            title=payload.get("title", ""),
            required_role=payload.get("required_role", ShiftRoleType.GENERAL_SUPPORT.label),
            requires_role_approval=_parse_bool(payload.get("requires_role_approval"), default=True),
            requires_signup_approval=_parse_bool(payload.get("requires_signup_approval"), default=False),
            start_time=start_dt,
            end_time=end_dt,
            capacity=capacity,
            notes=payload.get("notes", ""),
            status=payload.get("status", Shift.Status.PUBLISHED),
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_update_shift(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        capacity = payload.get("capacity")
        if capacity is not None and capacity != "":
            try:
                capacity = int(capacity)
            except (TypeError, ValueError) as exc:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Capacity must be a valid integer.",
                    target_type="Shift",
                    target_id=code,
                    action="SHIFT_UPDATE_INVALID",
                ) from exc
        else:
            capacity = None

        expected_version = payload.get("expected_version")
        if expected_version is not None and expected_version != "":
            try:
                expected_version = int(expected_version)
            except (TypeError, ValueError) as exc:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Invalid version lock token.",
                    target_type="Shift",
                    target_id=code,
                    action="SHIFT_UPDATE_INVALID",
                ) from exc
        else:
            expected_version = None

        start_dt = _parse_dt(payload.get("start_time")) if payload.get("start_time") else None
        end_dt = _parse_dt(payload.get("end_time")) if payload.get("end_time") else None

        status_code, data = update_shift(
            profile,
            code,
            title=payload.get("title"),
            required_role=payload.get("required_role"),
            capacity=capacity,
            status=payload.get("status") or None,
            start_time=start_dt,
            end_time=end_dt,
            requires_role_approval=(
                _parse_bool(payload["requires_role_approval"])
                if "requires_role_approval" in payload
                else None
            ),
            requires_signup_approval=(
                _parse_bool(payload["requires_signup_approval"])
                if "requires_signup_approval" in payload
                else None
            ),
            notes=payload.get("notes"),
            expected_version=expected_version,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_create_signup(request):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        shift_code = (payload.get("shift_code") or "").strip()
        if not shift_code:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Shift code is required.",
                target_type="Shift",
                target_id="-",
                action="SIGNUP_INVALID",
            )
        status_code, data = create_signup(
            profile,
            shift_code=shift_code,
            target_volunteer_code=(payload.get("volunteer_code") or "").strip() or None,
            note=payload.get("note", ""),
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_review_signup(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        expected_version = payload.get("expected_version")
        if expected_version is not None and expected_version != "":
            expected_version = int(expected_version)
        else:
            expected_version = None

        status_code, data = review_signup(
            profile,
            code,
            decision=(payload.get("decision") or "").strip().lower(),
            note=payload.get("note", ""),
            expected_version=expected_version,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_withdraw_signup(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        status_code, data = withdraw_signup(
            profile,
            code,
            reason=payload.get("reason", ""),
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_mark_attendance(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        status_code, data = mark_attendance(
            profile,
            code,
            new_status=(payload.get("status") or "").strip(),
            remarks=payload.get("remarks", ""),
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_update_volunteer_roles(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        approved_roles = _combine_approved_roles(payload)

        zone_ids = payload.get("zone_ids")
        if isinstance(zone_ids, list):
            zone_ids = [int(z) for z in zone_ids if str(z).isdigit()]
        elif zone_ids is None and "zone_ids" not in payload:
            zone_ids = None

        status_code, data = update_volunteer_roles(
            profile,
            code,
            is_role_approved=_parse_bool(payload.get("is_role_approved"), default=False),
            approved_roles=approved_roles,
            portal_role=payload.get("portal_role") or None,
            zone_ids=zone_ids,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_admin_create_user(request):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        approved_roles = _combine_approved_roles(payload)
        zone_ids = payload.get("zone_ids")
        if isinstance(zone_ids, list):
            zone_ids = [int(z) for z in zone_ids if str(z).isdigit()]
        else:
            zone_ids = []

        status_code, data = admin_create_user(
            profile,
            username=payload.get("username", ""),
            password=payload.get("password", ""),
            display_name=payload.get("display_name", ""),
            portal_role=payload.get("portal_role", PortalRole.VOLUNTEER),
            is_role_approved=_parse_bool(payload.get("is_role_approved"), default=True),
            approved_roles=approved_roles,
            zone_ids=zone_ids,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_admin_update_user(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        approved_roles = _combine_approved_roles(payload) if ("approved_roles" in payload or "custom_roles" in payload) else None
        zone_ids = payload.get("zone_ids")
        if isinstance(zone_ids, list):
            zone_ids = [int(z) for z in zone_ids if str(z).isdigit()]
        elif "zone_ids" not in payload:
            zone_ids = None
        else:
            zone_ids = []

        status_code, data = admin_update_user(
            profile,
            code,
            display_name=payload.get("display_name"),
            portal_role=payload.get("portal_role") or None,
            is_active_member=(
                _parse_bool(payload["is_active_member"])
                if "is_active_member" in payload
                else None
            ),
            new_password=(payload.get("new_password") or "").strip() or None,
            is_role_approved=(
                _parse_bool(payload["is_role_approved"])
                if "is_role_approved" in payload
                else None
            ),
            approved_roles=approved_roles,
            zone_ids=zone_ids,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_admin_delete_user(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        status_code, data = admin_delete_user(
            profile,
            code,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_create_announcement(request):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        event_id = int(payload["event_id"]) if payload.get("event_id") else None
        zone_id = int(payload["zone_id"]) if payload.get("zone_id") else None
        shift_id = int(payload["shift_id"]) if payload.get("shift_id") else None
        status_code, data = create_announcement(
            profile,
            title=payload.get("title", ""),
            message=payload.get("message", ""),
            severity=payload.get("severity", Announcement.Severity.INFO),
            event_id=event_id,
            zone_id=zone_id,
            shift_id=shift_id,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


@api_login_required
@require_POST
def api_delete_announcement(request, code: str):
    profile = get_volunteer_profile(request.user)
    try:
        payload = _parse_payload(request)
        status_code, data = delete_announcement(
            profile,
            code,
            idempotency_key=_idempotency_key(request, payload),
        )
        return JsonResponse(data, status=status_code)
    except ServiceError as err:
        return _service_error_response(err)


def _safe_csv_cell(value) -> str:
    text = str(value or "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


@login_required
@require_GET
def export_roster_csv(request):
    """Protected CSV export restricted to coordinators within their authorized zones."""
    profile = get_volunteer_profile(request.user)
    if not can_export_roster(profile):
        record_rejected_action(
            actor_profile=profile,
            action="UNAUTHORIZED_EXPORT",
            target_type="Export",
            target_id="roster.csv",
            reason="Volunteer attempted unauthorized roster CSV export.",
        )
        raise PermissionDenied("Only coordinators can export shift rosters.")

    allowed_zone_ids = manageable_zone_ids(profile)
    signups = (
        Signup.objects.select_related("shift", "shift__zone", "shift__event", "volunteer", "attendance")
        .filter(shift__zone_id__in=allowed_zone_ids)
        .order_by("shift__start_time", "shift__code", "code")
    )

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="volunteerconnect_roster.csv"'
    response["X-Content-Type-Options"] = "nosniff"

    writer = csv.writer(response)
    writer.writerow(
        [
            "Signup Code",
            "Shift Code",
            "Shift Title",
            "Event",
            "Zone",
            "Volunteer ID",
            "Display Name",
            "Signup Status",
            "Attendance Status",
            "Start Time",
            "End Time",
        ]
    )
    for s in signups:
        att_status = s.attendance.get_status_display() if hasattr(s, "attendance") else "-"
        writer.writerow(
            [
                _safe_csv_cell(s.code),
                _safe_csv_cell(s.shift.code),
                _safe_csv_cell(s.shift.title),
                _safe_csv_cell(s.shift.event.code),
                _safe_csv_cell(s.shift.zone.code),
                _safe_csv_cell(s.volunteer.volunteer_code),
                _safe_csv_cell(s.volunteer.display_name),
                _safe_csv_cell(s.get_status_display()),
                _safe_csv_cell(att_status),
                timezone.localtime(s.shift.start_time).strftime("%Y-%m-%d %H:%M"),
                timezone.localtime(s.shift.end_time).strftime("%Y-%m-%d %H:%M"),
            ]
        )
    return response


@never_cache
@require_GET
def api_csrf_token(request):
    """Return a fresh masked CSRF token synced with the active session cookie."""
    return JsonResponse({"ok": True, "csrfToken": get_token(request)})


def csrf_failure_view(request, reason=""):
    """Serve clean JSON or themed HTML when a stale tab submits an outdated CSRF token."""
    accept = request.headers.get("Accept", "")
    if request.path.startswith("/api/") or "application/json" in accept:
        return JsonResponse(
            {
                "ok": False,
                "error": "CSRF_FAILED",
                "message": "Security token refreshed or expired. Please try again.",
            },
            status=403,
        )
    return render(
        request,
        "errors/403_csrf.html",
        {"reason": reason},
        status=403,
    )


def error_403(request, exception=None):
    return render(request, "errors/403.html", status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
