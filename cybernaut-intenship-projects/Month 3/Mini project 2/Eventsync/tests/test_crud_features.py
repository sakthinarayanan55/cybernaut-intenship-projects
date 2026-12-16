"""Tests for deleting events/sessions, editing events/sessions, batch tokens, and cancelling passes."""

from __future__ import annotations

from eventsync.db import read_connection
from eventsync.services import issue_participant_code, list_audit_entries, submit_checkin


def test_delete_session_guard_and_force_delete(app, seeded_workshop):
    org_client, org_csrf, org_user = seeded_workshop["org"]
    _chk_c, _chk_csrf, chk_user = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]
    db_path = app.config["DATABASE_PATH"]

    # Check in one participant so session has recorded attendance
    _, tok = issue_participant_code(
        db_path,
        actor=org_user,
        session_id=sid,
        participant_ref="STU-DEL1",
        participant_label="Delete Guard User",
        ttl_seconds=600,
    )
    status, _ = submit_checkin(
        db_path,
        actor=chk_user,
        session_id=sid,
        token_code=tok["token_code"],
        kiosk_label="Kiosk-1",
        idempotency_key="del-guard-1",
    )
    assert status == 200

    # Delete without force must be rejected cleanly (409)
    r_blocked = org_client.delete(
        f"/api/sessions/{sid}",
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r_blocked.status_code == 409
    assert r_blocked.get_json()["code"] == "SESSION_HAS_CHECKINS"

    # Delete with force=1 succeeds and cascades cleanly
    r_forced = org_client.delete(
        f"/api/sessions/{sid}?force=1",
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r_forced.status_code == 200
    assert r_forced.get_json()["ok"] is True

    with read_connection(db_path) as conn:
        assert conn.execute("SELECT 1 FROM sessions WHERE id = ?", (sid,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM checkins WHERE session_id = ?", (sid,)).fetchone() is None

    audits = list_audit_entries(db_path, result="ACCEPTED", action="SESSION_DELETE")
    assert len(audits) == 1


def test_delete_event_guard_force_and_rbac(app, seeded_workshop):
    org_client, org_csrf, _org_user = seeded_workshop["org"]
    chk_client, chk_csrf, _chk_user = seeded_workshop["checker"]
    part_client, part_csrf, _part_user = seeded_workshop["participant"]
    eid = seeded_workshop["event_id"]
    sid = seeded_workshop["session_id"]

    # Checker and Participant cannot delete events or sessions
    assert chk_client.delete(f"/api/events/{eid}", headers={"X-CSRF-Token": chk_csrf}).status_code == 403
    assert part_client.delete(f"/api/sessions/{sid}", headers={"X-CSRF-Token": part_csrf}).status_code == 403

    # Event with 0 check-ins deletes cleanly without force
    r_del = org_client.delete(
        f"/api/events/{eid}",
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r_del.status_code == 200
    with read_connection(app.config["DATABASE_PATH"]) as conn:
        assert conn.execute("SELECT 1 FROM events WHERE id = ?", (eid,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM sessions WHERE event_id = ?", (eid,)).fetchone() is None


def test_edit_event_and_session_metadata(app, seeded_workshop):
    org_client, org_csrf, _org = seeded_workshop["org"]
    eid = seeded_workshop["event_id"]
    sid = seeded_workshop["session_id"]

    r_evt = org_client.patch(
        f"/api/events/{eid}",
        json={"title": "Updated Tech Summit", "venue": "Main Hall", "status": "upcoming"},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r_evt.status_code == 200

    r_ses = org_client.patch(
        f"/api/sessions/{sid}",
        json={"title": "Updated Workshop", "room": "Room 404", "max_seats": 45, "version": 1},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r_ses.status_code == 200
    assert r_ses.get_json()["max_seats"] == 45


def test_batch_issue_tokens_and_participant_cancel_pass(app, seeded_workshop):
    org_client, org_csrf, _org = seeded_workshop["org"]
    part_client, part_csrf, _part = seeded_workshop["participant"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    # Organizer batch issues 3 walk-in tokens
    r_batch = org_client.post(
        "/api/tokens/batch",
        json={"session_id": sid, "ref_prefix": "WLK-", "start_number": 101, "count": 3, "ttl_seconds": 600},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r_batch.status_code == 201
    assert len(r_batch.get_json()["issued"]) == 3

    # Participant registers and cancels pass before check-in
    r_reg = part_client.post(
        "/api/passes/register",
        json={"session_id": sid},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert r_reg.status_code == 201
    code_id = r_reg.get_json()["code_id"]
    token_code = r_reg.get_json()["token_code"]

    r_cancel = part_client.delete(
        f"/api/passes/{code_id}",
        headers={"X-CSRF-Token": part_csrf},
    )
    assert r_cancel.status_code == 200

    # Participant registers again cleanly after cancelling
    r_reg2 = part_client.post(
        "/api/passes/register",
        json={"session_id": sid},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert r_reg2.status_code == 201
    code_id_2 = r_reg2.get_json()["code_id"]
    token_code_2 = r_reg2.get_json()["token_code"]
    assert token_code_2 != token_code

    # Once checked in, cancelling must be blocked (409)
    assert chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": token_code_2},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "cancel-lock-1"},
    ).status_code == 200

    r_cancel_locked = part_client.delete(
        f"/api/passes/{code_id_2}",
        headers={"X-CSRF-Token": part_csrf},
    )
    assert r_cancel_locked.status_code == 409
