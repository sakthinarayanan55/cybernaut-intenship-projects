"""Authentication, password hashing, CSRF, PII guard, and RBAC bypass tests."""

from __future__ import annotations

from eventsync.db import read_connection
from eventsync.services import issue_participant_code, list_audit_entries
from tests.conftest import extract_csrf, make_logged_in_client


def test_password_is_hashed_not_plaintext(app, seeded_workshop):
    with read_connection(app.config["DATABASE_PATH"]) as conn:
        rows = conn.execute("SELECT username, password_hash FROM users").fetchall()
    assert len(rows) == 3
    for row in rows:
        assert row["password_hash"] != "StrongTestPass!99"
        assert ":" in row["password_hash"]


def test_unauthenticated_access_blocked(app):
    client = app.test_client()
    assert client.get("/").status_code == 302
    assert client.get("/kiosk").status_code == 302
    assert client.get("/api/live/snapshot").status_code == 401
    assert client.get("/api/stream?once=1").status_code == 401


def test_csrf_rejection_and_audit(app, seeded_workshop):
    chk_client, _csrf, _user = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]

    resp = chk_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": "EVS-XXXXXX"},
    )
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "CSRF_FAILED"

    denied = list_audit_entries(app.config["DATABASE_PATH"], result="DENIED", action="CSRF_VALIDATION")
    assert len(denied) >= 1


