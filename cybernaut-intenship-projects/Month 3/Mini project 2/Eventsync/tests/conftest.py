"""Shared pytest fixtures for EventSync tests."""

from __future__ import annotations

import re
import secrets
from pathlib import Path

import pytest

from eventsync import create_app
from eventsync.services import create_event, create_session, create_user

CSRF_META_RE = re.compile(r'<meta name="csrf-token" content="([^"]+)"')


@pytest.fixture()
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "test_eventsync.db")


@pytest.fixture()
def app(db_path: str):
    application = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "SECRET_KEY": secrets.token_hex(32),
            "SSE_SINGLE_SHOT": True,
            "DEFAULT_TOKEN_TTL_SECONDS": 600,
        }
    )
    return application


def extract_csrf(html: str) -> str:
    match = CSRF_META_RE.search(html)
    assert match is not None, "Expected CSRF token meta tag in HTML response"
    return match.group(1)


def make_logged_in_client(app, *, role: str, username: str, display_name: str):
    pw = "StrongTestPass!99"
    ok, msg, user = create_user(
        app.config["DATABASE_PATH"],
        username=username,
        display_name=display_name,
        password=pw,
        role=role,
    )
    assert ok, msg

    client = app.test_client()
    login_page = client.get("/login")
    csrf = extract_csrf(login_page.get_data(as_text=True))
    resp = client.post(
        "/login",
        data={"csrf_token": csrf, "username": username, "password": pw},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    new_csrf = extract_csrf(resp.get_data(as_text=True))
    return client, new_csrf, user


@pytest.fixture()
def seeded_workshop(app):
    org_client, org_csrf, org_user = make_logged_in_client(
        app, role="organizer", username="org_test", display_name="Org Lead"
    )
    chk_client, chk_csrf, chk_user = make_logged_in_client(
        app, role="checker", username="chk_test", display_name="Checker One"
    )
    part_client, part_csrf, part_user = make_logged_in_client(
        app, role="participant", username="part_test", display_name="Participant One"
    )

    _, evt = create_event(
        app.config["DATABASE_PATH"],
        actor=org_user,
        title="Test Tech Summit",
        venue="Hall 1",
        event_date="2026-12-15",
        broker=app.extensions["sse_broker"],
    )
    _, ses = create_session(
        app.config["DATABASE_PATH"],
        actor=org_user,
        event_id=evt["event_id"],
        title="Concurrent Flask Workshop",
        track="Backend",
        room="Lab A",
        starts_at="2026-12-15 10:00",
        ends_at="2026-12-15 12:00",
        max_seats=2,
        status="open",
        broker=app.extensions["sse_broker"],
    )

    return {
        "org": (org_client, org_csrf, org_user),
        "checker": (chk_client, chk_csrf, chk_user),
        "participant": (part_client, part_csrf, part_user),
        "event_id": evt["event_id"],
        "session_id": ses["session_id"],
    }
