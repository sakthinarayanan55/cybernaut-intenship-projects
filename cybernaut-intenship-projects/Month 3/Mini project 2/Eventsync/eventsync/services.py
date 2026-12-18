"""Core business services for EventSync - Live Workshop Check-In."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from datetime import timedelta
from typing import Any

from eventsync.db import (
    bump_state_version,
    get_meta_state,
    next_predictable_id,
    parse_iso_utc,
    read_connection,
    utc_now,
    utc_now_iso,
    write_transaction,
)
from eventsync.realtime import SSEBroker
from eventsync.security import (
    TOKEN_CODE_RE,
    hash_password,
    validate_minimal_label,
    validate_participant_ref,
    validate_username,
    verify_password,
)

# Unambiguous uppercase alphanumeric alphabet for readable check-in tokens
TOKEN_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

VALID_ROLES = ("organizer", "checker", "participant")
BUILTIN_STAFF_ACCOUNTS: tuple[dict[str, str], ...] = (
    {
        "role": "organizer",
        "username": "sakthiorg",
        "display_name": "Sakthi Organizer",
        "env_user": "BUILTIN_ORGANIZER_USERNAME",
        "env_pass": "SEED_ORGANIZER_PASSWORD",
        "default_password": "23456",
    },
    {
        "role": "checker",
        "username": "sakthichecker",
        "display_name": "Sakthi Checker",
        "env_user": "BUILTIN_CHECKER_USERNAME",
        "env_pass": "SEED_CHECKER_PASSWORD",
        "default_password": "23456",
    },
)
VALID_SESSION_STATUSES = ("draft", "open", "paused", "closed")
VALID_EVENT_STATUSES = ("upcoming", "live", "completed", "archived")


def _generate_token_code(conn: sqlite3.Connection) -> str:
    for _ in range(12):
        suffix = "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(6))
        candidate = f"EVS-{suffix}"
        exists = conn.execute(
            "SELECT 1 FROM participant_codes WHERE token_code = ?",
            (candidate,),
        ).fetchone()
        if not exists:
            return candidate
    raise RuntimeError("Unable to allocate unique check-in token.")


def _append_audit(
    conn: sqlite3.Connection,
    *,
    action: str,
    actor: dict[str, Any] | None,
    entity_type: str,
    entity_id: str,
    old_state: dict[str, Any],
    new_state: dict[str, Any],
    result: str,
    reason: str = "",
    created_at: str | None = None,
) -> str:
    audit_id = next_predictable_id(conn, "AUD", width=5)
    ts = created_at or utc_now_iso()
    conn.execute(
        """
        INSERT INTO audit_entries (
            id, created_at, action, actor_id, actor_username, actor_role,
            entity_type, entity_id, old_state, new_state, result, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            audit_id,
            ts,
            action,
            actor["id"] if actor else None,
            actor["username"] if actor else "anonymous",
            actor["role"] if actor else "guest",
            entity_type,
            entity_id,
            json.dumps(old_state, sort_keys=True),
            json.dumps(new_state, sort_keys=True),
            result,
            reason,
        ),
    )
    return audit_id


def record_security_denial(
    *,
    db_path: str,
    actor: dict[str, Any] | None,
    action: str,
    entity_type: str,
    entity_id: str,
    reason: str,
) -> None:
    """Persist an authorization or CSRF rejection entry in the audit log."""
    try:
        with write_transaction(db_path) as conn:
            _append_audit(
                conn,
                action=action,
                actor=actor,
                entity_type=entity_type,
                entity_id=entity_id,
                old_state={},
                new_state={},
                result="DENIED",
                reason=reason,
            )
    except sqlite3.Error:
        pass


def _publish_update(
    broker: SSEBroker | None,
    *,
    version: int,
    action: str,
    session_id: str | None = None,
    timestamp: str | None = None,
) -> None:
    if broker is None:
        return
    broker.publish(
        "state_update",
        {
            "version": version,
            "action": action,
            "session_id": session_id,
            "timestamp": timestamp or utc_now_iso(),
        },
    )


def compute_effective_code(row: sqlite3.Row | dict[str, Any], now_dt=None) -> dict[str, Any]:
    """Compute live expiry/remaining metadata for a participant code row."""
    item = dict(row)
    current = now_dt or utc_now()
    expires_dt = parse_iso_utc(item["expires_at"])
    stored_status = item["status"]

    if stored_status == "active":
        delta = int((expires_dt - current).total_seconds())
        if current > expires_dt:
            item["effective_status"] = "expired"
            item["remaining_seconds"] = 0
            item["expired_seconds_ago"] = max(1, int((current - expires_dt).total_seconds()))
        else:
            item["effective_status"] = "active"
            item["remaining_seconds"] = max(0, delta)
            item["expired_seconds_ago"] = 0
    else:
        item["effective_status"] = stored_status
        item["remaining_seconds"] = 0
        item["expired_seconds_ago"] = 0

    return item


# ---------------------------------------------------------------------------
# User & Auth Services
# ---------------------------------------------------------------------------

def count_users(db_path: str) -> int:
    with read_connection(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        return int(row["cnt"])


def get_user_by_id(db_path: str, user_id: str) -> dict[str, Any] | None:
    with read_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, display_name, role, participant_ref, is_active, created_at
            FROM users WHERE id = ? AND is_active = 1
            """,
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


def create_user(
    db_path: str,
    *,
    username: str,
    display_name: str,
    password: str,
    role: str = "participant",
    actor: dict[str, Any] | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    cleaned_username = username.strip()
    cleaned_display = display_name.strip()
    cleaned_role = role.strip().lower()

    if err := validate_username(cleaned_username):
        return False, err, None
    if err := validate_minimal_label(cleaned_display, "Display name"):
        return False, err, None
    if not password:
        return False, "Password cannot be empty.", None
    if cleaned_role not in VALID_ROLES:
        return False, "Invalid account role selected.", None

    now_iso = utc_now_iso()
    pw_hash = hash_password(password)

    try:
        with write_transaction(db_path) as conn:
            existing = conn.execute(
                "SELECT 1 FROM users WHERE LOWER(username) = LOWER(?)",
                (cleaned_username,),
            ).fetchone()
            if existing:
                return False, "Username is already taken.", None

            user_id = next_predictable_id(conn, "USR", width=4)
            participant_ref = f"STU-{user_id.split('-')[1]}" if cleaned_role == "participant" else None
            conn.execute(
                """
                INSERT INTO users (id, username, display_name, role, participant_ref, password_hash, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (user_id, cleaned_username, cleaned_display, cleaned_role, participant_ref, pw_hash, now_iso),
            )
            user_obj = {
                "id": user_id,
                "username": cleaned_username,
                "display_name": cleaned_display,
                "role": cleaned_role,
                "participant_ref": participant_ref,
                "created_at": now_iso,
            }
            _append_audit(
                conn,
                action="USER_REGISTER",
                actor=actor or user_obj,
                entity_type="user",
                entity_id=user_id,
                old_state={},
                new_state={"username": cleaned_username, "role": cleaned_role},
                result="ACCEPTED",
                reason="Account created.",
                created_at=now_iso,
            )
            return True, "Account created successfully.", user_obj
    except sqlite3.IntegrityError:
        return False, "Username already exists.", None


def authenticate_user(db_path: str, username: str, password: str) -> tuple[bool, str, dict[str, Any] | None]:
    cleaned_username = username.strip()
    if not cleaned_username or not password:
        return False, "Enter both username and password.", None

    with read_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, display_name, role, participant_ref, password_hash, is_active, created_at
            FROM users WHERE LOWER(username) = LOWER(?)
            """,
            (cleaned_username,),
        ).fetchone()

    if not row or not int(row["is_active"]) or not verify_password(row["password_hash"], password):
        record_security_denial(
            db_path=db_path,
            actor={"id": row["id"], "username": cleaned_username, "role": row["role"]} if row else None,
            action="USER_LOGIN",
            entity_type="user",
            entity_id=cleaned_username,
            reason="Invalid login credentials.",
        )
        return False, "Invalid username or password.", None

    user_obj = {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "participant_ref": row["participant_ref"],
        "created_at": row["created_at"],
    }
    with write_transaction(db_path) as conn:
        _append_audit(
            conn,
            action="USER_LOGIN",
            actor=user_obj,
            entity_type="user",
            entity_id=user_obj["id"],
            old_state={},
            new_state={"role": user_obj["role"]},
            result="ACCEPTED",
            reason="Signed in.",
        )
    return True, "Signed in.", user_obj


def update_user_account(
    db_path: str,
    *,
    actor: dict[str, Any],
    display_name: str,
    current_password: str = "",
    new_password: str = "",
) -> tuple[bool, str]:
    """Update a user's display name and optionally change their password (any non-empty password allowed)."""
    clean_display = display_name.strip()
    if err := validate_minimal_label(clean_display, "Display name"):
        return False, err

    wants_pw_change = bool(new_password)
    with read_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, username, display_name, role, password_hash FROM users WHERE id = ?",
            (actor["id"],),
        ).fetchone()
    if not row:
        return False, "Account not found."

    if wants_pw_change:
        if not current_password or not verify_password(row["password_hash"], current_password):
            record_security_denial(
                db_path=db_path,
                actor=actor,
                action="PASSWORD_CHANGE",
                entity_type="user",
                entity_id=actor["id"],
                reason="Current password verification failed.",
            )
            return False, "Current password is incorrect."

    now_iso = utc_now_iso()
    next_hash = hash_password(new_password) if wants_pw_change else row["password_hash"]
    with write_transaction(db_path) as conn:
        conn.execute(
            "UPDATE users SET display_name = ?, password_hash = ? WHERE id = ?",
            (clean_display, next_hash, actor["id"]),
        )
        _append_audit(
            conn,
            action="PASSWORD_CHANGE" if wants_pw_change else "PROFILE_UPDATE",
            actor=actor,
            entity_type="user",
            entity_id=actor["id"],
            old_state={"display_name": row["display_name"]},
            new_state={"display_name": clean_display, "password_updated": wants_pw_change},
            result="ACCEPTED",
            reason="Password and profile updated." if wants_pw_change else "Display name updated.",
            created_at=now_iso,
        )
    return True, ("Password and profile updated." if wants_pw_change else "Profile updated.")


