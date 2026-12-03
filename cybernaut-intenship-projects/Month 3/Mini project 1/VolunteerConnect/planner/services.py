"""Domain services enforcing atomic consistency, concurrency locks, idempotency, and audit history."""
import hashlib
import json
import logging
import re
import time
from typing import Callable

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import (
    Announcement,
    Attendance,
    AuditLog,
    Event,
    IdempotencyRecord,
    LiveSyncState,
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
    can_approve_roles,
    can_change_portal_role,
    can_create_event,
    can_delete_announcement,
    can_manage_team_leaders,
    can_manage_users,
    can_manage_zone,
    can_manage_zones,
    is_admin,
    is_coordinator,
)

User = get_user_model()

logger = logging.getLogger("planner")


class ServiceError(Exception):
    """Structured domain or authorization failure."""

    def __init__(
        self,
        status_code: int,
        error_code: str,
        message: str,
        *,
        target_type: str = "System",
        target_id: str = "-",
        action: str = "ACTION_REJECTED",
        old_state: dict | None = None,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        self.target_type = target_type
        self.target_id = target_id
        self.action = action
        self.old_state = old_state or {}
        self.details = details or {}


def _run_locked_tx(fn: Callable):
    """Execute a write callback inside an atomic transaction with SQLite lock retry."""
    max_attempts = 6
    for attempt in range(max_attempts):
        try:
            with transaction.atomic():
                return fn()
        except OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt < max_attempts - 1:
                time.sleep(0.025 * (attempt + 1))
                continue
            raise


def _bump_sync_state(summary: str) -> LiveSyncState:
    """Increment the global monotonic live sync revision cursor."""
    state, created = LiveSyncState.objects.get_or_create(
        id=1,
        defaults={"revision": 1, "last_event_summary": summary[:255]},
    )
    if not created:
        LiveSyncState.objects.filter(id=1).update(
            revision=F("revision") + 1,
            last_event_summary=summary[:255],
            updated_at=timezone.now(),
        )
        state.refresh_from_db()
    return state


def get_live_sync_state() -> LiveSyncState:
    """Return current live sync cursor safely."""
    state, _ = LiveSyncState.objects.get_or_create(
        id=1,
        defaults={"revision": 1, "last_event_summary": "Portal ready"},
    )
    return state


def _write_audit(
    *,
    actor_profile: Volunteer | None,
    actor_user=None,
    action: str,
    target_type: str,
    target_id: str,
    result: str,
    old_state: dict | None = None,
    new_state: dict | None = None,
    reason: str = "",
    idempotency_key: str = "",
) -> AuditLog:
    user = actor_profile.user if actor_profile else actor_user
    username = user.username if user else "system"
    role = actor_profile.role if actor_profile else "system"
    return AuditLog.objects.create(
        actor=user,
        actor_username=username,
        actor_role=role,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        old_state=old_state or {},
        new_state=new_state or {},
        result=result,
        reason=reason[:300],
        idempotency_key=(idempotency_key or "")[:80],
    )


def record_rejected_action(
    *,
    actor_profile: Volunteer | None,
    actor_user=None,
    action: str,
    target_type: str,
    target_id: str,
    old_state: dict | None = None,
    reason: str = "",
    idempotency_key: str = "",
) -> None:
    """Persist a rejected audit entry outside any rolled-back transaction."""
    try:
        _run_locked_tx(
            lambda: _write_audit(
                actor_profile=actor_profile,
                actor_user=actor_user,
                action=action,
                target_type=target_type,
                target_id=target_id,
                result=AuditLog.Result.REJECTED,
                old_state=old_state,
                new_state={},
                reason=reason,
                idempotency_key=idempotency_key,
            )
        )
        logger.warning(
            "Rejected action=%s target=%s:%s actor=%s reason=%s",
            action,
            target_type,
            target_id,
            actor_profile.volunteer_code if actor_profile else (actor_user.username if actor_user else "anon"),
            reason,
        )
    except Exception:
        logger.exception("Failed to write rejected audit entry")


def _payload_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _execute_idempotent(
    *,
    actor_profile: Volunteer,
    endpoint: str,
    idempotency_key: str,
    payload: dict,
    action_fn: Callable[[], tuple[int, dict]],
) -> tuple[int, dict]:
    """Run a locked mutation with optional idempotency replay and conflict protection."""
    clean_key = (idempotency_key or "").strip()[:80]
    p_hash = _payload_hash(payload)

    def _wrapped():
        if clean_key:
            existing = IdempotencyRecord.objects.filter(
                key=clean_key,
                actor=actor_profile.user,
                endpoint=endpoint,
            ).first()
            if existing:
                if existing.payload_hash != p_hash:
                    raise ServiceError(
                        409,
                        "IDEMPOTENCY_CONFLICT",
                        "Idempotency key reused with a different request payload.",
                        target_type="Idempotency",
                        target_id=clean_key,
                        action="IDEMPOTENCY_CONFLICT",
                    )
                replay_payload = dict(existing.response_data)
                replay_payload["idempotent_replay"] = True
                return existing.status_code, replay_payload

        status_code, response_data = action_fn()
        if clean_key:
            IdempotencyRecord.objects.create(
                key=clean_key,
                actor=actor_profile.user,
                endpoint=endpoint,
                payload_hash=p_hash,
                status_code=status_code,
                response_data=response_data,
            )
        return status_code, response_data

    try:
        return _run_locked_tx(_wrapped)
    except ServiceError as err:
        record_rejected_action(
            actor_profile=actor_profile,
            action=err.action,
            target_type=err.target_type,
            target_id=err.target_id,
            old_state=err.old_state,
            reason=err.message,
            idempotency_key=clean_key,
        )
        raise


def _clean_role_name(raw: str | None) -> str:
    """Validate and normalize a built-in or manually typed role name."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 64:
        raise ServiceError(
            400,
            "VALIDATION_ERROR",
            "Role name must be between 2 and 64 characters.",
            target_type="Role",
            target_id=cleaned or "-",
            action="ROLE_VALIDATION_ERROR",
        )
    return canonical_role_label(cleaned)


def _clean_role_list(raw_items: list[str] | str | None) -> list[str]:
    """Normalize a list or comma-separated string of shift roles."""
    if raw_items is None:
        return []
    if isinstance(raw_items, str):
        items = [part.strip() for part in raw_items.split(",") if part.strip()]
    else:
        items = [str(part).strip() for part in raw_items if str(part).strip()]
    result = []
    seen_norms = set()
    for item in items:
        label = _clean_role_name(item)
        norm = normalize_role_key(label)
        if norm not in seen_norms:
            seen_norms.add(norm)
            result.append(label)
    return result


def _shift_snapshot(shift: Shift) -> dict:
    confirmed = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
    pending = shift.signups.filter(status=Signup.Status.PENDING).count()
    return {
        "code": shift.code,
        "title": shift.title,
        "zone": shift.zone.code,
        "required_role": shift.required_role,
        "capacity": shift.capacity,
        "confirmed": confirmed,
        "pending": pending,
        "vacancies": max(0, shift.capacity - confirmed),
        "status": shift.status,
        "start_time": shift.start_time.isoformat(),
        "end_time": shift.end_time.isoformat(),
        "version": shift.version,
    }


def _signup_snapshot(signup: Signup) -> dict:
    return {
        "code": signup.code,
        "shift": signup.shift.code,
        "volunteer": signup.volunteer.volunteer_code,
        "status": signup.status,
        "version": signup.version,
    }


def _find_overlapping_signup(
    volunteer: Volunteer,
    start_time,
    end_time,
    *,
    exclude_shift_id: int | None = None,
    statuses: tuple[str, ...] = (Signup.Status.CONFIRMED, Signup.Status.PENDING),
) -> Signup | None:
    qs = Signup.objects.select_related("shift", "shift__zone").filter(
        volunteer=volunteer,
        status__in=statuses,
        shift__status__in=[Shift.Status.PUBLISHED, Shift.Status.DRAFT],
        shift__start_time__lt=end_time,
        shift__end_time__gt=start_time,
    )
    if exclude_shift_id is not None:
        qs = qs.exclude(shift_id=exclude_shift_id)
    return qs.first()


def create_event(
    actor_profile: Volunteer,
    *,
    title: str,
    event_date,
    summary: str = "",
    status: str = Event.Status.ACTIVE,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "title": title,
        "event_date": str(event_date),
        "summary": summary,
        "status": status,
    }

    def _op():
        if not can_create_event(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Organizers and Administrators can create events.",
                target_type="Event",
                target_id="NEW",
                action="UNAUTHORIZED_EVENT_CREATE",
            )
        clean_title = (title or "").strip()
        if not clean_title:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Event title is required.",
                target_type="Event",
                target_id="NEW",
                action="EVENT_CREATE_INVALID",
            )
        if status not in Event.Status.values:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid event status.",
                target_type="Event",
                target_id="NEW",
                action="EVENT_CREATE_INVALID",
            )

        event = Event.objects.create(
            title=clean_title,
            event_date=event_date,
            summary=(summary or "").strip(),
            status=status,
            created_by=actor_profile.user,
        )
        new_state = {
            "code": event.code,
            "title": event.title,
            "event_date": event.event_date.isoformat(),
            "status": event.status,
        }
        _write_audit(
            actor_profile=actor_profile,
            action="EVENT_CREATED",
            target_type="Event",
            target_id=event.code,
            result=AuditLog.Result.ACCEPTED,
            old_state={},
            new_state=new_state,
            reason=f"Created event {event.title}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Event {event.code} created: {event.title}")
        return 201, {"ok": True, "event": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint="create_event",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def create_shift(
    actor_profile: Volunteer,
    *,
    event_id: int,
    zone_id: int,
    title: str,
    required_role: str,
    requires_role_approval: bool,
    requires_signup_approval: bool,
    start_time,
    end_time,
    capacity: int,
    notes: str = "",
    status: str = Shift.Status.PUBLISHED,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "event_id": event_id,
        "zone_id": zone_id,
        "title": title,
        "required_role": required_role,
        "requires_role_approval": requires_role_approval,
        "requires_signup_approval": requires_signup_approval,
        "start_time": start_time.isoformat() if start_time else None,
        "end_time": end_time.isoformat() if end_time else None,
        "capacity": capacity,
        "status": status,
    }

    def _op():
        zone = Zone.objects.filter(id=zone_id, is_active=True).first()
        if not zone:
            raise ServiceError(
                404,
                "NOT_FOUND",
                "Selected zone was not found.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            )
        if not can_manage_zone(actor_profile, zone):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                f"You are not authorized to publish shifts in {zone.code} ({zone.name}).",
                target_type="Zone",
                target_id=zone.code,
                action="UNAUTHORIZED_SHIFT_CREATE",
            )
        event = Event.objects.filter(id=event_id).first()
        if not event:
            raise ServiceError(
                404,
                "NOT_FOUND",
                "Selected event was not found.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            )
        clean_title = (title or "").strip()
        if not clean_title:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Shift title is required.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            )
        clean_role = _clean_role_name(required_role)
        if status not in Shift.Status.values:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid shift status.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            )
        if capacity is None or int(capacity) < 1:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Shift capacity must be at least 1.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            )
        if not start_time or not end_time or end_time <= start_time:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Shift end time must be strictly after start time.",
                target_type="Shift",
                target_id="NEW",
                action="SHIFT_CREATE_INVALID",
            )

        shift = Shift.objects.create(
            event=event,
            zone=zone,
            title=clean_title,
            required_role=clean_role,
            requires_role_approval=bool(requires_role_approval),
            requires_signup_approval=bool(requires_signup_approval),
            start_time=start_time,
            end_time=end_time,
            capacity=int(capacity),
            status=status,
            notes=(notes or "").strip(),
            created_by=actor_profile.user,
        )
        snapshot = _shift_snapshot(shift)
        _write_audit(
            actor_profile=actor_profile,
            action="SHIFT_CREATED",
            target_type="Shift",
            target_id=shift.code,
            result=AuditLog.Result.ACCEPTED,
            old_state={},
            new_state=snapshot,
            reason=f"Published shift {shift.code} ({shift.title}) in {zone.code}",
            idempotency_key=idempotency_key,
        )
        if shift.status == Shift.Status.PUBLISHED:
            Announcement.objects.create(
                title=f"New Shift Published: {shift.code} · {shift.title}",
                message=(
                    f"{shift.capacity} seats open in {zone.name} "
                    f"({timezone.localtime(shift.start_time).strftime('%d %b %H:%M')} - "
                    f"{timezone.localtime(shift.end_time).strftime('%H:%M')})."
                ),
                severity=Announcement.Severity.INFO,
                event=event,
                zone=zone,
                shift=shift,
                created_by=actor_profile.user,
            )
        sync = _bump_sync_state(f"Shift {shift.code} published ({shift.capacity} seats)")
        return 201, {"ok": True, "shift": snapshot, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint="create_shift",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def update_shift(
    actor_profile: Volunteer,
    shift_code: str,
    *,
    title: str | None = None,
    required_role: str | None = None,
    capacity: int | None = None,
    status: str | None = None,
    start_time=None,
    end_time=None,
    requires_role_approval: bool | None = None,
    requires_signup_approval: bool | None = None,
    notes: str | None = None,
    expected_version: int | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "shift_code": shift_code,
        "title": title,
        "required_role": required_role,
        "capacity": capacity,
        "status": status,
        "start_time": start_time.isoformat() if start_time else None,
        "end_time": end_time.isoformat() if end_time else None,
        "requires_role_approval": requires_role_approval,
        "requires_signup_approval": requires_signup_approval,
        "notes": notes,
        "expected_version": expected_version,
    }

    def _op():
        shift = (
            Shift.objects.select_for_update()
            .select_related("event", "zone")
            .filter(code=shift_code)
            .first()
        )
        if not shift:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Shift {shift_code} was not found.",
                target_type="Shift",
                target_id=shift_code,
                action="SHIFT_UPDATE_NOT_FOUND",
            )
        old_state = _shift_snapshot(shift)

        if not can_manage_zone(actor_profile, shift.zone):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                f"You do not have permission to update shift {shift.code} in {shift.zone.code}.",
                target_type="Shift",
                target_id=shift.code,
                action="UNAUTHORIZED_SHIFT_UPDATE",
                old_state=old_state,
            )

        if expected_version is not None and int(expected_version) != shift.version:
            raise ServiceError(
                409,
                "CONFLICT_STALE_VERSION",
                f"Shift {shift.code} was modified by another user (current v{shift.version}). Refresh and retry.",
                target_type="Shift",
                target_id=shift.code,
                action="SHIFT_UPDATE_STALE_VERSION",
                old_state=old_state,
                details={"current_version": shift.version},
            )

        confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
        new_capacity = int(capacity) if capacity is not None else shift.capacity
        if new_capacity < 1:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Shift capacity must be at least 1.",
                target_type="Shift",
                target_id=shift.code,
                action="SHIFT_UPDATE_INVALID",
                old_state=old_state,
            )
        if new_capacity < confirmed_count:
            raise ServiceError(
                409,
                "CAPACITY_BELOW_CONFIRMED",
                (
                    f"Cannot reduce capacity to {new_capacity} while {confirmed_count} volunteers are confirmed. "
                    "Safe remediation: unassign or reassign excess volunteers first to protect commitments and audit history."
                ),
                target_type="Shift",
                target_id=shift.code,
                action="SHIFT_CAPACITY_REDUCTION_REJECTED",
                old_state=old_state,
                details={"confirmed_count": confirmed_count, "requested_capacity": new_capacity},
            )

        new_start = start_time if start_time is not None else shift.start_time
        new_end = end_time if end_time is not None else shift.end_time
        if new_end <= new_start:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Shift end time must be strictly after start time.",
                target_type="Shift",
                target_id=shift.code,
                action="SHIFT_UPDATE_INVALID",
                old_state=old_state,
            )

        new_status = status if status is not None else shift.status
        if new_status not in Shift.Status.values:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid shift status.",
                target_type="Shift",
                target_id=shift.code,
                action="SHIFT_UPDATE_INVALID",
                old_state=old_state,
            )

        time_changed = (new_start != shift.start_time) or (new_end != shift.end_time)
        if time_changed and new_status != Shift.Status.CANCELLED:
            active_signups = Signup.objects.select_related("volunteer").filter(
                shift=shift,
                status__in=[Signup.Status.CONFIRMED, Signup.Status.PENDING],
            )
            for s in active_signups:
                clash = _find_overlapping_signup(
                    s.volunteer,
                    new_start,
                    new_end,
                    exclude_shift_id=shift.id,
                )
                if clash:
                    raise ServiceError(
                        409,
                        "TIME_CHANGE_CONFLICT",
                        (
                            f"Cannot reschedule {shift.code}: {s.volunteer.display_name} "
                            f"({s.volunteer.volunteer_code}) would clash with {clash.shift.code}."
                        ),
                        target_type="Shift",
                        target_id=shift.code,
                        action="SHIFT_RESCHEDULE_OVERLAP_REJECTED",
                        old_state=old_state,
                        details={"volunteer": s.volunteer.volunteer_code, "clashing_shift": clash.shift.code},
                    )

        capacity_changed = new_capacity != shift.capacity
        status_changed = new_status != shift.status

        if title is not None:
            clean_title = title.strip()
            if not clean_title:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Shift title cannot be empty.",
                    target_type="Shift",
                    target_id=shift.code,
                    action="SHIFT_UPDATE_INVALID",
                    old_state=old_state,
                )
            shift.title = clean_title
        if required_role is not None and str(required_role).strip():
            shift.required_role = _clean_role_name(required_role)
        shift.capacity = new_capacity
        shift.status = new_status
        shift.start_time = new_start
        shift.end_time = new_end
        if requires_role_approval is not None:
            shift.requires_role_approval = bool(requires_role_approval)
        if requires_signup_approval is not None:
            shift.requires_signup_approval = bool(requires_signup_approval)
        if notes is not None:
            shift.notes = notes.strip()
        shift.version += 1
        shift.save()

        if status_changed and new_status == Shift.Status.CANCELLED:
            active = Signup.objects.filter(
                shift=shift,
                status__in=[Signup.Status.CONFIRMED, Signup.Status.PENDING],
            )
            for s in active:
                s.status = Signup.Status.WITHDRAWN
                s.decision_note = "Shift cancelled by coordinator"
                s.version += 1
                s.save()
                Attendance.objects.filter(signup=s).update(
                    status=Attendance.Status.CANCELLED,
                    remarks="Shift cancelled",
                )

        new_state = _shift_snapshot(shift)
        changes = []
        if capacity_changed:
            changes.append(f"capacity {old_state['capacity']} -> {new_capacity}")
        if time_changed:
            changes.append("schedule window updated")
        if status_changed:
            changes.append(f"status {old_state['status']} -> {new_status}")
        change_desc = ", ".join(changes) if changes else "shift details updated"

        _write_audit(
            actor_profile=actor_profile,
            action="CAPACITY_UPDATED" if capacity_changed and not time_changed and not status_changed else "SHIFT_UPDATED",
            target_type="Shift",
            target_id=shift.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"{shift.code}: {change_desc}",
            idempotency_key=idempotency_key,
        )

        if capacity_changed or time_changed or status_changed:
            severity = (
                Announcement.Severity.URGENT
                if new_status == Shift.Status.CANCELLED
                else Announcement.Severity.WARNING
            )
            Announcement.objects.create(
                title=f"Schedule Update: {shift.code} · {shift.title}",
                message=(
                    f"Shift {shift.code} ({shift.zone.name}) updated: {change_desc}. "
                    f"Live vacancies: {new_state['vacancies']} / {shift.capacity}."
                ),
                severity=severity,
                event=shift.event,
                zone=shift.zone,
                shift=shift,
                created_by=actor_profile.user,
            )

        sync = _bump_sync_state(f"Shift {shift.code} updated ({change_desc})")
        return 200, {"ok": True, "shift": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"update_shift:{shift_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def create_signup(
    actor_profile: Volunteer,
    *,
    shift_code: str,
    target_volunteer_code: str | None = None,
    note: str = "",
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "shift_code": shift_code,
        "target_volunteer_code": target_volunteer_code or actor_profile.volunteer_code,
        "note": note,
    }

    def _op():
        shift = (
            Shift.objects.select_for_update()
            .select_related("event", "zone")
            .filter(code=shift_code)
            .first()
        )
        if not shift:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Shift {shift_code} was not found.",
                target_type="Shift",
                target_id=shift_code,
                action="SIGNUP_NOT_FOUND",
            )

        is_self_action = not target_volunteer_code or target_volunteer_code == actor_profile.volunteer_code
        if is_self_action:
            target_volunteer = actor_profile
        else:
            if not can_manage_zone(actor_profile, shift.zone):
                raise ServiceError(
                    403,
                    "PERMISSION_DENIED",
                    f"You are not authorized to assign other volunteers to {shift.code}.",
                    target_type="Shift",
                    target_id=shift.code,
                    action="UNAUTHORIZED_ASSIGNMENT",
                    old_state=_shift_snapshot(shift),
                )
            target_volunteer = Volunteer.objects.filter(
                volunteer_code=target_volunteer_code,
                is_active_member=True,
            ).first()
            if not target_volunteer:
                raise ServiceError(
                    404,
                    "NOT_FOUND",
                    f"Volunteer {target_volunteer_code} was not found.",
                    target_type="Volunteer",
                    target_id=target_volunteer_code or "-",
                    action="ASSIGNMENT_TARGET_NOT_FOUND",
                )

        old_shift_state = _shift_snapshot(shift)

        if shift.status != Shift.Status.PUBLISHED or shift.event.status not in {
            Event.Status.PLANNED,
            Event.Status.ACTIVE,
        }:
            raise ServiceError(
                409,
                "SHIFT_NOT_OPEN",
                f"Shift {shift.code} is not currently open for signup (status: {shift.get_status_display()}).",
                target_type="Shift",
                target_id=shift.code,
                action="SIGNUP_REJECTED_CLOSED",
                old_state=old_shift_state,
            )

        if shift.requires_role_approval and not target_volunteer.has_approved_shift_role(shift.required_role):
            role_label = shift.get_required_role_display()
            raise ServiceError(
                403,
                "UNAPPROVED_ROLE",
                (
                    f"Role approval required: {target_volunteer.display_name} is not approved "
                    f"for '{role_label}'."
                ),
                target_type="Shift",
                target_id=shift.code,
                action="SIGNUP_REJECTED_UNAPPROVED_ROLE",
                old_state=old_shift_state,
                details={
                    "volunteer": target_volunteer.volunteer_code,
                    "required_role": shift.required_role,
                },
            )

        existing_active = Signup.objects.filter(
            shift=shift,
            volunteer=target_volunteer,
            status__in=[Signup.Status.PENDING, Signup.Status.CONFIRMED],
        ).first()
        if existing_active:
            raise ServiceError(
                409,
                "CONFLICT_DUPLICATE",
                f"{target_volunteer.display_name} already has an active signup ({existing_active.code}) for {shift.code}.",
                target_type="Shift",
                target_id=shift.code,
                action="SIGNUP_REJECTED_DUPLICATE",
                old_state=old_shift_state,
                details={"existing_signup": existing_active.code},
            )

        clash = _find_overlapping_signup(
            target_volunteer,
            shift.start_time,
            shift.end_time,
            exclude_shift_id=shift.id,
        )
        if clash:
            clash_window = (
                f"{timezone.localtime(clash.shift.start_time).strftime('%d %b %H:%M')}-"
                f"{timezone.localtime(clash.shift.end_time).strftime('%H:%M')}"
            )
            raise ServiceError(
                409,
                "CONFLICT_OVERLAP",
                (
                    f"Overlapping shift detected: {target_volunteer.display_name} already holds "
                    f"{clash.shift.code} ({clash.shift.title}, {clash_window})."
                ),
                target_type="Shift",
                target_id=shift.code,
                action="SIGNUP_REJECTED_OVERLAP",
                old_state=old_shift_state,
                details={"clashing_shift": clash.shift.code, "clashing_window": clash_window},
            )

        confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
        if confirmed_count >= shift.capacity:
            raise ServiceError(
                409,
                "CONFLICT_CAPACITY",
                f"Shift {shift.code} is full ({confirmed_count}/{shift.capacity} seats filled).",
                target_type="Shift",
                target_id=shift.code,
                action="SIGNUP_REJECTED_CAPACITY",
                old_state=old_shift_state,
                details={"confirmed_count": confirmed_count, "capacity": shift.capacity},
            )

        if not is_self_action or not shift.requires_signup_approval:
            target_status = Signup.Status.CONFIRMED
        else:
            target_status = Signup.Status.PENDING

        try:
            signup = Signup.objects.create(
                shift=shift,
                volunteer=target_volunteer,
                status=target_status,
                assigned_by=None if is_self_action else actor_profile.user,
                decision_note=(note or "").strip(),
            )
        except IntegrityError as exc:
            raise ServiceError(
                409,
                "CONFLICT_DUPLICATE",
                f"{target_volunteer.display_name} already has an active signup for {shift.code}.",
                target_type="Shift",
                target_id=shift.code,
                action="SIGNUP_REJECTED_DUPLICATE",
                old_state=old_shift_state,
            ) from exc

        if target_status == Signup.Status.CONFIRMED:
            Attendance.objects.create(
                signup=signup,
                status=Attendance.Status.SCHEDULED,
                recorded_by=actor_profile.user,
            )

        shift.version += 1
        shift.save(update_fields=["version", "updated_at"])

        new_shift_state = _shift_snapshot(shift)
        action_name = "VOLUNTEER_ASSIGNED" if not is_self_action else (
            "SIGNUP_CONFIRMED" if target_status == Signup.Status.CONFIRMED else "SIGNUP_REQUESTED"
        )
        _write_audit(
            actor_profile=actor_profile,
            action=action_name,
            target_type="Signup",
            target_id=signup.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_shift_state,
            new_state={**_signup_snapshot(signup), "shift_vacancies": new_shift_state["vacancies"]},
            reason=(
                f"{target_volunteer.volunteer_code} -> {shift.code} ({signup.get_status_display()})"
            ),
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(
            f"{target_volunteer.display_name} {signup.get_status_display().lower()} on {shift.code} "
            f"({new_shift_state['vacancies']} left)"
        )
        return 201, {
            "ok": True,
            "signup": _signup_snapshot(signup),
            "shift": new_shift_state,
            "revision": sync.revision,
        }

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"create_signup:{shift_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def review_signup(
    actor_profile: Volunteer,
    signup_code: str,
    *,
    decision: str,
    note: str = "",
    expected_version: int | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "signup_code": signup_code,
        "decision": decision,
        "note": note,
        "expected_version": expected_version,
    }

    def _op():
        signup = (
            Signup.objects.select_for_update()
            .select_related("shift", "shift__zone", "volunteer")
            .filter(code=signup_code)
            .first()
        )
        if not signup:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Signup {signup_code} was not found.",
                target_type="Signup",
                target_id=signup_code,
                action="SIGNUP_REVIEW_NOT_FOUND",
            )
        old_state = _signup_snapshot(signup)
        shift = Shift.objects.select_for_update().get(pk=signup.shift_id)

        if not can_manage_zone(actor_profile, shift.zone):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                f"You cannot review signups for {shift.code} in {shift.zone.code}.",
                target_type="Signup",
                target_id=signup.code,
                action="UNAUTHORIZED_SIGNUP_REVIEW",
                old_state=old_state,
            )

        if expected_version is not None and int(expected_version) != signup.version:
            raise ServiceError(
                409,
                "CONFLICT_STALE_VERSION",
                f"Signup {signup.code} was already updated (current v{signup.version}). Refresh and retry.",
                target_type="Signup",
                target_id=signup.code,
                action="SIGNUP_REVIEW_STALE",
                old_state=old_state,
            )

        if signup.status != Signup.Status.PENDING:
            raise ServiceError(
                409,
                "INVALID_STATE",
                f"Signup {signup.code} is already '{signup.get_status_display()}' and cannot be reviewed again.",
                target_type="Signup",
                target_id=signup.code,
                action="SIGNUP_REVIEW_INVALID_STATE",
                old_state=old_state,
            )

        if decision not in {"approve", "reject"}:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Decision must be 'approve' or 'reject'.",
                target_type="Signup",
                target_id=signup.code,
                action="SIGNUP_REVIEW_INVALID",
                old_state=old_state,
            )

        if decision == "approve":
            if shift.status != Shift.Status.PUBLISHED:
                raise ServiceError(
                    409,
                    "SHIFT_NOT_OPEN",
                    f"Shift {shift.code} is no longer published.",
                    target_type="Signup",
                    target_id=signup.code,
                    action="SIGNUP_APPROVAL_REJECTED_CLOSED",
                    old_state=old_state,
                )
            if shift.requires_role_approval and not signup.volunteer.has_approved_shift_role(shift.required_role):
                raise ServiceError(
                    403,
                    "UNAPPROVED_ROLE",
                    f"{signup.volunteer.display_name} does not hold approved role '{shift.get_required_role_display()}'.",
                    target_type="Signup",
                    target_id=signup.code,
                    action="SIGNUP_APPROVAL_REJECTED_UNAPPROVED_ROLE",
                    old_state=old_state,
                )
            clash = _find_overlapping_signup(
                signup.volunteer,
                shift.start_time,
                shift.end_time,
                exclude_shift_id=shift.id,
                statuses=(Signup.Status.CONFIRMED,),
            )
            if clash:
                raise ServiceError(
                    409,
                    "CONFLICT_OVERLAP",
                    f"Cannot approve: {signup.volunteer.display_name} is confirmed on overlapping shift {clash.shift.code}.",
                    target_type="Signup",
                    target_id=signup.code,
                    action="SIGNUP_APPROVAL_REJECTED_OVERLAP",
                    old_state=old_state,
                )
            confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
            if confirmed_count >= shift.capacity:
                raise ServiceError(
                    409,
                    "CONFLICT_CAPACITY",
                    f"Cannot approve: {shift.code} has reached full capacity ({confirmed_count}/{shift.capacity}).",
                    target_type="Signup",
                    target_id=signup.code,
                    action="SIGNUP_APPROVAL_REJECTED_CAPACITY",
                    old_state=old_state,
                )

            signup.status = Signup.Status.CONFIRMED
            signup.assigned_by = actor_profile.user
            signup.decision_note = (note or "Approved by coordinator").strip()
            signup.version += 1
            signup.save()
            Attendance.objects.get_or_create(
                signup=signup,
                defaults={"status": Attendance.Status.SCHEDULED, "recorded_by": actor_profile.user},
            )
            action_name = "SIGNUP_APPROVED"
        else:
            signup.status = Signup.Status.REJECTED
            signup.assigned_by = actor_profile.user
            signup.decision_note = (note or "Declined by coordinator").strip()
            signup.version += 1
            signup.save()
            action_name = "SIGNUP_REJECTED"

        shift.version += 1
        shift.save(update_fields=["version", "updated_at"])
        new_state = _signup_snapshot(signup)
        _write_audit(
            actor_profile=actor_profile,
            action=action_name,
            target_type="Signup",
            target_id=signup.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"{action_name} for {signup.volunteer.volunteer_code} on {shift.code}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Signup {signup.code} {signup.get_status_display().lower()}")
        return 200, {
            "ok": True,
            "signup": new_state,
            "shift": _shift_snapshot(shift),
            "revision": sync.revision,
        }

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"review_signup:{signup_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def withdraw_signup(
    actor_profile: Volunteer,
    signup_code: str,
    *,
    reason: str = "",
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {"signup_code": signup_code, "reason": reason}

    def _op():
        signup = (
            Signup.objects.select_for_update()
            .select_related("shift", "shift__zone", "volunteer")
            .filter(code=signup_code)
            .first()
        )
        if not signup:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Signup {signup_code} was not found.",
                target_type="Signup",
                target_id=signup_code,
                action="WITHDRAW_NOT_FOUND",
            )
        old_state = _signup_snapshot(signup)
        shift = Shift.objects.select_for_update().get(pk=signup.shift_id)

        is_owner = signup.volunteer_id == actor_profile.id
        if not is_owner and not can_manage_zone(actor_profile, shift.zone):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "You can only withdraw your own signup unless you manage this zone.",
                target_type="Signup",
                target_id=signup.code,
                action="UNAUTHORIZED_WITHDRAW",
                old_state=old_state,
            )

        if signup.status not in {Signup.Status.PENDING, Signup.Status.CONFIRMED}:
            raise ServiceError(
                409,
                "INVALID_STATE",
                f"Signup {signup.code} is already {signup.get_status_display().lower()}.",
                target_type="Signup",
                target_id=signup.code,
                action="WITHDRAW_INVALID_STATE",
                old_state=old_state,
            )

        signup.status = Signup.Status.WITHDRAWN
        signup.decision_note = (reason or ("Withdrawn by volunteer" if is_owner else "Unassigned by coordinator")).strip()
        signup.version += 1
        signup.save()

        Attendance.objects.filter(signup=signup).update(
            status=Attendance.Status.CANCELLED,
            remarks=signup.decision_note,
        )

        shift.version += 1
        shift.save(update_fields=["version", "updated_at"])
        new_shift_state = _shift_snapshot(shift)

        _write_audit(
            actor_profile=actor_profile,
            action="SIGNUP_WITHDRAWN" if is_owner else "VOLUNTEER_UNASSIGNED",
            target_type="Signup",
            target_id=signup.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state={**_signup_snapshot(signup), "shift_vacancies": new_shift_state["vacancies"]},
            reason=f"{signup.volunteer.volunteer_code} removed from {shift.code}: {signup.decision_note}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(
            f"Seat opened on {shift.code} ({new_shift_state['vacancies']} / {shift.capacity} available)"
        )
        return 200, {
            "ok": True,
            "signup": _signup_snapshot(signup),
            "shift": new_shift_state,
            "revision": sync.revision,
        }

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"withdraw_signup:{signup_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def mark_attendance(
    actor_profile: Volunteer,
    signup_code: str,
    *,
    new_status: str,
    remarks: str = "",
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {"signup_code": signup_code, "new_status": new_status, "remarks": remarks}

    def _op():
        signup = (
            Signup.objects.select_for_update()
            .select_related("shift", "shift__zone", "volunteer")
            .filter(code=signup_code)
            .first()
        )
        if not signup:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Signup {signup_code} was not found.",
                target_type="Attendance",
                target_id=signup_code,
                action="ATTENDANCE_NOT_FOUND",
            )
        if not can_manage_zone(actor_profile, signup.shift.zone):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                f"You are not authorized to record attendance in {signup.shift.zone.code}.",
                target_type="Attendance",
                target_id=signup.code,
                action="UNAUTHORIZED_ATTENDANCE",
            )
        if signup.status != Signup.Status.CONFIRMED:
            raise ServiceError(
                409,
                "INVALID_STATE",
                "Attendance can only be marked for confirmed signups.",
                target_type="Attendance",
                target_id=signup.code,
                action="ATTENDANCE_INVALID_STATE",
            )
        allowed_statuses = {
            Attendance.Status.SCHEDULED,
            Attendance.Status.CHECKED_IN,
            Attendance.Status.CHECKED_OUT,
            Attendance.Status.NO_SHOW,
        }
        if new_status not in allowed_statuses:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid attendance status.",
                target_type="Attendance",
                target_id=signup.code,
                action="ATTENDANCE_INVALID_STATUS",
            )

        attendance, _ = Attendance.objects.get_or_create(
            signup=signup,
            defaults={"status": Attendance.Status.SCHEDULED, "recorded_by": actor_profile.user},
        )
        old_state = {"code": attendance.code, "status": attendance.status}
        now = timezone.now()
        attendance.status = new_status
        attendance.recorded_by = actor_profile.user
        attendance.remarks = (remarks or "").strip()
        if new_status == Attendance.Status.CHECKED_IN and not attendance.checked_in_at:
            attendance.checked_in_at = now
        elif new_status == Attendance.Status.CHECKED_OUT:
            if not attendance.checked_in_at:
                attendance.checked_in_at = now
            attendance.checked_out_at = now
        attendance.save()

        new_state = {"code": attendance.code, "status": attendance.status, "signup": signup.code}
        _write_audit(
            actor_profile=actor_profile,
            action="ATTENDANCE_MARKED",
            target_type="Attendance",
            target_id=attendance.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"{signup.volunteer.volunteer_code} on {signup.shift.code} marked {attendance.get_status_display()}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(
            f"Attendance: {signup.volunteer.display_name} -> {attendance.get_status_display()}"
        )
        return 200, {"ok": True, "attendance": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"mark_attendance:{signup_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def update_volunteer_roles(
    actor_profile: Volunteer,
    volunteer_code: str,
    *,
    is_role_approved: bool,
    approved_roles: list[str],
    portal_role: str | None = None,
    zone_ids: list[int] | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "volunteer_code": volunteer_code,
        "is_role_approved": is_role_approved,
        "approved_roles": sorted(approved_roles or []),
        "portal_role": portal_role,
        "zone_ids": sorted(zone_ids or []),
    }

    def _op():
        if not can_approve_roles(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Team Leaders, Organizers, and Administrators can manage volunteer role eligibility.",
                target_type="Volunteer",
                target_id=volunteer_code,
                action="UNAUTHORIZED_ROLE_APPROVAL",
            )
        target = Volunteer.objects.select_for_update().filter(volunteer_code=volunteer_code).first()
        if not target:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Participant {volunteer_code} was not found.",
                target_type="Volunteer",
                target_id=volunteer_code,
                action="ROLE_APPROVAL_NOT_FOUND",
            )

        old_state = {
            "volunteer_code": target.volunteer_code,
            "role": target.role,
            "is_role_approved": target.is_role_approved,
            "approved_roles": list(target.approved_roles or []),
            "zones": list(target.assigned_zones.values_list("code", flat=True)),
        }

        cleaned_roles = _clean_role_list(approved_roles)

        if actor_profile.role == PortalRole.ZONE_LEAD and target.role != PortalRole.VOLUNTEER:
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Team Leaders can only manage Volunteer accounts.",
                target_type="Volunteer",
                target_id=target.volunteer_code,
                action="UNAUTHORIZED_ROLE_APPROVAL",
                old_state=old_state,
            )

        if (portal_role is not None and portal_role != target.role) or (zone_ids is not None):
            if portal_role is not None and portal_role not in PortalRole.values:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Invalid portal role.",
                    target_type="Volunteer",
                    target_id=target.volunteer_code,
                    action="ROLE_APPROVAL_INVALID",
                    old_state=old_state,
                )

            if is_admin(actor_profile):
                if portal_role is not None:
                    target.role = portal_role
            elif can_manage_team_leaders(actor_profile):
                # Organizers can manage Team Leaders (zone_lead) and Volunteers, never Admin/Organizer escalation
                if target.role in {PortalRole.ADMIN, PortalRole.ORGANIZER} or (
                    portal_role is not None and portal_role not in {PortalRole.VOLUNTEER, PortalRole.ZONE_LEAD}
                ):
                    raise ServiceError(
                        403,
                        "PERMISSION_DENIED",
                        "Only Administrators can change Organizer or Administrator portal roles.",
                        target_type="Volunteer",
                        target_id=target.volunteer_code,
                        action="UNAUTHORIZED_PORTAL_ROLE_CHANGE",
                        old_state=old_state,
                    )
                if portal_role is not None:
                    target.role = portal_role
            else:
                raise ServiceError(
                    403,
                    "PERMISSION_DENIED",
                    "Only Organizers and Administrators can change team leader roles or zone assignments.",
                    target_type="Volunteer",
                    target_id=target.volunteer_code,
                    action="UNAUTHORIZED_PORTAL_ROLE_CHANGE",
                    old_state=old_state,
                )

        target.is_role_approved = bool(is_role_approved)
        target.approved_roles = sorted(set(cleaned_roles))
        target.save()

        if zone_ids is not None and (is_admin(actor_profile) or can_manage_team_leaders(actor_profile)):
            zones = Zone.objects.filter(id__in=zone_ids)
            target.assigned_zones.set(zones)

        new_state = {
            "volunteer_code": target.volunteer_code,
            "role": target.role,
            "is_role_approved": target.is_role_approved,
            "approved_roles": list(target.approved_roles or []),
            "zones": list(target.assigned_zones.values_list("code", flat=True)),
        }
        _write_audit(
            actor_profile=actor_profile,
            action="ROLE_APPROVED",
            target_type="Volunteer",
            target_id=target.volunteer_code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"Updated role eligibility for {target.display_name}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Role permissions updated for {target.display_name}")
        return 200, {"ok": True, "volunteer": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"update_roles:{volunteer_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def create_announcement(
    actor_profile: Volunteer,
    *,
    title: str,
    message: str,
    severity: str = Announcement.Severity.INFO,
    event_id: int | None = None,
    zone_id: int | None = None,
    shift_id: int | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "title": title,
        "message": message,
        "severity": severity,
        "event_id": event_id,
        "zone_id": zone_id,
        "shift_id": shift_id,
    }

    def _op():
        if not is_coordinator(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Volunteers cannot broadcast official schedule announcements.",
                target_type="Announcement",
                target_id="NEW",
                action="UNAUTHORIZED_ANNOUNCEMENT",
            )
        zone = Zone.objects.filter(id=zone_id).first() if zone_id else None
        shift = Shift.objects.select_related("zone").filter(id=shift_id).first() if shift_id else None
        effective_zone = zone or (shift.zone if shift else None)
        if actor_profile.role == PortalRole.ZONE_LEAD:
            if not effective_zone or not can_manage_zone(actor_profile, effective_zone):
                raise ServiceError(
                    403,
                    "PERMISSION_DENIED",
                    "Zone Leads must target one of their assigned zones when posting announcements.",
                    target_type="Announcement",
                    target_id="NEW",
                    action="UNAUTHORIZED_ANNOUNCEMENT",
                )

        clean_title = (title or "").strip()
        clean_msg = (message or "").strip()
        if not clean_title or not clean_msg:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Announcement title and message are required.",
                target_type="Announcement",
                target_id="NEW",
                action="ANNOUNCEMENT_INVALID",
            )
        if severity not in Announcement.Severity.values:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid announcement severity.",
                target_type="Announcement",
                target_id="NEW",
                action="ANNOUNCEMENT_INVALID",
            )

        event = Event.objects.filter(id=event_id).first() if event_id else (shift.event if shift else None)
        ann = Announcement.objects.create(
            title=clean_title,
            message=clean_msg,
            severity=severity,
            event=event,
            zone=effective_zone,
            shift=shift,
            created_by=actor_profile.user,
        )
        new_state = {"code": ann.code, "title": ann.title, "severity": ann.severity}
        _write_audit(
            actor_profile=actor_profile,
            action="ANNOUNCEMENT_POSTED",
            target_type="Announcement",
            target_id=ann.code,
            result=AuditLog.Result.ACCEPTED,
            old_state={},
            new_state=new_state,
            reason=ann.title,
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Notice {ann.code}: {ann.title}")
        return 201, {"ok": True, "announcement": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint="create_announcement",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def delete_announcement(
    actor_profile: Volunteer,
    announcement_code: str,
    *,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {"announcement_code": announcement_code}

    def _op():
        if not is_coordinator(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Volunteers cannot delete official schedule announcements.",
                target_type="Announcement",
                target_id=announcement_code,
                action="UNAUTHORIZED_ANNOUNCEMENT_DELETE",
            )
        ann = (
            Announcement.objects.select_for_update()
            .select_related("zone", "shift__zone", "event")
            .filter(code=announcement_code)
            .first()
        )
        if not ann:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Announcement {announcement_code} was not found.",
                target_type="Announcement",
                target_id=announcement_code,
                action="ANNOUNCEMENT_DELETE_NOT_FOUND",
            )
        if not can_delete_announcement(actor_profile, ann):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "You can only delete announcements belonging to your assigned zone(s).",
                target_type="Announcement",
                target_id=ann.code,
                action="UNAUTHORIZED_ANNOUNCEMENT_DELETE",
            )

        old_state = {
            "code": ann.code,
            "title": ann.title,
            "severity": ann.severity,
            "zone_code": ann.zone.code if ann.zone else None,
            "shift_code": ann.shift.code if ann.shift else None,
        }
        ann.delete()

        _write_audit(
            actor_profile=actor_profile,
            action="ANNOUNCEMENT_DELETED",
            target_type="Announcement",
            target_id=old_state["code"],
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state={"deleted": True},
            reason=f"Deleted announcement {old_state['code']}: {old_state['title']}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Removed notice {old_state['code']}: {old_state['title']}")
        return 200, {"ok": True, "deleted_announcement": old_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"delete_announcement:{announcement_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def create_zone(
    actor_profile: Volunteer,
    *,
    code: str = "",
    name: str,
    description: str = "",
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {"code": code, "name": name, "description": description}

    def _op():
        if not can_manage_zones(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Organizers and Administrators can create zones.",
                target_type="Zone",
                target_id=code or "NEW",
                action="UNAUTHORIZED_ZONE_CREATE",
            )
        clean_name = (name or "").strip()
        if not clean_name:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Zone name is required.",
                target_type="Zone",
                target_id=code or "NEW",
                action="ZONE_CREATE_INVALID",
            )
        if Zone.objects.filter(name__iexact=clean_name).exists():
            raise ServiceError(
                409,
                "CONFLICT_DUPLICATE",
                f"Zone '{clean_name}' already exists.",
                target_type="Zone",
                target_id=code or "NEW",
                action="ZONE_CREATE_DUPLICATE",
            )
        clean_code = (code or "").strip().upper()
        if clean_code:
            if not re.match(r"^[A-Z]{1,6}-\d{1,6}$", clean_code):
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Zone code must follow PREFIX-DIGITS format (e.g. Z-04, ZONE-01) or leave blank for auto-ID.",
                    target_type="Zone",
                    target_id=clean_code,
                    action="ZONE_CREATE_INVALID",
                )
            if Zone.objects.filter(code=clean_code).exists():
                raise ServiceError(
                    409,
                    "CONFLICT_DUPLICATE",
                    f"Zone code '{clean_code}' is already in use.",
                    target_type="Zone",
                    target_id=clean_code,
                    action="ZONE_CREATE_DUPLICATE",
                )

        zone = Zone.objects.create(
            code=clean_code,
            name=clean_name,
            description=(description or "").strip(),
        )
        new_state = {"code": zone.code, "name": zone.name, "is_active": zone.is_active}
        _write_audit(
            actor_profile=actor_profile,
            action="ZONE_CREATED",
            target_type="Zone",
            target_id=zone.code,
            result=AuditLog.Result.ACCEPTED,
            old_state={},
            new_state=new_state,
            reason=f"Created zone {zone.code} · {zone.name}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Zone {zone.code} created: {zone.name}")
        return 201, {"ok": True, "zone": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint="create_zone",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def update_zone(
    actor_profile: Volunteer,
    zone_code: str,
    *,
    name: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {"zone_code": zone_code, "name": name, "description": description, "is_active": is_active}

    def _op():
        if not can_manage_zones(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Organizers and Administrators can update zones.",
                target_type="Zone",
                target_id=zone_code,
                action="UNAUTHORIZED_ZONE_UPDATE",
            )
        zone = Zone.objects.select_for_update().filter(code=zone_code).first()
        if not zone:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Zone {zone_code} was not found.",
                target_type="Zone",
                target_id=zone_code,
                action="ZONE_UPDATE_NOT_FOUND",
            )
        old_state = {"code": zone.code, "name": zone.name, "is_active": zone.is_active}
        if name is not None:
            clean_name = name.strip()
            if not clean_name:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Zone name cannot be empty.",
                    target_type="Zone",
                    target_id=zone.code,
                    action="ZONE_UPDATE_INVALID",
                    old_state=old_state,
                )
            if Zone.objects.exclude(pk=zone.pk).filter(name__iexact=clean_name).exists():
                raise ServiceError(
                    409,
                    "CONFLICT_DUPLICATE",
                    f"Another zone already uses '{clean_name}'.",
                    target_type="Zone",
                    target_id=zone.code,
                    action="ZONE_UPDATE_DUPLICATE",
                    old_state=old_state,
                )
            zone.name = clean_name
        if description is not None:
            zone.description = description.strip()
        if is_active is not None:
            zone.is_active = bool(is_active)
        zone.save()

        new_state = {"code": zone.code, "name": zone.name, "is_active": zone.is_active}
        _write_audit(
            actor_profile=actor_profile,
            action="ZONE_UPDATED",
            target_type="Zone",
            target_id=zone.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"Updated zone {zone.code} ({zone.name})",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Zone {zone.code} updated")
        return 200, {"ok": True, "zone": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"update_zone:{zone_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def update_event(
    actor_profile: Volunteer,
    event_code: str,
    *,
    title: str | None = None,
    event_date=None,
    summary: str | None = None,
    status: str | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "event_code": event_code,
        "title": title,
        "event_date": str(event_date) if event_date else None,
        "summary": summary,
        "status": status,
    }

    def _op():
        if not can_create_event(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Organizers and Administrators can update events.",
                target_type="Event",
                target_id=event_code,
                action="UNAUTHORIZED_EVENT_UPDATE",
            )
        event = Event.objects.select_for_update().filter(code=event_code).first()
        if not event:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Event {event_code} was not found.",
                target_type="Event",
                target_id=event_code,
                action="EVENT_UPDATE_NOT_FOUND",
            )
        old_state = {
            "code": event.code,
            "title": event.title,
            "event_date": event.event_date.isoformat(),
            "status": event.status,
        }
        if title is not None:
            clean_title = title.strip()
            if not clean_title:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Event title cannot be empty.",
                    target_type="Event",
                    target_id=event.code,
                    action="EVENT_UPDATE_INVALID",
                    old_state=old_state,
                )
            event.title = clean_title
        if event_date is not None:
            event.event_date = event_date
        if summary is not None:
            event.summary = summary.strip()
        if status is not None:
            if status not in Event.Status.values:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Invalid event status.",
                    target_type="Event",
                    target_id=event.code,
                    action="EVENT_UPDATE_INVALID",
                    old_state=old_state,
                )
            event.status = status
        event.save()

        new_state = {
            "code": event.code,
            "title": event.title,
            "event_date": event.event_date.isoformat(),
            "status": event.status,
        }
        _write_audit(
            actor_profile=actor_profile,
            action="EVENT_UPDATED",
            target_type="Event",
            target_id=event.code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"Updated event {event.code} · {event.title}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Event {event.code} updated ({event.get_status_display()})")
        return 200, {"ok": True, "event": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"update_event:{event_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def admin_create_user(
    actor_profile: Volunteer,
    *,
    username: str,
    password: str,
    display_name: str,
    portal_role: str = PortalRole.VOLUNTEER,
    is_role_approved: bool = True,
    approved_roles: list[str] | str | None = None,
    zone_ids: list[int] | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    # Never embed raw password in idempotency payload hash history beyond a one-way digest
    clean_username = (username or "").strip().lower()
    payload = {
        "username": clean_username,
        "display_name": display_name,
        "portal_role": portal_role,
        "is_role_approved": is_role_approved,
        "approved_roles": approved_roles,
        "zone_ids": sorted(zone_ids or []),
    }

    def _op():
        if not can_manage_users(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Administrators can create portal user accounts.",
                target_type="User",
                target_id=clean_username or "NEW",
                action="UNAUTHORIZED_USER_CREATE",
            )
        if not re.match(r"^[a-z0-9._-]{3,60}$", clean_username):
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Username must be 3-60 characters (letters, numbers, ., _, -).",
                target_type="User",
                target_id=clean_username or "NEW",
                action="USER_CREATE_INVALID",
            )
        if User.objects.filter(username__iexact=clean_username).exists():
            raise ServiceError(
                409,
                "CONFLICT_DUPLICATE",
                f"Username '{clean_username}' is already taken.",
                target_type="User",
                target_id=clean_username,
                action="USER_CREATE_DUPLICATE",
            )
        clean_display = (display_name or "").strip()
        if len(clean_display) < 2:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Display name must be at least 2 characters.",
                target_type="User",
                target_id=clean_username,
                action="USER_CREATE_INVALID",
            )
        if portal_role not in PortalRole.values:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid portal role.",
                target_type="User",
                target_id=clean_username,
                action="USER_CREATE_INVALID",
            )
        if not password:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Password is required.",
                target_type="User",
                target_id=clean_username,
                action="USER_CREATE_INVALID",
            )
        try:
            validate_password(password)
        except DjangoValidationError as exc:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                " ".join(exc.messages),
                target_type="User",
                target_id=clean_username,
                action="USER_CREATE_INVALID",
            ) from exc

        cleaned_roles = _clean_role_list(approved_roles)
        user = User.objects.create_user(
            username=clean_username,
            password=password,
            is_staff=(portal_role == PortalRole.ADMIN),
            is_superuser=(portal_role == PortalRole.ADMIN),
        )
        profile = Volunteer.objects.create(
            user=user,
            display_name=clean_display,
            role=portal_role,
            is_role_approved=bool(is_role_approved),
            approved_roles=cleaned_roles,
        )
        if zone_ids:
            zones = Zone.objects.filter(id__in=zone_ids)
            profile.assigned_zones.set(zones)

        new_state = {
            "volunteer_code": profile.volunteer_code,
            "username": user.username,
            "display_name": profile.display_name,
            "role": profile.role,
            "is_role_approved": profile.is_role_approved,
            "approved_roles": profile.approved_roles,
            "zones": list(profile.assigned_zones.values_list("code", flat=True)),
        }
        _write_audit(
            actor_profile=actor_profile,
            action="USER_CREATED",
            target_type="Volunteer",
            target_id=profile.volunteer_code,
            result=AuditLog.Result.ACCEPTED,
            old_state={},
            new_state=new_state,
            reason=f"Created {profile.get_role_display()} account @{user.username}",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Account {profile.volunteer_code} (@{user.username}) created")
        return 201, {"ok": True, "user": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint="admin_create_user",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def admin_update_user(
    actor_profile: Volunteer,
    volunteer_code: str,
    *,
    display_name: str | None = None,
    portal_role: str | None = None,
    is_active_member: bool | None = None,
    new_password: str | None = None,
    is_role_approved: bool | None = None,
    approved_roles: list[str] | str | None = None,
    zone_ids: list[int] | None = None,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {
        "volunteer_code": volunteer_code,
        "display_name": display_name,
        "portal_role": portal_role,
        "is_active_member": is_active_member,
        "password_updated": bool(new_password),
        "is_role_approved": is_role_approved,
        "approved_roles": approved_roles,
        "zone_ids": sorted(zone_ids or []) if zone_ids is not None else None,
    }

    def _op():
        if not can_manage_users(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Administrators can manage portal accounts.",
                target_type="Volunteer",
                target_id=volunteer_code,
                action="UNAUTHORIZED_USER_UPDATE",
            )
        target = Volunteer.objects.select_for_update().select_related("user").filter(volunteer_code=volunteer_code).first()
        if not target:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Account {volunteer_code} was not found.",
                target_type="Volunteer",
                target_id=volunteer_code,
                action="USER_UPDATE_NOT_FOUND",
            )

        old_state = {
            "volunteer_code": target.volunteer_code,
            "display_name": target.display_name,
            "role": target.role,
            "is_active_member": target.is_active_member,
            "is_role_approved": target.is_role_approved,
            "approved_roles": list(target.approved_roles or []),
            "zones": list(target.assigned_zones.values_list("code", flat=True)),
        }

        if portal_role is not None and portal_role not in PortalRole.values:
            raise ServiceError(
                400,
                "VALIDATION_ERROR",
                "Invalid portal role.",
                target_type="Volunteer",
                target_id=target.volunteer_code,
                action="USER_UPDATE_INVALID",
                old_state=old_state,
            )

        # Prevent removing the last active administrator
        target_next_role = portal_role if portal_role is not None else target.role
        target_next_active = bool(is_active_member) if is_active_member is not None else target.is_active_member
        if target.role == PortalRole.ADMIN and (target_next_role != PortalRole.ADMIN or not target_next_active):
            other_admins = Volunteer.objects.filter(
                role=PortalRole.ADMIN,
                is_active_member=True,
            ).exclude(pk=target.pk).count()
            if other_admins == 0:
                raise ServiceError(
                    409,
                    "LAST_ADMIN_GUARD",
                    "At least one active Administrator account must remain in the portal.",
                    target_type="Volunteer",
                    target_id=target.volunteer_code,
                    action="LAST_ADMIN_PROTECTED",
                    old_state=old_state,
                )

        if new_password:
            try:
                validate_password(new_password, user=target.user)
            except DjangoValidationError as exc:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    " ".join(exc.messages),
                    target_type="Volunteer",
                    target_id=target.volunteer_code,
                    action="USER_UPDATE_INVALID",
                    old_state=old_state,
                ) from exc
            target.user.set_password(new_password)

        if display_name is not None:
            clean_name = display_name.strip()
            if len(clean_name) < 2:
                raise ServiceError(
                    400,
                    "VALIDATION_ERROR",
                    "Display name must be at least 2 characters.",
                    target_type="Volunteer",
                    target_id=target.volunteer_code,
                    action="USER_UPDATE_INVALID",
                    old_state=old_state,
                )
            target.display_name = clean_name

        if portal_role is not None:
            target.role = portal_role
            target.user.is_staff = portal_role == PortalRole.ADMIN
            target.user.is_superuser = portal_role == PortalRole.ADMIN

        if is_active_member is not None:
            target.is_active_member = bool(is_active_member)
            target.user.is_active = bool(is_active_member)

        if is_role_approved is not None:
            target.is_role_approved = bool(is_role_approved)
        if approved_roles is not None:
            target.approved_roles = _clean_role_list(approved_roles)

        target.user.save()
        target.save()

        if zone_ids is not None:
            zones = Zone.objects.filter(id__in=zone_ids)
            target.assigned_zones.set(zones)

        new_state = {
            "volunteer_code": target.volunteer_code,
            "display_name": target.display_name,
            "role": target.role,
            "is_active_member": target.is_active_member,
            "is_role_approved": target.is_role_approved,
            "approved_roles": list(target.approved_roles or []),
            "zones": list(target.assigned_zones.values_list("code", flat=True)),
            "password_reset": bool(new_password),
        }
        _write_audit(
            actor_profile=actor_profile,
            action="USER_UPDATED",
            target_type="Volunteer",
            target_id=target.volunteer_code,
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state=new_state,
            reason=f"Administrator updated account {target.volunteer_code} (@{target.user.username})",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Account {target.volunteer_code} updated")
        return 200, {"ok": True, "user": new_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"admin_update_user:{volunteer_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


def admin_delete_user(
    actor_profile: Volunteer,
    volunteer_code: str,
    *,
    idempotency_key: str = "",
) -> tuple[int, dict]:
    payload = {"volunteer_code": volunteer_code}

    def _op():
        if not can_manage_users(actor_profile):
            raise ServiceError(
                403,
                "PERMISSION_DENIED",
                "Only Administrators can delete user accounts.",
                target_type="Volunteer",
                target_id=volunteer_code,
                action="UNAUTHORIZED_USER_DELETE",
            )
        target = (
            Volunteer.objects.select_for_update()
            .select_related("user")
            .filter(volunteer_code=volunteer_code)
            .first()
        )
        if not target:
            raise ServiceError(
                404,
                "NOT_FOUND",
                f"Account {volunteer_code} was not found.",
                target_type="Volunteer",
                target_id=volunteer_code,
                action="USER_DELETE_NOT_FOUND",
            )

        old_state = {
            "volunteer_code": target.volunteer_code,
            "username": target.user.username,
            "display_name": target.display_name,
            "role": target.role,
            "is_active_member": target.is_active_member,
            "zones": list(target.assigned_zones.values_list("code", flat=True)),
        }

        if target.user_id == actor_profile.user_id:
            raise ServiceError(
                409,
                "SELF_DELETE_GUARD",
                "You cannot delete your own active Administrator account while signed in.",
                target_type="Volunteer",
                target_id=target.volunteer_code,
                action="SELF_DELETE_BLOCKED",
                old_state=old_state,
            )

        if target.role == PortalRole.ADMIN and target.is_active_member:
            other_admins = (
                Volunteer.objects.filter(role=PortalRole.ADMIN, is_active_member=True)
                .exclude(pk=target.pk)
                .count()
            )
            if other_admins == 0:
                raise ServiceError(
                    409,
                    "LAST_ADMIN_GUARD",
                    "At least one active Administrator account must remain in the portal.",
                    target_type="Volunteer",
                    target_id=target.volunteer_code,
                    action="LAST_ADMIN_PROTECTED",
                    old_state=old_state,
                )

        # Preserve historical events and shifts by transferring protected ownership to the acting admin.
        Event.objects.filter(created_by=target.user).update(created_by=actor_profile.user)
        Shift.objects.filter(created_by=target.user).update(created_by=actor_profile.user)
        target.assigned_zones.clear()

        target_user = target.user
        target_user.delete()

        _write_audit(
            actor_profile=actor_profile,
            action="USER_DELETED",
            target_type="Volunteer",
            target_id=old_state["volunteer_code"],
            result=AuditLog.Result.ACCEPTED,
            old_state=old_state,
            new_state={"deleted": True},
            reason=f"Administrator permanently deleted account {old_state['volunteer_code']} (@{old_state['username']})",
            idempotency_key=idempotency_key,
        )
        sync = _bump_sync_state(f"Deleted account {old_state['volunteer_code']} (@{old_state['username']})")
        return 200, {"ok": True, "deleted_user": old_state, "revision": sync.revision}

    return _execute_idempotent(
        actor_profile=actor_profile,
        endpoint=f"admin_delete_user:{volunteer_code}",
        idempotency_key=idempotency_key,
        payload=payload,
        action_fn=_op,
    )


