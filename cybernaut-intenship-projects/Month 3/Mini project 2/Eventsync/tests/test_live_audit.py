"""Server-side filtering, audit log, SSE live state freshness, CSV safety, error pages, and seed reconciliation tests."""

from __future__ import annotations

from eventsync.db import read_connection
from eventsync.services import issue_participant_code
from seed import seed_database


def test_server_side_filters_and_empty_states(app, seeded_workshop):
    org_client, _org_csrf, _org_user = seeded_workshop["org"]

    # Matching filter
    r_match = org_client.get("/?q=Concurrent")
    assert r_match.status_code == 200
    assert b"Concurrent Flask Workshop" in r_match.data

    # Non-matching filter shows clean empty state
    r_empty = org_client.get("/?q=NoSuchSessionXYZ")
    assert r_empty.status_code == 200
    assert b"No sessions match these filters" in r_empty.data


def test_sse_stream_and_live_version_freshness_across_clients(app, seeded_workshop):
    part_client, part_csrf, _part = seeded_workshop["participant"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    # Initial SSE connected frame
    sse1 = part_client.get("/api/stream?once=1")
    assert sse1.status_code == 200
    assert sse1.mimetype == "text/event-stream"
    body1 = sse1.get_data(as_text=True)
    assert "event: connected" in body1

    snap_before = part_client.get("/api/live/snapshot").get_json()
    v_before = snap_before["meta"]["state_version"]

    # Participant registers, checker checks in -> version must advance for both views
    reg = part_client.post(
        "/api/passes/register",
        json={"session_id": sid},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert reg.status_code == 201
    token = reg.get_json()["token_code"]

    chk = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": token},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "live-1"},
    )
    assert chk.status_code == 200

    snap_after = part_client.get("/api/live/snapshot").get_json()
    assert snap_after["meta"]["state_version"] > v_before
    assert snap_after["kpis"]["total_checked_in"] == 1
    assert snap_after["my_passes"][0]["effective_status"] == "checked_in"


def test_audit_trail_and_csv_formula_sanitization(app, seeded_workshop):
    org_client, org_csrf, org_user = seeded_workshop["org"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    _, tok = issue_participant_code(
        app.config["DATABASE_PATH"],
        actor=org_user,
        session_id=sid,
        participant_ref="STU-CSV1",
        participant_label="=SUM(1+1) Formula",
        ttl_seconds=600,
    )
    chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": tok["token_code"]},
        headers={"X-CSRF-Token": chk_csrf, "X-Idempotency-Key": "csv-1"},
    )

    csv_resp = org_client.get("/export/checkins.csv")
    assert csv_resp.status_code == 200
    csv_text = csv_resp.get_data(as_text=True)
    assert "'=SUM(1+1) Formula" in csv_text

    audit_resp = org_client.get("/api/audit?result=ACCEPTED&action=CHECKIN_SUBMIT")
    assert audit_resp.status_code == 200
    entries = audit_resp.get_json()["entries"]
    assert len(entries) >= 1
    latest = entries[0]
    assert latest["actor_username"] == "chk_test"
    assert latest["actor_role"] == "checker"
    assert '"checked_in_count": 0' in latest["old_state"]
    assert '"checked_in_count": 1' in latest["new_state"]


def test_health_and_safe_error_pages(app, seeded_workshop):
    org_client, _csrf, _u = seeded_workshop["org"]

    health = app.test_client().get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "healthy"
    assert "SECRET_KEY" not in health.get_data(as_text=True)

    not_found = org_client.get("/does-not-exist")
    assert not_found.status_code == 404
    assert b"Resource Not Found" in not_found.data


def test_all_html_views_render_cleanly(app, seeded_workshop):
    org_client, _org_csrf, _org = seeded_workshop["org"]
    chk_client, _chk_csrf, _chk = seeded_workshop["checker"]
    part_client, _part_csrf, _part = seeded_workshop["participant"]

    assert app.test_client().get("/login").status_code == 200
    for path in ("/", "/sessions", "/tokens", "/audit", "/kiosk", "/passes"):
        assert org_client.get(path).status_code == 200, f"Organizer failed on {path}"
    assert chk_client.get("/kiosk").status_code == 200
    assert part_client.get("/passes").status_code == 200


def test_seed_database_reconciles_counts_cleanly(tmp_path):
    db_file = tmp_path / "seed_verify.db"
    res = seed_database(
        db_file,
        passwords={
            "organizer": "OrgPass123!",
            "checker": "ChkPass123!",
            "participant": "PartPass123!",
        },
        write_local_summary=False,
    )
    assert res["seeded"] is True

    with read_connection(db_file) as conn:
        rows = conn.execute(
            """
            SELECT sc.session_id, sc.checked_in_count, COUNT(c.id) AS actual_count
            FROM session_capacities sc
            LEFT JOIN checkins c ON c.session_id = sc.session_id
            GROUP BY sc.session_id
            """
        ).fetchall()
    assert len(rows) == 3
    for r in rows:
        assert r["checked_in_count"] == r["actual_count"]


def test_vercel_entrypoint_and_serverless_bootstrap(monkeypatch, tmp_path):
    import tempfile
    import api.index as vercel_entry
    from eventsync import create_app

    assert vercel_entry.app is not None

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    v_app = create_app()
    assert v_app.config["DATABASE_PATH"] == str(tmp_path / "eventsync.db")
    client = v_app.test_client()
    assert client.get("/login").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/css/app.css").status_code == 200
    assert client.get("/static/js/app.js").status_code == 200
    assert (tmp_path / "eventsync.db").exists()
    login_html = client.get("/login").get_data(as_text=True)
    assert "open session(s)" in login_html
    assert ">2</strong>" in login_html