def get_builtin_staff_credentials(passwords: dict[str, str] | None = None) -> dict[str, dict[str, str]]:
    """Return effective built-in Organizer and Checker credentials."""
    pw_map = dict(passwords or {})
    resolved: dict[str, dict[str, str]] = {}
    for spec in BUILTIN_STAFF_ACCOUNTS:
        role = spec["role"]
        uname = (os.environ.get(spec["env_user"], "") or spec["username"]).strip()
        pw = (pw_map.get(role) or os.environ.get(spec["env_pass"], "").strip() or spec["default_password"])
        resolved[role] = {
            "role": role,
            "username": uname,
            "display_name": spec["display_name"],
            "password": pw,
        }
    return resolved


def ensure_builtin_staff_accounts(
    db_path: str,
    *,
    passwords: dict[str, str] | None = None,
) -> dict[str, dict[str, str]]:
    """Ensure built-in Organizer and Checker accounts always exist with hashed credentials."""
    specs = get_builtin_staff_credentials(passwords)
    now_iso = utc_now_iso()
    ensured: dict[str, dict[str, str]] = {}

    with write_transaction(db_path) as conn:
        for role, info in specs.items():
            uname = info["username"]
            dname = info["display_name"]
            pw = info["password"]

            existing = conn.execute(
                """
                SELECT id, username, display_name, role, password_hash, is_active
                FROM users WHERE LOWER(username) = LOWER(?)
                """,
                (uname,),
            ).fetchone()

            if existing is None:
                user_id = next_predictable_id(conn, "USR", width=4)
                conn.execute(
                    """
                    INSERT INTO users (id, username, display_name, role, participant_ref, password_hash, is_active, created_at)
                    VALUES (?, ?, ?, ?, NULL, ?, 1, ?)
                    """,
                    (user_id, uname, dname, role, hash_password(pw), now_iso),
                )
                actor_obj = {
                    "id": user_id,
                    "username": uname,
                    "display_name": dname,
                    "role": role,
                    "participant_ref": None,
                }
                _append_audit(
                    conn,
                    action="USER_REGISTER",
                    actor=actor_obj,
                    entity_type="user",
                    entity_id=user_id,
                    old_state={},
                    new_state={"username": uname, "role": role, "builtin": True},
                    result="ACCEPTED",
                    reason="Built-in staff account initialized.",
                    created_at=now_iso,
                )
                ensured[role] = {"id": user_id, "username": uname, "display_name": dname, "role": role}
            else:
                changed_pw = conn.execute(
                    """
                    SELECT 1 FROM audit_entries
                    WHERE entity_id = ? AND action = 'PASSWORD_CHANGE' AND result = 'ACCEPTED'
                    LIMIT 1
                    """,
                    (existing["id"],),
                ).fetchone()
                if (not changed_pw and not verify_password(existing["password_hash"], pw)) or not int(existing["is_active"]) or existing["role"] != role:
                    next_hash = existing["password_hash"] if changed_pw else hash_password(pw)
                    conn.execute(
                        "UPDATE users SET role = ?, password_hash = ?, is_active = 1 WHERE id = ?",
                        (role, next_hash, existing["id"]),
                    )
                ensured[role] = {
                    "id": existing["id"],
                    "username": existing["username"],
                    "display_name": existing["display_name"],
                    "role": role,
                }
    return ensured


