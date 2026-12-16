"""Concurrency race, idempotency replay, and optimistic locking tests."""

from __future__ import annotations

import threading

from eventsync.db import read_connection
from eventsync.services import issue_participant_code, submit_checkin, update_session_controls


def test_idempotency_key_replay_and_mismatch(app, seeded_workshop):
    _org_c, _org_csrf, org_user = seeded_workshop["org"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    _, tok = issue_participant_code(
        app.config["DATABASE_PATH"],
        actor=org_user,
        session_id=sid,
        participant_ref="STU-4001",
        participant_label="Retry User",
        ttl_seconds=600,
    )

    first = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tok["token_code"], "kiosk_label": "Kiosk-1"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "same-retry-key"},
    )
    assert first.status_code == 200
    assert first.get_json()["idempotent_replay"] is False

    # Exact retry with same key -> returns stored 200 replay, count stays 1
    replay = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tok["token_code"], "kiosk_label": "Kiosk-1"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "same-retry-key"},
    )
    assert replay.status_code == 200
    assert replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["checkin_id"] == first.get_json()["checkin_id"]

    # Reusing the same idempotency key for a different token -> 409 mismatch
    mismatch = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": "EVS-OTHER9", "kiosk_label": "Kiosk-1"},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "same-retry-key"},
    )
    assert mismatch.status_code == 409
    assert mismatch.get_json()["code"] == "IDEMPOTENCY_MISMATCH"


def test_concurrent_two_kiosks_same_token_produces_one_count(app, seeded_workshop):
    _org_c, _org_csrf, org_user = seeded_workshop["org"]
    _chk_c, _chk_csrf, chk_user = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]
    db_path = app.config["DATABASE_PATH"]

    _, tok = issue_participant_code(
        db_path,
        actor=org_user,
        session_id=sid,
        participant_ref="STU-4002",
        participant_label="Concurrent Attendee",
        ttl_seconds=600,
    )

    num_threads = 6
    barrier = threading.Barrier(num_threads)
    outcomes: list[tuple[int, dict]] = []
    lock = threading.Lock()

    def worker(idx: int):
        barrier.wait()
        status, payload = submit_checkin(
            db_path,
            actor=chk_user,
            session_id=sid,
            token_code=tok["token_code"],
            kiosk_label=f"Kiosk-{idx}",
            idempotency_key=f"concurrent-kiosk-{idx}",
            broker=app.extensions["sse_broker"],
        )
        with lock:
            outcomes.append((status, payload))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    accepted = [o for o in outcomes if o[0] == 200]
    conflicts = [o for o in outcomes if o[0] == 409 and o[1]["code"] == "DUPLICATE_CHECKIN"]
    assert len(accepted) == 1
    assert len(conflicts) == num_threads - 1

    with read_connection(db_path) as conn:
        cap = conn.execute("SELECT checked_in_count FROM session_capacities WHERE session_id = ?", (sid,)).fetchone()
        cnt = conn.execute("SELECT COUNT(*) AS c FROM checkins WHERE session_id = ?", (sid,)).fetchone()
    assert cap["checked_in_count"] == 1
    assert cnt["c"] == 1


def test_concurrent_last_seat_race_across_four_participants(app, seeded_workshop):
    _org_c, _org_csrf, org_user = seeded_workshop["org"]
    _chk_c, _chk_csrf, chk_user = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]
    db_path = app.config["DATABASE_PATH"]

    # Set max_seats = 1
    status, _ = update_session_controls(
        db_path,
        actor=org_user,
        session_id=sid,
        new_max_seats=1,
        expected_version=1,
    )
    assert status == 200

    tokens = []
    for i in range(4):
        _, t = issue_participant_code(
            db_path,
            actor=org_user,
            session_id=sid,
            participant_ref=f"STU-RACE{i}",
            participant_label=f"Racer {i}",
            ttl_seconds=600,
        )
        tokens.append(t["token_code"])

    barrier = threading.Barrier(4)
    outcomes: list[tuple[int, dict]] = []
    lock = threading.Lock()

    def race_worker(idx: int):
        barrier.wait()
        s_code, payload = submit_checkin(
            db_path,
            actor=chk_user,
            session_id=sid,
            token_code=tokens[idx],
            kiosk_label=f"Gate-{idx}",
            idempotency_key=f"race-{idx}",
        )
        with lock:
            outcomes.append((s_code, payload))

    threads = [threading.Thread(target=race_worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(1 for s, _ in outcomes if s == 200) == 1
    assert sum(1 for s, p in outcomes if s == 409 and p["code"] == "CAPACITY_FULL") == 3

    with read_connection(db_path) as conn:
        cap = conn.execute("SELECT checked_in_count FROM session_capacities WHERE session_id = ?", (sid,)).fetchone()
        cnt = conn.execute("SELECT COUNT(*) AS c FROM checkins WHERE session_id = ?", (sid,)).fetchone()
    assert cap["checked_in_count"] == 1
    assert cnt["c"] == 1


def test_optimistic_locking_rejects_stale_session_update(app, seeded_workshop):
    org_client, org_csrf, _org_user = seeded_workshop["org"]
    sid = seeded_workshop["session_id"]

    r1 = org_client.post(
        f"/api/sessions/{sid}",
        json={"max_seats": 40, "version": 1},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r1.status_code == 200
    assert r1.get_json()["version"] == 2

    # Second request using stale version=1 must be rejected
    r2 = org_client.post(
        f"/api/sessions/{sid}",
        json={"max_seats": 10, "version": 1},
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r2.status_code == 409
    assert r2.get_json()["code"] == "STALE_VERSION"
