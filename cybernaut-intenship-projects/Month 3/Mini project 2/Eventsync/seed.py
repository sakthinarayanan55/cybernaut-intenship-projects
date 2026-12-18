"""Reproducible sample data seeder for EventSync - Live Workshop Check-In.

Initializes built-in Organizer & Checker staff accounts (using environment
overrides when provided or built-in defaults) plus sample workshop records.
"""

from __future__ import annotations

import argparse
import os
import secrets
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

from eventsync.db import (
    bump_state_version,
    get_database_backend,
    init_database,
    resolve_database_target,
    utc_now,
    utc_now_iso,
    write_transaction,
)
from eventsync.services import (
    BUILTIN_STAFF_ACCOUNTS,
    authenticate_user,
    create_event,
    create_session,
    create_user,
    ensure_builtin_staff_accounts,
    issue_participant_code,
    revoke_participant_token,
    submit_checkin,
)

BASE_DIR = Path(__file__).resolve().parent


def seed_database(
    db_path: str | Path,
    *,
    passwords: dict[str, str] | None = None,
    write_local_summary: bool = True,
) -> dict[str, object]:
    """Initialize schema and populate realistic workshop seed records if empty."""
    db_path_str = str(db_path)
    init_database(db_path_str)

    pw_map = dict(passwords or {})
    generated_creds: dict[str, dict[str, str]] = {}

    default_pw_map = {spec["role"]: spec["default_password"] for spec in BUILTIN_STAFF_ACCOUNTS}
    default_pw_map["participant"] = "Participant@2026"

    def _resolve_pw(role_key: str, env_name: str) -> str:
        if role_key in pw_map and pw_map[role_key]:
            return pw_map[role_key]
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            return env_val
        return default_pw_map[role_key]

    ensured_staff = ensure_builtin_staff_accounts(db_path_str, passwords=pw_map)
    for spec in BUILTIN_STAFF_ACCOUNTS:
        r_key = spec["role"]
        info = ensured_staff[r_key]
        generated_creds[r_key] = {
            "username": info["username"],
            "password": _resolve_pw(r_key, spec["env_pass"]),
            "display_name": info["display_name"],
        }

    account_specs = [
        ("participant", "student_alex", "Alex Menon", "SEED_PARTICIPANT_PASSWORD"),
    ]

    users_by_role: dict[str, dict] = {
        "organizer": ensured_staff["organizer"],
        "checker": ensured_staff["checker"],
    }
    for role, uname, dname, env_var in account_specs:
        pw = _resolve_pw(role, env_var)
        ok, _msg, user_obj = create_user(
            db_path_str,
            username=uname,
            display_name=dname,
            password=pw,
            role=role,
        )
        if ok and user_obj:
            users_by_role[role] = user_obj
            generated_creds[role] = {"username": uname, "password": pw, "display_name": dname}
        else:
            _, _, existing = authenticate_user(db_path_str, uname, pw)
            if existing:
                users_by_role[role] = existing

    organizer = users_by_role.get("organizer")
    checker = users_by_role.get("checker")
    participant = users_by_role.get("participant")

    if not organizer or not checker or not participant:
        return {"seeded": False, "reason": "Accounts already exist; skipped duplicate seeding."}

    # Check if events already exist to keep seeder idempotent
    from eventsync.services import list_events

    if list_events(db_path_str):
        return {"seeded": False, "reason": "Events already populated."}

    now_dt = utc_now()
    today_str = now_dt.strftime("%Y-%m-%d")

    _, evt_res = create_event(
        db_path_str,
        actor=organizer,
        title="Campus Tech Workshop Series",
        venue="Innovation Auditorium & Labs",
        event_date=today_str,
        description="Hands-on student engineering workshops with live hall check-ins.",
        status="live",
    )
    event_id = evt_res["event_id"]

    sessions_spec = [
        ("Applied Flask Architecture", "Backend Lab", "Hall A - Lab 101", "09:30", "11:30", 30, "open"),
        ("Real-Time Web & SSE Patterns", "Web Systems", "Hall B - Studio 2", "13:00", "15:00", 24, "open"),
        ("Cloud Reliability Sprint", "DevOps Track", "Room 304", "15:30", "17:00", 20, "paused"),
    ]
    created_sessions: list[str] = []
    for title, track, room, st, en, seats, s_status in sessions_spec:
        _, s_res = create_session(
            db_path_str,
            actor=organizer,
            event_id=event_id,
            title=title,
            track=track,
            room=room,
            starts_at=f"{today_str} {st}",
            ends_at=f"{today_str} {en}",
            max_seats=seats,
            status=s_status,
        )
        created_sessions.append(s_res["session_id"])

    ses1, ses2, _ses3 = created_sessions

    # Issue participant's own active pass for SES-001
    _, p_pass = issue_participant_code(
        db_path_str,
        actor=participant,
        session_id=ses1,
        participant_ref=participant["participant_ref"],
        participant_label=participant["display_name"],
        ttl_seconds=600,
        owner_user_id=participant["id"],
    )

    # Issue additional synthetic student codes (active, checked-in, expired-20s-ago, revoked)
    _, c2 = issue_participant_code(
        db_path_str,
        actor=organizer,
        session_id=ses1,
        participant_ref="STU-1010",
        participant_label="Diya Sharma",
        ttl_seconds=600,
    )
    submit_checkin(
        db_path_str,
        actor=checker,
        session_id=ses1,
        token_code=c2["token_code"],
        kiosk_label="Kiosk-North",
        idempotency_key="seed-chk-1010",
    )

    _, c3 = issue_participant_code(
        db_path_str,
        actor=organizer,
        session_id=ses1,
        participant_ref="STU-1011",
        participant_label="Kabir Patel",
        ttl_seconds=600,
    )
    submit_checkin(
        db_path_str,
        actor=checker,
        session_id=ses1,
        token_code=c3["token_code"],
        kiosk_label="Kiosk-North",
        idempotency_key="seed-chk-1011",
    )

    _, c4 = issue_participant_code(
        db_path_str,
        actor=organizer,
        session_id=ses2,
        participant_ref="STU-1012",
        participant_label="Neha Rao",
        ttl_seconds=900,
    )

    # Revoked code example
    _, c5 = issue_participant_code(
        db_path_str,
        actor=organizer,
        session_id=ses1,
        participant_ref="STU-1013",
        participant_label="Vikram Das",
        ttl_seconds=600,
    )
    revoke_participant_token(
        db_path_str,
        actor=organizer,
        code_id=c5["code_id"],
        reason="Participant switched to afternoon track.",
    )

    # Code that expired 20 seconds ago (ready for immediate expiry verification)
    _, c_exp = issue_participant_code(
        db_path_str,
        actor=organizer,
        session_id=ses1,
        participant_ref="STU-1014",
        participant_label="Ananya Iyer",
        ttl_seconds=60,
    )
    expired_at = (now_dt - timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    issued_past = (now_dt - timedelta(seconds=80)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    with write_transaction(db_path_str) as conn:
        conn.execute(
            "UPDATE participant_codes SET issued_at = ?, expires_at = ? WHERE id = ?",
            (issued_past, expired_at, c_exp["code_id"]),
        )
        bump_state_version(conn, utc_now_iso())

    if write_local_summary and generated_creds:
        out_file = BASE_DIR / "instance" / "local_demo_accounts.txt"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "EventSync Local Seeded Accounts (not committed to git)",
            "------------------------------------------------------",
        ]
        for role, info in generated_creds.items():
            lines.append(f"{role.title():12s} | username: {info['username']:16s} | password: {info['password']}")
        lines.append("")
        lines.append(f"Sample Participant Token (active): {p_pass['token_code']} (Session {ses1})")
        lines.append(f"Sample Expired Token (20s ago):    {c_exp['token_code']} (Session {ses1})")
        lines.append(f"Sample Revoked Token:              {c5['token_code']} (Session {ses1})")
        lines.append(f"Sample SES-002 Active Token:       {c4['token_code']} (Session {ses2})")
        out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "seeded": True,
        "event_id": event_id,
        "sessions": created_sessions,
        "credentials": generated_creds,
    }


def main() -> None:
    load_dotenv(BASE_DIR / ".env")
    parser = argparse.ArgumentParser(description="Seed EventSync database with synthetic workshop data.")
    parser.add_argument("--db", default="")
    args = parser.parse_args()

    db_target = resolve_database_target(BASE_DIR, args.db or None)
    is_sqlite = get_database_backend(db_target) == "sqlite"
    result = seed_database(db_target, write_local_summary=is_sqlite)
    if result.get("seeded"):
        print("EventSync database initialized and seeded cleanly.")
        print(f"Event: {result['event_id']}, Sessions: {', '.join(result['sessions'])}")
        creds = result.get("credentials", {})
        if isinstance(creds, dict):
            for role, info in creds.items():
                print(f"  [{role}] username={info['username']} password={info['password']}")
        if is_sqlite:
            print(f"Saved local reference to {BASE_DIR / 'instance' / 'local_demo_accounts.txt'}")
    else:
        print(f"Seed skipped: {result.get('reason')}")


if __name__ == "__main__":
    main()