def get_login_stats(db_path: str) -> dict[str, int]:
    """Return non-sensitive aggregate counts for the entry screen status strip."""
    with read_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(CASE WHEN s.status = 'open' THEN 1 END) AS open_sessions,
                COALESCE(SUM(sc.checked_in_count), 0) AS total_checked_in
            FROM sessions s
            JOIN session_capacities sc ON sc.session_id = s.id
            """
        ).fetchone()
    return {
        "open_sessions": int(row["open_sessions"] or 0) if row else 0,
        "total_checked_in": int(row["total_checked_in"] or 0) if row else 0,
    }


# ---------------------------------------------------------------------------
# Event & Session Services (Create, Read, Update, Delete)
# ---------------------------------------------------------------------------

def list_events(db_path: str, conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    sql = """
        SELECT e.*,
               COUNT(s.id) AS session_count,
               COALESCE(SUM(sc.max_seats), 0) AS total_capacity,
               COALESCE(SUM(sc.checked_in_count), 0) AS total_checked_in
        FROM events e
        LEFT JOIN sessions s ON s.event_id = e.id
        LEFT JOIN session_capacities sc ON sc.session_id = s.id
        GROUP BY e.id
        ORDER BY e.event_date DESC, e.id DESC
    """
    if conn is not None:
        return [dict(r) for r in conn.execute(sql).fetchall()]
    with read_connection(db_path) as c:
        return [dict(r) for r in c.execute(sql).fetchall()]


def create_event(
    db_path: str,
    *,
    actor: dict[str, Any],
    title: str,
    venue: str,
    event_date: str,
    description: str = "",
    status: str = "live",
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_title = title.strip()
    clean_venue = venue.strip()
    clean_date = event_date.strip()
    clean_desc = description.strip()[:300]
    clean_status = status.strip().lower()

    if len(clean_title) < 3 or len(clean_title) > 100:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Event title must be 3-100 characters."}
    if len(clean_venue) < 2 or len(clean_venue) > 100:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Venue must be 2-100 characters."}
    if len(clean_date) < 8 or len(clean_date) > 20:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Provide a valid event date (YYYY-MM-DD)."}
    if clean_status not in VALID_EVENT_STATUSES:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid event status."}

    now_iso = utc_now_iso()
    with write_transaction(db_path) as conn:
        event_id = next_predictable_id(conn, "EVT", width=3)
        conn.execute(
            """
            INSERT INTO events (id, title, description, venue, event_date, status, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (event_id, clean_title, clean_desc, clean_venue, clean_date, clean_status, actor["id"], now_iso, now_iso),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="EVENT_CREATE",
            actor=actor,
            entity_type="event",
            entity_id=event_id,
            old_state={},
            new_state={"title": clean_title, "venue": clean_venue, "status": clean_status},
            result="ACCEPTED",
            reason="Event created.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="EVENT_CREATE", timestamp=now_iso)
    return 201, {"ok": True, "event_id": event_id, "message": f"Event {event_id} created."}


def update_event(
    db_path: str,
    *,
    actor: dict[str, Any],
    event_id: str,
    title: str | None = None,
    venue: str | None = None,
    event_date: str | None = None,
    status: str | None = None,
    description: str | None = None,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_eid = event_id.strip().upper()
    now_iso = utc_now_iso()

    with write_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (clean_eid,)).fetchone()
        if not row:
            return 404, {"ok": False, "code": "EVENT_NOT_FOUND", "message": f"Event {clean_eid} not found."}

        next_title = title.strip() if title is not None else row["title"]
        next_venue = venue.strip() if venue is not None else row["venue"]
        next_date = event_date.strip() if event_date is not None else row["event_date"]
        next_status = status.strip().lower() if status is not None else row["status"]
        next_desc = description.strip()[:300] if description is not None else row["description"]

        if len(next_title) < 3 or len(next_title) > 100:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Event title must be 3-100 characters."}
        if len(next_venue) < 2 or len(next_venue) > 100:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Venue must be 2-100 characters."}
        if next_status not in VALID_EVENT_STATUSES:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid event status."}

        old_state = {"title": row["title"], "venue": row["venue"], "status": row["status"], "event_date": row["event_date"]}
        conn.execute(
            """
            UPDATE events
            SET title = ?, venue = ?, event_date = ?, status = ?, description = ?, updated_at = ?
            WHERE id = ?
            """,
            (next_title, next_venue, next_date, next_status, next_desc, now_iso, clean_eid),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="EVENT_UPDATE",
            actor=actor,
            entity_type="event",
            entity_id=clean_eid,
            old_state=old_state,
            new_state={"title": next_title, "venue": next_venue, "status": next_status, "event_date": next_date},
            result="ACCEPTED",
            reason="Event updated.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="EVENT_UPDATE", timestamp=now_iso)
    return 200, {"ok": True, "event_id": clean_eid, "message": f"Event {clean_eid} updated."}


def delete_event(
    db_path: str,
    *,
    actor: dict[str, Any],
    event_id: str,
    force: bool = False,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_eid = event_id.strip().upper()
    now_iso = utc_now_iso()

    with write_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (clean_eid,)).fetchone()
        if not row:
            return 404, {"ok": False, "code": "EVENT_NOT_FOUND", "message": f"Event {clean_eid} not found."}

        counts = conn.execute(
            """
            SELECT COUNT(DISTINCT s.id) AS session_count,
                   COALESCE(SUM(sc.checked_in_count), 0) AS checkin_count
            FROM sessions s
            LEFT JOIN session_capacities sc ON sc.session_id = s.id
            WHERE s.event_id = ?
            """,
            (clean_eid,),
        ).fetchone()
        session_count = int(counts["session_count"] or 0)
        checkin_count = int(counts["checkin_count"] or 0)

        if checkin_count > 0 and not force:
            _append_audit(
                conn,
                action="EVENT_DELETE",
                actor=actor,
                entity_type="event",
                entity_id=clean_eid,
                old_state={"title": row["title"], "sessions": session_count, "checkins": checkin_count},
                new_state={},
                result="REJECTED",
                reason=f"Event has {checkin_count} recorded check-in(s). Confirm force deletion to remove.",
                created_at=now_iso,
            )
            return 409, {
                "ok": False,
                "code": "EVENT_HAS_CHECKINS",
                "message": f"Event {clean_eid} has {checkin_count} recorded check-in(s) across {session_count} session(s). Enable 'Force delete' to remove all linked records.",
                "checkin_count": checkin_count,
                "session_count": session_count,
            }

        conn.execute("DELETE FROM events WHERE id = ?", (clean_eid,))
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="EVENT_DELETE",
            actor=actor,
            entity_type="event",
            entity_id=clean_eid,
            old_state={
                "title": row["title"],
                "venue": row["venue"],
                "sessions_removed": session_count,
                "checkins_removed": checkin_count,
            },
            new_state={"deleted": True},
            result="ACCEPTED",
            reason="Event deleted cleanly." if not force else "Event force-deleted with linked sessions.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="EVENT_DELETE", timestamp=now_iso)
    return 200, {
        "ok": True,
        "event_id": clean_eid,
        "message": f"Event {clean_eid} ({row['title']}) deleted.",
    }


def list_sessions_summary(
    db_path: str,
    *,
    event_id: str = "",
    status: str = "",
    q: str = "",
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    where_clauses: list[str] = []
    params: list[Any] = []

    if event_id.strip():
        where_clauses.append("s.event_id = ?")
        params.append(event_id.strip().upper())

    if status.strip():
        where_clauses.append("s.status = ?")
        params.append(status.strip().lower())

    if q.strip():
        like = f"%{q.strip()}%"
        where_clauses.append(
            "(LOWER(s.id) LIKE LOWER(?) OR LOWER(s.title) LIKE LOWER(?) OR LOWER(s.track) LIKE LOWER(?) OR LOWER(s.room) LIKE LOWER(?) OR LOWER(e.title) LIKE LOWER(?))"
        )
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    now_iso = utc_now_iso()

    sql = f"""
        SELECT
            s.id, s.event_id, s.title, s.track, s.room, s.starts_at, s.ends_at,
            s.status, s.version, s.created_at, s.updated_at,
            e.title AS event_title, e.venue AS event_venue, e.event_date,
            sc.max_seats, sc.checked_in_count,
            (sc.max_seats - sc.checked_in_count) AS remaining_seats,
            COUNT(pc.id) AS total_registrations,
            SUM(CASE WHEN pc.status = 'active' AND pc.expires_at >= ? THEN 1 ELSE 0 END) AS active_tokens_count,
            MAX(c.checked_in_at) AS last_checkin_at
        FROM sessions s
        JOIN events e ON e.id = s.event_id
        JOIN session_capacities sc ON sc.session_id = s.id
        LEFT JOIN participant_codes pc ON pc.session_id = s.id
        LEFT JOIN checkins c ON c.session_id = s.id
        {where_sql}
        GROUP BY s.id, e.id, sc.session_id
        ORDER BY
            CASE s.status WHEN 'open' THEN 1 WHEN 'paused' THEN 2 WHEN 'draft' THEN 3 ELSE 4 END,
            s.starts_at ASC,
            s.id ASC
    """

    if conn is not None:
        rows = conn.execute(sql, [now_iso, *params]).fetchall()
    else:
        with read_connection(db_path) as c:
            rows = c.execute(sql, [now_iso, *params]).fetchall()

    results: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        max_seats = int(item["max_seats"])
        checked_in = int(item["checked_in_count"])
        item["active_tokens_count"] = int(item["active_tokens_count"] or 0)
        item["total_registrations"] = int(item["total_registrations"] or 0)
        item["occupancy_pct"] = round((checked_in / max_seats) * 100) if max_seats > 0 else 0
        results.append(item)
    return results


def create_session(
    db_path: str,
    *,
    actor: dict[str, Any],
    event_id: str,
    title: str,
    track: str,
    room: str,
    starts_at: str,
    ends_at: str,
    max_seats: int,
    status: str = "open",
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_event_id = event_id.strip().upper()
    clean_title = title.strip()
    clean_track = (track or "Workshop").strip()[:50]
    clean_room = room.strip()
    clean_starts = starts_at.strip()
    clean_ends = ends_at.strip()
    clean_status = status.strip().lower()

    if len(clean_title) < 3 or len(clean_title) > 100:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Session title must be 3-100 characters."}
    if len(clean_room) < 1 or len(clean_room) > 60:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Room/hall is required."}
    if max_seats < 1 or max_seats > 5000:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Seat capacity must be between 1 and 5000."}
    if clean_status not in VALID_SESSION_STATUSES:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid session status."}
    if not clean_starts or not clean_ends or clean_ends <= clean_starts:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "End time must be after start time."}

    now_iso = utc_now_iso()
    with write_transaction(db_path) as conn:
        event_row = conn.execute("SELECT id FROM events WHERE id = ?", (clean_event_id,)).fetchone()
        if not event_row:
            return 404, {"ok": False, "code": "EVENT_NOT_FOUND", "message": f"Event {clean_event_id} not found."}

        session_id = next_predictable_id(conn, "SES", width=3)
        conn.execute(
            """
            INSERT INTO sessions (id, event_id, title, track, room, starts_at, ends_at, status, version, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (session_id, clean_event_id, clean_title, clean_track, clean_room, clean_starts, clean_ends, clean_status, now_iso, now_iso),
        )
        conn.execute(
            """
            INSERT INTO session_capacities (session_id, max_seats, checked_in_count, updated_at)
            VALUES (?, ?, 0, ?)
            """,
            (session_id, max_seats, now_iso),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="SESSION_CREATE",
            actor=actor,
            entity_type="session",
            entity_id=session_id,
            old_state={},
            new_state={"event_id": clean_event_id, "title": clean_title, "max_seats": max_seats, "status": clean_status},
            result="ACCEPTED",
            reason="Session created.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="SESSION_CREATE", session_id=session_id, timestamp=now_iso)
    return 201, {"ok": True, "session_id": session_id, "message": f"Session {session_id} created."}


def update_session_controls(
    db_path: str,
    *,
    actor: dict[str, Any],
    session_id: str,
    title: str | None = None,
    track: str | None = None,
    room: str | None = None,
    starts_at: str | None = None,
    ends_at: str | None = None,
    new_status: str | None = None,
    new_max_seats: int | None = None,
    expected_version: int | None = None,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_sid = session_id.strip().upper()
    if new_status is not None:
        new_status = new_status.strip().lower()
        if new_status not in VALID_SESSION_STATUSES:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid session status."}
    if new_max_seats is not None and (new_max_seats < 1 or new_max_seats > 5000):
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Capacity must be between 1 and 5000."}

    now_iso = utc_now_iso()
    with write_transaction(db_path) as conn:
        row = conn.execute(
            """
            SELECT s.id, s.title, s.track, s.room, s.starts_at, s.ends_at, s.status, s.version,
                   sc.max_seats, sc.checked_in_count
            FROM sessions s
            JOIN session_capacities sc ON sc.session_id = s.id
            WHERE s.id = ?
            """,
            (clean_sid,),
        ).fetchone()
        if not row:
            return 404, {"ok": False, "code": "SESSION_NOT_FOUND", "message": f"Session {clean_sid} not found."}

        current_version = int(row["version"])
        if expected_version is not None and expected_version != current_version:
            _append_audit(
                conn,
                action="SESSION_UPDATE",
                actor=actor,
                entity_type="session",
                entity_id=clean_sid,
                old_state={"version": current_version, "status": row["status"], "max_seats": row["max_seats"]},
                new_state={"expected_version": expected_version, "status": new_status, "max_seats": new_max_seats},
                result="CONFLICT",
                reason="Stale version detected during concurrent session edit.",
                created_at=now_iso,
            )
            return 409, {
                "ok": False,
                "code": "STALE_VERSION",
                "message": "Session was updated by another user. Refresh and try again.",
            }

        target_title = title.strip() if title is not None else row["title"]
        target_track = (track.strip()[:50] if track is not None else row["track"]) or "Workshop"
        target_room = room.strip() if room is not None else row["room"]
        target_starts = starts_at.strip() if starts_at is not None else row["starts_at"]
        target_ends = ends_at.strip() if ends_at is not None else row["ends_at"]
        target_status = new_status if new_status is not None else row["status"]
        target_seats = int(new_max_seats) if new_max_seats is not None else int(row["max_seats"])
        checked_in = int(row["checked_in_count"])

        if len(target_title) < 3 or len(target_title) > 100:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Session title must be 3-100 characters."}
        if len(target_room) < 1 or len(target_room) > 60:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Room/hall is required."}
        if not target_starts or not target_ends or target_ends <= target_starts:
            return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "End time must be after start time."}

        if target_seats < checked_in:
            _append_audit(
                conn,
                action="CAPACITY_UPDATE",
                actor=actor,
                entity_type="session",
                entity_id=clean_sid,
                old_state={"max_seats": row["max_seats"], "checked_in_count": checked_in},
                new_state={"max_seats": target_seats},
                result="REJECTED",
                reason=f"Cannot lower seat capacity ({target_seats}) below checked-in count ({checked_in}).",
                created_at=now_iso,
            )
            return 409, {
                "ok": False,
                "code": "CAPACITY_BELOW_CHECKINS",
                "message": f"Cannot lower max seats to {target_seats}; {checked_in} participants are already checked in.",
            }

        old_state = {
            "title": row["title"],
            "room": row["room"],
            "status": row["status"],
            "max_seats": int(row["max_seats"]),
            "version": current_version,
        }
        next_ver = current_version + 1
        conn.execute(
            """
            UPDATE sessions
            SET title = ?, track = ?, room = ?, starts_at = ?, ends_at = ?, status = ?, version = ?, updated_at = ?
            WHERE id = ?
            """,
            (target_title, target_track, target_room, target_starts, target_ends, target_status, next_ver, now_iso, clean_sid),
        )
        conn.execute(
            "UPDATE session_capacities SET max_seats = ?, updated_at = ? WHERE session_id = ?",
            (target_seats, now_iso, clean_sid),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="SESSION_UPDATE",
            actor=actor,
            entity_type="session",
            entity_id=clean_sid,
            old_state=old_state,
            new_state={
                "title": target_title,
                "room": target_room,
                "status": target_status,
                "max_seats": target_seats,
                "version": next_ver,
            },
            result="ACCEPTED",
            reason="Session updated.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="SESSION_UPDATE", session_id=clean_sid, timestamp=now_iso)
    return 200, {
        "ok": True,
        "session_id": clean_sid,
        "status": target_status,
        "max_seats": target_seats,
        "version": next_ver,
        "message": f"Session {clean_sid} updated.",
    }


def delete_session(
    db_path: str,
    *,
    actor: dict[str, Any],
    session_id: str,
    force: bool = False,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_sid = session_id.strip().upper()
    now_iso = utc_now_iso()

    with write_transaction(db_path) as conn:
        row = conn.execute(
            """
            SELECT s.id, s.event_id, s.title, s.status, sc.max_seats, sc.checked_in_count
            FROM sessions s
            JOIN session_capacities sc ON sc.session_id = s.id
            WHERE s.id = ?
            """,
            (clean_sid,),
        ).fetchone()
        if not row:
            return 404, {"ok": False, "code": "SESSION_NOT_FOUND", "message": f"Session {clean_sid} not found."}

        checked_in = int(row["checked_in_count"] or 0)
        if checked_in > 0 and not force:
            _append_audit(
                conn,
                action="SESSION_DELETE",
                actor=actor,
                entity_type="session",
                entity_id=clean_sid,
                old_state={"title": row["title"], "checked_in_count": checked_in},
                new_state={},
                result="REJECTED",
                reason=f"Session has {checked_in} recorded check-in(s). Confirm force deletion to remove.",
                created_at=now_iso,
            )
            return 409, {
                "ok": False,
                "code": "SESSION_HAS_CHECKINS",
                "message": f"Session {clean_sid} has {checked_in} recorded check-in(s). Enable 'Force delete' to remove it anyway.",
                "checked_in_count": checked_in,
            }

        conn.execute("DELETE FROM sessions WHERE id = ?", (clean_sid,))
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="SESSION_DELETE",
            actor=actor,
            entity_type="session",
            entity_id=clean_sid,
            old_state={
                "event_id": row["event_id"],
                "title": row["title"],
                "status": row["status"],
                "checked_in_count": checked_in,
                "max_seats": int(row["max_seats"]),
            },
            new_state={"deleted": True},
            result="ACCEPTED",
            reason="Session deleted." if not force else "Session force-deleted with linked attendance records.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="SESSION_DELETE", session_id=clean_sid, timestamp=now_iso)
    return 200, {"ok": True, "session_id": clean_sid, "message": f"Session {clean_sid} ({row['title']}) deleted."}


# ---------------------------------------------------------------------------
# Participant Codes & Short-Lived Token Services
# ---------------------------------------------------------------------------

def issue_participant_code(
    db_path: str,
    *,
    actor: dict[str, Any],
    session_id: str,
    participant_ref: str,
    participant_label: str,
    ttl_seconds: int = 600,
    owner_user_id: str | None = None,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_sid = session_id.strip().upper()
    clean_ref = participant_ref.strip().upper()
    clean_label = participant_label.strip()

    if err := validate_participant_ref(clean_ref):
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": err}
    if err := validate_minimal_label(clean_label, "Participant label"):
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": err}
    if ttl_seconds < 10 or ttl_seconds > 86400:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Token TTL must be between 10 seconds and 24 hours."}

    now_dt = utc_now()
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    expires_iso = (now_dt + timedelta(seconds=ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    with write_transaction(db_path) as conn:
        sess = conn.execute(
            "SELECT id, status, title FROM sessions WHERE id = ?",
            (clean_sid,),
        ).fetchone()
        if not sess:
            _append_audit(
                conn,
                action="TOKEN_ISSUE",
                actor=actor,
                entity_type="session",
                entity_id=clean_sid,
                old_state={},
                new_state={"participant_ref": clean_ref},
                result="REJECTED",
                reason="Target session does not exist.",
                created_at=now_iso,
            )
            return 404, {"ok": False, "code": "INVALID_SESSION", "message": f"Session {clean_sid} not found."}

        if sess["status"] != "open":
            _append_audit(
                conn,
                action="TOKEN_ISSUE",
                actor=actor,
                entity_type="session",
                entity_id=clean_sid,
                old_state={"session_status": sess["status"]},
                new_state={"participant_ref": clean_ref},
                result="REJECTED",
                reason=f"Cannot issue registration for {sess['status']} session.",
                created_at=now_iso,
            )
            return 409, {
                "ok": False,
                "code": "SESSION_NOT_OPEN",
                "message": f"Session {clean_sid} is {sess['status']} and not accepting registrations.",
            }

        existing = conn.execute(
            "SELECT id, status, token_code FROM participant_codes WHERE session_id = ? AND participant_ref = ?",
            (clean_sid, clean_ref),
        ).fetchone()
        if existing:
            _append_audit(
                conn,
                action="TOKEN_ISSUE",
                actor=actor,
                entity_type="participant_code",
                entity_id=existing["id"],
                old_state={"status": existing["status"]},
                new_state={"participant_ref": clean_ref},
                result="CONFLICT",
                reason=f"Participant {clean_ref} is already registered for session {clean_sid}.",
                created_at=now_iso,
            )
            return 409, {
                "ok": False,
                "code": "ALREADY_REGISTERED",
                "message": f"{clean_ref} is already registered for {clean_sid} (Code {existing['id']}).",
            }

        code_id = next_predictable_id(conn, "PRC", width=4)
        token_code = _generate_token_code(conn)
        conn.execute(
            """
            INSERT INTO participant_codes (
                id, session_id, participant_ref, participant_label, token_code,
                status, ttl_seconds, issued_at, expires_at, revoked_at,
                issued_by, owner_user_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                code_id,
                clean_sid,
                clean_ref,
                clean_label,
                token_code,
                ttl_seconds,
                now_iso,
                expires_iso,
                actor["id"],
                owner_user_id,
                now_iso,
            ),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="TOKEN_ISSUE",
            actor=actor,
            entity_type="participant_code",
            entity_id=code_id,
            old_state={},
            new_state={
                "session_id": clean_sid,
                "participant_ref": clean_ref,
                "status": "active",
                "ttl_seconds": ttl_seconds,
                "expires_at": expires_iso,
            },
            result="ACCEPTED",
            reason="Short-lived check-in token issued.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="TOKEN_ISSUE", session_id=clean_sid, timestamp=now_iso)
    return 201, {
        "ok": True,
        "code_id": code_id,
        "token_code": token_code,
        "session_id": clean_sid,
        "participant_ref": clean_ref,
        "expires_at": expires_iso,
        "ttl_seconds": ttl_seconds,
        "message": f"Check-in token {token_code} issued for {clean_ref}.",
    }


def batch_issue_participant_codes(
    db_path: str,
    *,
    actor: dict[str, Any],
    session_id: str,
    ref_prefix: str = "STU-",
    start_number: int = 2001,
    count: int = 5,
    ttl_seconds: int = 600,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_sid = session_id.strip().upper()
    clean_prefix = ref_prefix.strip().upper()

    if not clean_prefix or len(clean_prefix) > 10:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Prefix must be 1-10 characters."}
    if start_number < 1 or start_number > 999999:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Start number must be between 1 and 999999."}
    if count < 1 or count > 20:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Batch size must be between 1 and 20."}
    if ttl_seconds < 10 or ttl_seconds > 86400:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Token TTL must be between 10 seconds and 24 hours."}

    now_dt = utc_now()
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    expires_iso = (now_dt + timedelta(seconds=ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    issued: list[dict[str, str]] = []
    skipped = 0

    with write_transaction(db_path) as conn:
        sess = conn.execute("SELECT id, status FROM sessions WHERE id = ?", (clean_sid,)).fetchone()
        if not sess:
            return 404, {"ok": False, "code": "INVALID_SESSION", "message": f"Session {clean_sid} not found."}
        if sess["status"] != "open":
            return 409, {"ok": False, "code": "SESSION_NOT_OPEN", "message": f"Session {clean_sid} is {sess['status']}."}

        for offset in range(count):
            num = start_number + offset
            p_ref = f"{clean_prefix}{num}"
            if err := validate_participant_ref(p_ref):
                return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": err}

            exists = conn.execute(
                "SELECT 1 FROM participant_codes WHERE session_id = ? AND participant_ref = ?",
                (clean_sid, p_ref),
            ).fetchone()
            if exists:
                skipped += 1
                continue

            code_id = next_predictable_id(conn, "PRC", width=4)
            token_code = _generate_token_code(conn)
            label = f"Attendee {num}"
            conn.execute(
                """
                INSERT INTO participant_codes (
                    id, session_id, participant_ref, participant_label, token_code,
                    status, ttl_seconds, issued_at, expires_at, revoked_at,
                    issued_by, owner_user_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, NULL, ?, NULL, ?)
                """,
                (code_id, clean_sid, p_ref, label, token_code, ttl_seconds, now_iso, expires_iso, actor["id"], now_iso),
            )
            issued.append({"code_id": code_id, "participant_ref": p_ref, "token_code": token_code})

        if not issued:
            return 409, {"ok": False, "code": "ALL_ALREADY_REGISTERED", "message": "All requested participant refs are already registered."}

        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="TOKEN_BATCH_ISSUE",
            actor=actor,
            entity_type="session",
            entity_id=clean_sid,
            old_state={},
            new_state={"issued_count": len(issued), "skipped": skipped, "ttl_seconds": ttl_seconds},
            result="ACCEPTED",
            reason=f"Batch issued {len(issued)} short-lived token(s).",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="TOKEN_BATCH_ISSUE", session_id=clean_sid, timestamp=now_iso)
    return 201, {
        "ok": True,
        "issued": issued,
        "skipped": skipped,
        "message": f"Issued {len(issued)} token(s) for {clean_sid}" + (f" ({skipped} skipped)" if skipped else "."),
    }


def reissue_participant_token(
    db_path: str,
    *,
    actor: dict[str, Any],
    code_id: str,
    ttl_seconds: int = 600,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_id = code_id.strip().upper()
    if ttl_seconds < 10 or ttl_seconds > 86400:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Token TTL must be between 10 seconds and 24 hours."}

    now_dt = utc_now()
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    expires_iso = (now_dt + timedelta(seconds=ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    with write_transaction(db_path) as conn:
        row = conn.execute(
            """
            SELECT pc.*, s.status AS session_status
            FROM participant_codes pc
            JOIN sessions s ON s.id = pc.session_id
            WHERE pc.id = ?
            """,
            (clean_id,),
        ).fetchone()
        if not row:
            return 404, {"ok": False, "code": "CODE_NOT_FOUND", "message": f"Registration {clean_id} not found."}

        if actor["role"] == "participant" and row["owner_user_id"] != actor["id"]:
            _append_audit(
                conn,
                action="TOKEN_REISSUE",
                actor=actor,
                entity_type="participant_code",
                entity_id=clean_id,
                old_state={"status": row["status"]},
                new_state={},
                result="DENIED",
                reason="Participant attempted to reissue another user's check-in token.",
                created_at=now_iso,
            )
            return 403, {"ok": False, "code": "FORBIDDEN", "message": "You can only refresh your own pass."}

        if row["status"] == "checked_in":
            return 409, {"ok": False, "code": "ALREADY_CHECKED_IN", "message": "Participant is already checked in."}

        if row["status"] == "revoked" and actor["role"] != "organizer":
            _append_audit(
                conn,
                action="TOKEN_REISSUE",
                actor=actor,
                entity_type="participant_code",
                entity_id=clean_id,
                old_state={"status": "revoked"},
                new_state={},
                result="DENIED",
                reason="Only an organizer can restore a revoked check-in code.",
                created_at=now_iso,
            )
            return 403, {"ok": False, "code": "TOKEN_REVOKED", "message": "This token was revoked by an organizer."}

        if row["session_status"] != "open":
            return 409, {
                "ok": False,
                "code": "SESSION_NOT_OPEN",
                "message": f"Session {row['session_id']} is {row['session_status']}.",
            }

        new_token = _generate_token_code(conn)
        old_state = {"status": row["status"], "expires_at": row["expires_at"], "token_code": row["token_code"]}
        conn.execute(
            """
            UPDATE participant_codes
            SET token_code = ?, status = 'active', ttl_seconds = ?,
                issued_at = ?, expires_at = ?, revoked_at = NULL, updated_at = ?
            WHERE id = ?
            """,
            (new_token, ttl_seconds, now_iso, expires_iso, now_iso, clean_id),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="TOKEN_REISSUE",
            actor=actor,
            entity_type="participant_code",
            entity_id=clean_id,
            old_state=old_state,
            new_state={"status": "active", "expires_at": expires_iso, "token_code": new_token},
            result="ACCEPTED",
            reason="Fresh short-lived check-in token issued.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="TOKEN_REISSUE", session_id=row["session_id"], timestamp=now_iso)
    return 200, {
        "ok": True,
        "code_id": clean_id,
        "token_code": new_token,
        "expires_at": expires_iso,
        "ttl_seconds": ttl_seconds,
        "message": f"New token {new_token} issued.",
    }


def revoke_participant_token(
    db_path: str,
    *,
    actor: dict[str, Any],
    code_id: str,
    reason: str = "Revoked by organizer",
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_id = code_id.strip().upper()
    clean_reason = (reason or "Revoked by organizer").strip()[:160]
    now_iso = utc_now_iso()

    with write_transaction(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM participant_codes WHERE id = ?",
            (clean_id,),
        ).fetchone()
        if not row:
            return 404, {"ok": False, "code": "CODE_NOT_FOUND", "message": f"Code {clean_id} not found."}

        if row["status"] == "checked_in":
            return 409, {"ok": False, "code": "ALREADY_CHECKED_IN", "message": "Cannot revoke a pass that is already checked in."}
        if row["status"] == "revoked":
            return 200, {"ok": True, "code_id": clean_id, "message": "Token is already revoked."}

        old_state = {"status": row["status"]}
        conn.execute(
            """
            UPDATE participant_codes
            SET status = 'revoked', revoked_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now_iso, now_iso, clean_id),
        )
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="TOKEN_REVOKE",
            actor=actor,
            entity_type="participant_code",
            entity_id=clean_id,
            old_state=old_state,
            new_state={"status": "revoked", "revoked_at": now_iso},
            result="ACCEPTED",
            reason=clean_reason,
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="TOKEN_REVOKE", session_id=row["session_id"], timestamp=now_iso)
    return 200, {"ok": True, "code_id": clean_id, "message": f"Code {clean_id} revoked."}


def cancel_participant_pass(
    db_path: str,
    *,
    actor: dict[str, Any],
    code_id: str,
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    """Allow a participant (or organizer) to remove an unchecked registration pass."""
    clean_id = code_id.strip().upper()
    now_iso = utc_now_iso()

    with write_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM participant_codes WHERE id = ?", (clean_id,)).fetchone()
        if not row:
            return 404, {"ok": False, "code": "CODE_NOT_FOUND", "message": f"Registration {clean_id} not found."}

        if actor["role"] == "participant" and row["owner_user_id"] != actor["id"]:
            _append_audit(
                conn,
                action="PASS_CANCEL",
                actor=actor,
                entity_type="participant_code",
                entity_id=clean_id,
                old_state={"status": row["status"]},
                new_state={},
                result="DENIED",
                reason="Participant attempted to cancel another user's pass.",
                created_at=now_iso,
            )
            return 403, {"ok": False, "code": "FORBIDDEN", "message": "You can only cancel your own workshop pass."}

        if row["status"] == "checked_in":
            return 409, {"ok": False, "code": "ALREADY_CHECKED_IN", "message": "Cannot cancel a pass after check-in."}

        conn.execute("DELETE FROM participant_codes WHERE id = ?", (clean_id,))
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="PASS_CANCEL",
            actor=actor,
            entity_type="participant_code",
            entity_id=clean_id,
            old_state={"session_id": row["session_id"], "participant_ref": row["participant_ref"], "status": row["status"]},
            new_state={"deleted": True},
            result="ACCEPTED",
            reason="Unchecked workshop pass cancelled.",
            created_at=now_iso,
        )

    _publish_update(broker, version=new_version, action="PASS_CANCEL", session_id=row["session_id"], timestamp=now_iso)
    return 200, {"ok": True, "code_id": clean_id, "message": f"Registration {clean_id} removed."}


def list_participant_codes(
    db_path: str,
    *,
    session_id: str = "",
    status: str = "",
    q: str = "",
    owner_user_id: str | None = None,
    limit: int = 120,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    now_dt = utc_now()
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    clauses: list[str] = []
    params: list[Any] = []

    if owner_user_id is not None:
        clauses.append("pc.owner_user_id = ?")
        params.append(owner_user_id)

    if session_id.strip():
        clauses.append("pc.session_id = ?")
        params.append(session_id.strip().upper())

    eff_status = status.strip().lower()
    if eff_status == "active":
        clauses.append("pc.status = 'active' AND pc.expires_at >= ?")
        params.append(now_iso)
    elif eff_status == "expired":
        clauses.append("pc.status = 'active' AND pc.expires_at < ?")
        params.append(now_iso)
    elif eff_status in ("checked_in", "revoked"):
        clauses.append("pc.status = ?")
        params.append(eff_status)

    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(LOWER(pc.id) LIKE LOWER(?) OR LOWER(pc.token_code) LIKE LOWER(?) OR LOWER(pc.participant_ref) LIKE LOWER(?) OR LOWER(pc.participant_label) LIKE LOWER(?) OR LOWER(s.title) LIKE LOWER(?))"
        )
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT pc.*,
               s.title AS session_title,
               s.room AS session_room,
               s.status AS session_status,
               s.starts_at,
               s.ends_at,
               sc.max_seats,
               sc.checked_in_count,
               c.id AS checkin_id,
               c.checked_in_at,
               c.kiosk_label
        FROM participant_codes pc
        JOIN sessions s ON s.id = pc.session_id
        JOIN session_capacities sc ON sc.session_id = s.id
        LEFT JOIN checkins c ON c.participant_code_id = pc.id
        {where_sql}
        ORDER BY pc.updated_at DESC, pc.id DESC
        LIMIT ?
    """
    params.append(limit)

    if conn is not None:
        rows = conn.execute(sql, params).fetchall()
    else:
        with read_connection(db_path) as c:
            rows = c.execute(sql, params).fetchall()

    return [compute_effective_code(r, now_dt=now_dt) for r in rows]


# ---------------------------------------------------------------------------
# Atomic Check-In Service (Concurrency + Idempotency Safe)
# ---------------------------------------------------------------------------

def submit_checkin(
    db_path: str,
    *,
    actor: dict[str, Any],
    session_id: str,
    token_code: str,
    kiosk_label: str = "Kiosk-1",
    idempotency_key: str = "",
    broker: SSEBroker | None = None,
) -> tuple[int, dict[str, Any]]:
    clean_sid = (session_id or "").strip().upper()
    clean_token = (token_code or "").strip().upper()
    clean_kiosk = (kiosk_label or "Kiosk-1").strip()[:40] or "Kiosk-1"
    clean_idem = (idempotency_key or "").strip()[:80]

    if not clean_sid:
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Select a target session."}
    if not clean_token or not TOKEN_CODE_RE.match(clean_token):
        return 400, {"ok": False, "code": "VALIDATION_ERROR", "message": "Enter a valid check-in token (e.g. EVS-7K4M2P)."}

    req_hash = hashlib.sha256(f"{clean_sid}|{clean_token}".encode("utf-8")).hexdigest()
    now_dt = utc_now()
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def _save_idempotency(conn: sqlite3.Connection, status_code: int, payload: dict[str, Any]) -> None:
        if not clean_idem:
            return
        conn.execute(
            """
            INSERT INTO idempotency_records (
                idempotency_key, endpoint, actor_id, request_hash, status_code, response_json, created_at
            ) VALUES (?, 'CHECKIN_SUBMIT', ?, ?, ?, ?, ?)
            ON CONFLICT (idempotency_key, endpoint, actor_id) DO NOTHING
            """,
            (clean_idem, actor["id"], req_hash, status_code, json.dumps(payload), now_iso),
        )

    def _reject(
        conn: sqlite3.Connection,
        *,
        status_code: int,
        code: str,
        message: str,
        entity_type: str,
        entity_id: str,
        old_state: dict[str, Any],
        result: str = "REJECTED",
        extra: dict[str, Any] | None = None,
        cache_idempotency: bool = True,
    ) -> tuple[int, dict[str, Any]]:
        payload: dict[str, Any] = {
            "ok": False,
            "code": code,
            "message": message,
            "session_id": clean_sid,
            "token_code": clean_token,
            **(extra or {}),
        }
        _append_audit(
            conn,
            action="CHECKIN_SUBMIT",
            actor=actor,
            entity_type=entity_type,
            entity_id=entity_id,
            old_state=old_state,
            new_state={"kiosk_label": clean_kiosk, "outcome": code},
            result=result,
            reason=message,
            created_at=now_iso,
        )
        if cache_idempotency:
            _save_idempotency(conn, status_code, payload)
        return status_code, payload

    new_version: int | None = None
    with write_transaction(db_path) as conn:
        if clean_idem:
            prior = conn.execute(
                """
                SELECT request_hash, status_code, response_json
                FROM idempotency_records
                WHERE idempotency_key = ? AND endpoint = 'CHECKIN_SUBMIT' AND actor_id = ?
                """,
                (clean_idem, actor["id"]),
            ).fetchone()
            if prior:
                if prior["request_hash"] != req_hash:
                    return 409, {
                        "ok": False,
                        "code": "IDEMPOTENCY_MISMATCH",
                        "message": "Idempotency key conflicts with a different check-in request.",
                    }
                cached = json.loads(prior["response_json"])
                cached["idempotent_replay"] = True
                return int(prior["status_code"]), cached

        sess = conn.execute(
            """
            SELECT s.id, s.title, s.status, sc.max_seats, sc.checked_in_count
            FROM sessions s
            JOIN session_capacities sc ON sc.session_id = s.id
            WHERE s.id = ?
            """,
            (clean_sid,),
        ).fetchone()
        if not sess:
            return _reject(
                conn,
                status_code=404,
                code="INVALID_SESSION",
                message=f"Session {clean_sid} does not exist.",
                entity_type="session",
                entity_id=clean_sid,
                old_state={},
            )

        if sess["status"] != "open":
            return _reject(
                conn,
                status_code=409,
                code="SESSION_NOT_OPEN",
                message=f"Session '{sess['title']}' is {sess['status']} and not accepting check-ins.",
                entity_type="session",
                entity_id=clean_sid,
                old_state={"session_status": sess["status"]},
            )

        pc = conn.execute(
            "SELECT * FROM participant_codes WHERE token_code = ?",
            (clean_token,),
        ).fetchone()
        if not pc:
            return _reject(
                conn,
                status_code=404,
                code="INVALID_TOKEN",
                message=f"Check-in token {clean_token} was not found.",
                entity_type="participant_code",
                entity_id=clean_token,
                old_state={},
            )

        if pc["session_id"] != clean_sid:
            return _reject(
                conn,
                status_code=409,
                code="TOKEN_SESSION_MISMATCH",
                message=f"Token {clean_token} belongs to session {pc['session_id']}, not {clean_sid}.",
                entity_type="participant_code",
                entity_id=pc["id"],
                old_state={"token_session_id": pc["session_id"]},
            )

        if pc["status"] == "revoked":
            return _reject(
                conn,
                status_code=403,
                code="TOKEN_REVOKED",
                message=f"Token {clean_token} has been revoked and cannot be checked in.",
                entity_type="participant_code",
                entity_id=pc["id"],
                old_state={"status": "revoked", "revoked_at": pc["revoked_at"]},
            )

        existing_checkin = conn.execute(
            """
            SELECT id, checked_in_at, kiosk_label
            FROM checkins
            WHERE session_id = ? AND (participant_code_id = ? OR participant_ref = ?)
            """,
            (clean_sid, pc["id"], pc["participant_ref"]),
        ).fetchone()
        if pc["status"] == "checked_in" or existing_checkin:
            orig_time = existing_checkin["checked_in_at"] if existing_checkin else pc["updated_at"]
            orig_kiosk = existing_checkin["kiosk_label"] if existing_checkin else "prior kiosk"
            return _reject(
                conn,
                status_code=409,
                code="DUPLICATE_CHECKIN",
                message=(
                    f"Duplicate prevented: {pc['participant_label']} ({pc['participant_ref']}) "
                    f"already checked in at {orig_time} ({orig_kiosk}). Attendance count unchanged."
                ),
                entity_type="participant_code",
                entity_id=pc["id"],
                old_state={"status": "checked_in", "checked_in_count": int(sess["checked_in_count"])},
                result="CONFLICT",
                extra={
                    "participant_ref": pc["participant_ref"],
                    "participant_label": pc["participant_label"],
                    "original_checkin_at": orig_time,
                    "checked_in_count": int(sess["checked_in_count"]),
                    "max_seats": int(sess["max_seats"]),
                },
            )

        expires_dt = parse_iso_utc(pc["expires_at"])
        if now_dt > expires_dt:
            expired_ago = max(1, int((now_dt - expires_dt).total_seconds()))
            return _reject(
                conn,
                status_code=410,
                code="TOKEN_EXPIRED",
                message=(
                    f"Token {clean_token} expired {expired_ago}s ago (at {pc['expires_at']}). "
                    "Reissue a fresh token before checking in."
                ),
                entity_type="participant_code",
                entity_id=pc["id"],
                old_state={"status": "active", "expires_at": pc["expires_at"]},
                extra={"expired_seconds_ago": expired_ago},
            )

        old_count = int(sess["checked_in_count"])
        max_seats = int(sess["max_seats"])
        if old_count >= max_seats:
            return _reject(
                conn,
                status_code=409,
                code="CAPACITY_FULL",
                message=f"Maximum seat capacity reached ({old_count}/{max_seats}) for {sess['title']}.",
                entity_type="session",
                entity_id=clean_sid,
                old_state={"checked_in_count": old_count, "max_seats": max_seats},
                extra={"checked_in_count": old_count, "max_seats": max_seats},
            )

        checkin_id = next_predictable_id(conn, "CHK", width=4)
        conn.execute(
            """
            INSERT INTO checkins (
                id, session_id, participant_code_id, participant_ref, token_code_used,
                kiosk_label, checked_in_by, checked_in_at, idempotency_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                checkin_id,
                clean_sid,
                pc["id"],
                pc["participant_ref"],
                clean_token,
                clean_kiosk,
                actor["id"],
                now_iso,
                clean_idem or None,
            ),
        )
        upd_code = conn.execute(
            "UPDATE participant_codes SET status = 'checked_in', updated_at = ? WHERE id = ? AND status = 'active'",
            (now_iso, pc["id"]),
        )
        upd_cap = conn.execute(
            """
            UPDATE session_capacities
            SET checked_in_count = checked_in_count + 1, updated_at = ?
            WHERE session_id = ? AND checked_in_count < max_seats
            """,
            (now_iso, clean_sid),
        )
        if upd_code.rowcount != 1 or upd_cap.rowcount != 1:
            raise sqlite3.IntegrityError("Concurrent capacity or token state mismatch.")

        new_count = old_count + 1
        new_version = bump_state_version(conn, now_iso)
        _append_audit(
            conn,
            action="CHECKIN_SUBMIT",
            actor=actor,
            entity_type="checkin",
            entity_id=checkin_id,
            old_state={"token_status": "active", "checked_in_count": old_count},
            new_state={
                "token_status": "checked_in",
                "checked_in_count": new_count,
                "participant_ref": pc["participant_ref"],
                "kiosk_label": clean_kiosk,
            },
            result="ACCEPTED",
            reason="Check-in verified and counted.",
            created_at=now_iso,
        )

        success_payload = {
            "ok": True,
            "code": "CHECKIN_ACCEPTED",
            "idempotent_replay": False,
            "checkin_id": checkin_id,
            "session_id": clean_sid,
            "session_title": sess["title"],
            "participant_ref": pc["participant_ref"],
            "participant_label": pc["participant_label"],
            "token_code": clean_token,
            "kiosk_label": clean_kiosk,
            "checked_in_at": now_iso,
            "checked_in_count": new_count,
            "max_seats": max_seats,
            "remaining_seats": max_seats - new_count,
            "message": f"Checked in {pc['participant_label']} ({pc['participant_ref']}) — {new_count}/{max_seats} seats filled.",
        }
        _save_idempotency(conn, 200, success_payload)

    _publish_update(
        broker,
        version=new_version or 1,
        action="CHECKIN_ACCEPTED",
        session_id=clean_sid,
        timestamp=now_iso,
    )
    return 200, success_payload


# ---------------------------------------------------------------------------
# Activity, Audit & Live Snapshot Queries (Single Connection Optimized)
# ---------------------------------------------------------------------------

def list_recent_checkins(
    db_path: str,
    *,
    session_id: str = "",
    q: str = "",
    limit: int = 40,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if session_id.strip():
        clauses.append("c.session_id = ?")
        params.append(session_id.strip().upper())

    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(LOWER(c.id) LIKE LOWER(?) OR LOWER(c.participant_ref) LIKE LOWER(?) OR LOWER(pc.participant_label) LIKE LOWER(?) OR LOWER(c.token_code_used) LIKE LOWER(?) OR LOWER(c.kiosk_label) LIKE LOWER(?))"
        )
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT c.*,
               pc.participant_label,
               s.title AS session_title,
               u.username AS checker_username,
               u.display_name AS checker_name
        FROM checkins c
        JOIN participant_codes pc ON pc.id = c.participant_code_id
        JOIN sessions s ON s.id = c.session_id
        JOIN users u ON u.id = c.checked_in_by
        {where_sql}
        ORDER BY c.checked_in_at DESC, c.id DESC
        LIMIT ?
    """
    params.append(limit)
    if conn is not None:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    with read_connection(db_path) as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def list_audit_entries(
    db_path: str,
    *,
    result: str = "",
    action: str = "",
    q: str = "",
    limit: int = 100,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if result.strip():
        clauses.append("result = ?")
        params.append(result.strip().upper())

    if action.strip():
        clauses.append("action = ?")
        params.append(action.strip().upper())

    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(LOWER(id) LIKE LOWER(?) OR LOWER(actor_username) LIKE LOWER(?) OR LOWER(entity_id) LIKE LOWER(?) OR LOWER(reason) LIKE LOWER(?) OR LOWER(new_state) LIKE LOWER(?))"
        )
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT * FROM audit_entries
        {where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT ?
    """
    params.append(limit)
    if conn is not None:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    with read_connection(db_path) as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def build_live_snapshot(
    db_path: str,
    *,
    user: dict[str, Any],
    event_id: str = "",
    session_id: str = "",
    status: str = "",
    q: str = "",
) -> dict[str, Any]:
    """Assemble role-scoped live dashboard data using a single SQLite read connection."""
    with read_connection(db_path) as conn:
        meta = get_meta_state(conn)
        has_filter = bool(event_id.strip() or status.strip() or q.strip())
        all_sessions = list_sessions_summary(db_path, conn=conn)
        sessions = (
            list_sessions_summary(db_path, event_id=event_id, status=status, q=q, conn=conn)
            if has_filter
            else all_sessions
        )

        open_sessions = sum(1 for s in all_sessions if s["status"] == "open")
        total_checked_in = sum(int(s["checked_in_count"]) for s in all_sessions)
        total_max_seats = sum(int(s["max_seats"]) for s in all_sessions)
        total_active_tokens = sum(int(s["active_tokens_count"]) for s in all_sessions)

        snapshot: dict[str, Any] = {
            "meta": {
                "state_version": meta["state_version"],
                "last_updated_at": meta["last_updated_at"],
                "server_time": utc_now_iso(),
            },
            "kpis": {
                "open_sessions": open_sessions,
                "total_sessions": len(all_sessions),
                "total_checked_in": total_checked_in,
                "total_max_seats": total_max_seats,
                "available_seats": max(0, total_max_seats - total_checked_in),
                "active_tokens": total_active_tokens,
            },
            "sessions": sessions,
        }

        if user["role"] in ("organizer", "checker"):
            snapshot["recent_checkins"] = list_recent_checkins(db_path, session_id=session_id, limit=25, conn=conn)
        if user["role"] == "organizer":
            snapshot["recent_audit"] = list_audit_entries(db_path, limit=15, conn=conn)
        if user["role"] == "participant":
            snapshot["my_passes"] = list_participant_codes(db_path, owner_user_id=user["id"], limit=50, conn=conn)

    return snapshot