def test_rbac_prevents_direct_url_and_api_bypass(app, seeded_workshop):
    part_client, part_csrf, _part = seeded_workshop["participant"]
    chk_client, chk_csrf, _chk = seeded_workshop["checker"]
    sid = seeded_workshop["session_id"]
    eid = seeded_workshop["event_id"]

    # Participant blocked from Kiosk, Sessions, Tokens, Audit, Export, and Organizer APIs
    for path in ("/kiosk", "/sessions", "/tokens", "/audit", "/export/checkins.csv"):
        r = part_client.get(path)
        assert r.status_code == 403, f"Expected 403 for participant GET {path}"

    r_api_chk = part_client.post(
        "/api/checkin",
        json={"session_id": sid, "token_code": "EVS-222222"},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert r_api_chk.status_code == 403

    r_api_tok = part_client.post(
        "/api/tokens/issue",
        json={"session_id": sid, "participant_ref": "STU-9001", "participant_label": "Test Student"},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert r_api_tok.status_code == 403

    # Checker blocked from Organizer-only views and endpoints
    for path in ("/sessions", "/tokens", "/audit", "/export/checkins.csv"):
        r = chk_client.get(path)
        assert r.status_code == 403, f"Expected 403 for checker GET {path}"

    r_ses = chk_client.post(
        "/api/sessions",
        json={
            "event_id": eid,
            "title": "Unauthorized Session",
            "room": "R1",
            "starts_at": "2026-12-15 14:00",
            "ends_at": "2026-12-15 15:00",
            "max_seats": 10,
        },
        headers={"X-CSRF-Token": chk_csrf},
    )
    assert r_ses.status_code == 403

    denied = list_audit_entries(app.config["DATABASE_PATH"], result="DENIED", action="UNAUTHORIZED_ACCESS")
    assert len(denied) >= 6


def test_participant_cannot_reissue_other_users_token(app, seeded_workshop):
    org_client, org_csrf, org_user = seeded_workshop["org"]
    part_client, part_csrf, _part = seeded_workshop["participant"]
    sid = seeded_workshop["session_id"]

    _, other_code = issue_participant_code(
        app.config["DATABASE_PATH"],
        actor=org_user,
        session_id=sid,
        participant_ref="STU-5555",
        participant_label="Other Attendee",
        ttl_seconds=600,
        owner_user_id=None,
    )
    resp = part_client.post(
        f"/api/tokens/{other_code['code_id']}/reissue",
        json={"ttl_seconds": 600},
        headers={"X-CSRF-Token": part_csrf},
    )
    assert resp.status_code == 403


def test_privacy_guard_rejects_email_and_phone_pii(app, seeded_workshop):
    org_client, org_csrf, _org = seeded_workshop["org"]
    sid = seeded_workshop["session_id"]

    r1 = org_client.post(
        "/api/tokens/issue",
        json={
            "session_id": sid,
            "participant_ref": "STU-3001",
            "participant_label": "student@example.com",
            "ttl_seconds": 600,
        },
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r1.status_code == 400

    r2 = org_client.post(
        "/api/tokens/issue",
        json={
            "session_id": sid,
            "participant_ref": "9876543210",
            "participant_label": "Valid Alias",
            "ttl_seconds": 600,
        },
        headers={"X-CSRF-Token": org_csrf},
    )
    assert r2.status_code == 400


def test_any_password_allowed_and_account_password_change(app):
    client = app.test_client()
    reg_page = client.get("/login")
    csrf = extract_csrf(reg_page.get_data(as_text=True))

    # Register using a short 4-character password (no 8-char restriction)
    r_reg = client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "display_name": "Short Pass User",
            "username": "short_pw_user",
            "role": "participant",
            "password": "1234",
        },
        follow_redirects=True,
    )
    assert r_reg.status_code == 200
    assert b"Short Pass User" in r_reg.data
    new_csrf = extract_csrf(r_reg.get_data(as_text=True))

    # Wrong current password rejected
    r_bad = client.post(
        "/account",
        data={
            "csrf_token": new_csrf,
            "display_name": "Short Pass User",
            "current_password": "wrong",
            "new_password": "abc",
        },
        follow_redirects=True,
    )
    assert b"Current password is incorrect." in r_bad.data

    # Valid current password updates to any new password
    r_ok = client.post(
        "/account",
        data={
            "csrf_token": new_csrf,
            "display_name": "Updated Pass User",
            "current_password": "1234",
            "new_password": "xy",
        },
        follow_redirects=True,
    )
    assert b"Password and profile updated." in r_ok.data

    # Sign out and sign back in with new password 'xy'
    client.post("/logout", data={"csrf_token": new_csrf})
    login_csrf = extract_csrf(client.get("/login").get_data(as_text=True))
    r_login = client.post(
        "/login",
        data={"csrf_token": login_csrf, "username": "short_pw_user", "password": "xy"},
        follow_redirects=True,
    )
    assert r_login.status_code == 200
    assert b"Updated Pass User" in r_login.data


def test_public_registration_is_participant_only_and_blocks_escalation(app):
    client = app.test_client()
    html = client.get("/login?tab=register").get_data(as_text=True)
    assert 'id="reg-role"' not in html
    assert '<option value="organizer">' not in html
    assert '<option value="checker">' not in html
    assert "Public registration creates Participant accounts only." in html
    assert 'data-autofill-user="sakthiorg"' in html
    assert 'data-autofill-pass="23456"' in html
    assert 'data-autofill-user="sakthichecker"' in html

    csrf = extract_csrf(html)
    for blocked_role in ("organizer", "checker"):
        resp = client.post(
            "/register",
            data={
                "csrf_token": csrf,
                "display_name": "Rogue User",
                "username": f"rogue_{blocked_role}",
                "role": blocked_role,
                "password": "pw",
            },
        )
        assert resp.status_code == 403

    denied = list_audit_entries(app.config["DATABASE_PATH"], result="DENIED", action="ROLE_ESCALATION_BLOCKED")
    assert len(denied) == 2

    with read_connection(app.config["DATABASE_PATH"]) as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 0


def test_builtin_organizer_and_checker_accounts_always_work(monkeypatch, tmp_path):
    from eventsync import create_app

    for env_key in ("DATABASE_URL", "POSTGRES_URL", "TURSO_DATABASE_URL", "SEED_ORGANIZER_PASSWORD", "SEED_CHECKER_PASSWORD", "VERCEL"):
        monkeypatch.delenv(env_key, raising=False)

    db_file = tmp_path / "builtin_staff.db"
    live_app = create_app({"DATABASE_PATH": str(db_file), "SECRET_KEY": "builtin-test-secret"})

    # Built-in Organizer logs in cleanly
    c_org = live_app.test_client()
    csrf_org = extract_csrf(c_org.get("/login").get_data(as_text=True))
    r_org = c_org.post(
        "/login",
        data={"csrf_token": csrf_org, "username": "sakthiorg", "password": "23456"},
        follow_redirects=True,
    )
    assert r_org.status_code == 200
    assert b"Sakthi Organizer" in r_org.data

    # Built-in Checker logs in cleanly
    c_chk = live_app.test_client()
    csrf_chk = extract_csrf(c_chk.get("/login").get_data(as_text=True))
    r_chk = c_chk.post(
        "/login",
        data={"csrf_token": csrf_chk, "username": "sakthichecker", "password": "23456"},
        follow_redirects=True,
    )
    assert r_chk.status_code == 200
    assert b"Sakthi Checker" in r_chk.data

    # Custom password change via /account is preserved across subsequent app restarts
    new_org_csrf = extract_csrf(r_org.get_data(as_text=True))
    r_pw = c_org.post(
        "/account",
        data={
            "csrf_token": new_org_csrf,
            "display_name": "Sakthi Organizer",
            "current_password": "23456",
            "new_password": "CustomOrgPass!9",
        },
        follow_redirects=True,
    )
    assert b"Password and profile updated." in r_pw.data

    restarted_app = create_app({"DATABASE_PATH": str(db_file), "SECRET_KEY": "builtin-test-secret"})
    c_org2 = restarted_app.test_client()
    csrf_org2 = extract_csrf(c_org2.get("/login").get_data(as_text=True))
    r_custom = c_org2.post(
        "/login",
        data={"csrf_token": csrf_org2, "username": "sakthiorg", "password": "CustomOrgPass!9"},
        follow_redirects=True,
    )
    assert r_custom.status_code == 200
    assert b"Sakthi Organizer" in r_custom.data
