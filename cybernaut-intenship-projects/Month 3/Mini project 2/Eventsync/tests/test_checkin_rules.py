"""Business rules tests: expired codes, 20s-ago expiry, revoked codes, invalid sessions, capacity limits, double scan."""

from __future__ import annotations

from datetime import timedelta

from eventsync.db import read_connection, utc_now, write_transaction
from eventsync.services import create_session, issue_participant_code


def test_valid_registration_checkin_and_double_scan_prevention(app, seeded_workshop):
    part_client, part_csrf, _part = seeded_workshop["participant"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    # Participant registers for session
    reg = part_client.post(
        "/api/passes/register",
        json={"session_id": sid},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert reg.status_code == 201
    token = reg.get_json()["token_code"]

    # Checker checks participant in
    chk1 = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": token, "kiosk_label": "Kiosk-A"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "k1"},
    )
    assert chk1.status_code == 200
    assert chk1.get_json()["checked_in_count"] == 1
    assert chk1.get_json()["remaining_seats"] == 1

    # Duplicate scan from another kiosk (new idempotency key) must fail with 409 and NOT increment count
    chk2 = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": token, "kiosk_label": "Kiosk-B"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "k2"},
    )
    assert chk2.status_code == 409
    assert chk2.get_json()["code"] == "DUPLICATE_CHECKIN"

    with read_connection(app.config["DATABASE_PATH"]) as conn:
        cap = conn.execute("SELECT checked_in_count FROM session_capacities WHERE session_id = ?", (sid,)).fetchone()
        cnt = conn.execute("SELECT COUNT(*) AS c FROM checkins WHERE session_id = ?", (sid,)).fetchone()
    assert cap["checked_in_count"] == 1
    assert cnt["c"] == 1


def test_code_expired_20_seconds_ago_is_rejected_and_reissuable(app, seeded_workshop):
    org_client, org_csrf, org_user = seeded_workshop["org"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    _, issued = issue_participant_code(
        app.config["DATABASE_PATH"],
        actor=org_user,
        session_id=sid,
        participant_ref="STU-2001",
        participant_label="Expired Demo User",
        ttl_seconds=60,
    )
    past_exp = (utc_now() - timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    with write_transaction(app.config["DATABASE_PATH"]) as conn:
        conn.execute("UPDATE participant_codes SET expires_at = ? WHERE id = ?", (past_exp, issued["code_id"]))

    res = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": issued["token_code"], "kiosk_label": "Kiosk-A"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "exp-1"},
    )
    assert res.status_code == 410
    data = res.get_json()
    assert data["code"] == "TOKEN_EXPIRED"
    assert data["expired_seconds_ago"] >= 20

    # Reissue fresh token and verify check-in now succeeds
    reissue = org_client.post(
        f"/api/tokens/{issued['code_id']}/reissue",
        json={"ttl_seconds": 300},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert reissue.status_code == 200
    fresh_token = reissue.get_json()["token_code"]
    assert fresh_token != issued["token_code"]

    ok_res = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": fresh_token, "kiosk_label": "Kiosk-A"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "exp-2"},
    )
    assert ok_res.status_code == 200
    assert ok_res.get_json()["checked_in_count"] == 1


def test_revoked_token_and_invalid_or_paused_session_rejected(app, seeded_workshop):
    org_client, org_csrf, org_user = seeded_workshop["org"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]
    eid = seeded_workshop["event_id"]

    _, tok = issue_participant_code(
        app.config["DATABASE_PATH"],
        actor=org_user,
        session_id=sid,
        participant_ref="STU-2002",
        participant_label="Revoke Target",
        ttl_seconds=300,
    )
    rev = org_client.post(
        f"/api/tokens/{tok['code_id']}/revoke",
        json={"reason": "No longer attending"},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert rev.status_code == 200

    res_rev = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tok["token_code"]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "rev-1"},
    )
    assert res_rev.status_code == 403
    assert res_rev.get_json()["code"] == "TOKEN_REVOKED"

    # Invalid session ID
    res_bad_ses = chk_client.post(
        "/api/checkin",
        json={"session_id": "SES-999", "token_code": tok["token_code"]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "bad-ses"},
    )
    assert res_bad_ses.status_code == 404
    assert res_bad_ses.get_json()["code"] == "INVALID_SESSION"

    # Wrong session / token mismatch
    _, ses2 = create_session(
        app.config["DATABASE_PATH"],
        actor=org_user,
        event_id=eid,
        title="Second Track",
        track="AI",
        room="Lab B",
        starts_at="2026-12-15 13:00",
        ends_at="2026-12-15 14:00",
        max_seats=10,
        status="open",
    )
    _, tok_other = issue_participant_code(
        app.config["DATABASE_PATH"],
        actor=org_user,
        session_id=ses2["session_id"],
        participant_ref="STU-2003",
        participant_label="Other Track User",
        ttl_seconds=300,
    )
    res_mismatch = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tok_other["token_code"]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "mis-1"},
    )
    assert res_mismatch.status_code == 409
    assert res_mismatch.get_json()["code"] == "TOKEN_SESSION_MISMATCH"

    # Pause session -> check-in rejected
    upd = org_client.post(
        f"/api/sessions/{ses2['session_id']}",
        json={"status": "paused", "version": 1},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert upd.status_code == 200

    res_paused = chk_client.post(
        "/api/checkin",
        json={"session_id": ses2["session_id"], "token_code": tok_other["token_code"]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "paused-1"},
    )
    assert res_paused.status_code == 409
    assert res_paused.get_json()["code"] == "SESSION_NOT_OPEN"


def test_maximum_seat_capacity_and_capacity_floor_guard(app, seeded_workshop):
    org_client, org_csrf, org_user = seeded_workshop["org"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]  # max_seats = 2

    tokens = []
    for idx in range(3):
        _, t = issue_participant_code(
            app.config["DATABASE_PATH"],
            actor=org_user,
            session_id=sid,
            participant_ref=f"STU-300{idx}",
            participant_label=f"Student {idx}",
            ttl_seconds=600,
        )
        tokens.append(t["token_code"])

    assert chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tokens[0]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "cap-0"},
    ).status_code == 200

    assert chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tokens[1]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "cap-1"},
    ).status_code == 200

    # 3rd attendee blocked by max_seats = 2
    r3 = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tokens[2]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "cap-2"},
    )
    assert r3.status_code == 409
    assert r3.get_json()["code"] == "CAPACITY_FULL"

    # Organizer cannot lower max_seats below 2
    shrink = org_client.post(
        f"/api/sessions/{sid}",
        json={"max_seats": 1, "version": 1},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert shrink.status_code == 409
    assert shrink.get_json()["code"] == "CAPACITY_BELOW_CHECKINS"
