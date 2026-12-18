"""Tests for cross-device persistence, PostgreSQL/Turso backends, and multi-client login."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import types
from pathlib import Path

from eventsync import create_app
from eventsync.db import (
    CompatRow,
    _parse_postgres_connect_kwargs,
    _TursoConnection,
    get_database_backend,
    get_or_create_app_setting,
    init_database,
    is_ephemeral_vercel_db,
    resolve_database_target,
    resolve_turso_auth_token,
    sqlite_placeholders_to_pg,
)
from eventsync.services import authenticate_user, create_user, list_sessions_summary
from migrations import _prepare_statement_for_backend, split_sql_statements
from tests.conftest import extract_csrf


def test_remote_database_target_resolution_priority(monkeypatch, tmp_path):
    for key in (
        "EVENTSYNC_DATABASE_URL",
        "DATABASE_URL",
        "POSTGRES_URL",
        "POSTGRES_PRISMA_URL",
        "POSTGRES_URL_NON_POOLING",
        "NEON_DATABASE_URL",
        "TURSO_DATABASE_URL",
        "DATABASE_PATH",
        "VERCEL",
        "VERCEL_ENV",
    ):
        monkeypatch.delenv(key, raising=False)

    # Default local SQLite
    local_target = resolve_database_target(tmp_path)
    assert Path(local_target) == tmp_path / "instance" / "eventsync.db"
    assert get_database_backend(local_target) == "sqlite"
    assert is_ephemeral_vercel_db(local_target) is False

    # Vercel without external DB -> ephemeral SQLite
    monkeypatch.setenv("VERCEL", "1")
    vercel_tmp = resolve_database_target(tmp_path)
    assert vercel_tmp.endswith("eventsync.db")
    assert is_ephemeral_vercel_db(vercel_tmp) is True

    # Vercel Postgres / Neon -> persistent PostgreSQL (no ephemeral warning)
    pg_url = "postgresql://user:pass@ep-host.neon.tech/eventsync?sslmode=require"
    monkeypatch.setenv("POSTGRES_URL", pg_url)
    resolved_pg = resolve_database_target(tmp_path)
    assert resolved_pg == pg_url
    assert get_database_backend(resolved_pg) == "postgresql"
    assert is_ephemeral_vercel_db(resolved_pg) is False

    # Explicit DATABASE_URL overrides POSTGRES_URL when higher in priority
    turso_url = "libsql://eventsync-demo.turso.io"
    monkeypatch.setenv("DATABASE_URL", turso_url)
    resolved_turso = resolve_database_target(tmp_path)
    assert resolved_turso == turso_url
    assert get_database_backend(resolved_turso) == "turso"
    assert is_ephemeral_vercel_db(resolved_turso) is False

    # Prefixed Vercel Storage env vars (e.g. STORAGE_POSTGRES_URL) and Turso token fallback
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    prefixed_pg = "postgresql://user:pass@ep-storage.neon.tech/neondb?sslmode=disable"
    monkeypatch.setenv("STORAGE_POSTGRES_URL", prefixed_pg)
    monkeypatch.setenv("STORAGE_TURSO_AUTH_TOKEN", "prefixed-tok")
    assert resolve_database_target(tmp_path) == prefixed_pg
    assert _parse_postgres_connect_kwargs(prefixed_pg)["ssl_context"] is False
    assert resolve_turso_auth_token() == "prefixed-tok"


def test_pg_placeholder_and_ddl_translation():
    sql = "SELECT * FROM users WHERE note = 'keep ? here' AND LOWER(username) = LOWER(?) -- comment ?\n"
    pg_sql = sqlite_placeholders_to_pg(sql)
    assert "'keep ? here'" in pg_sql
    assert "LOWER(?)" not in pg_sql
    assert "LOWER(%s)" in pg_sql
    assert "-- comment ?" in pg_sql

    script = """
    PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_users_lower ON users (LOWER(username));
    """
    stmts = split_sql_statements(script)
    assert len(stmts) == 3
    assert _prepare_statement_for_backend(stmts[0], "postgresql") == ""
    ddl_users = _prepare_statement_for_backend(stmts[1], "postgresql")
    assert "COLLATE NOCASE" not in ddl_users.upper()
    assert "CREATE TABLE IF NOT EXISTS users" in ddl_users
    assert "LOWER(username)" in _prepare_statement_for_backend(stmts[2], "postgresql")


def test_compat_row_mapping_and_positional_access():
    from decimal import Decimal

    row = CompatRow(("id", "total", "ratio"), ("EVT-0001", Decimal("5"), Decimal("2.5")))
    assert row["id"] == "EVT-0001"
    assert row[0] == "EVT-0001"
    assert row["total"] == 5 and isinstance(row["total"], int)
    assert row["ratio"] == 2.5 and isinstance(row["ratio"], float)
    assert dict(row) == {"id": "EVT-0001", "total": 5, "ratio": 2.5}


def test_cross_device_case_insensitive_login_and_shared_app_secret(tmp_path):
    db_file = tmp_path / "shared_multi_instance.db"
    init_database(db_file)
    secret_a = get_or_create_app_setting(db_file, "session_secret", "fixed-shared-secret-a")
    secret_b = get_or_create_app_setting(db_file, "session_secret", "different-secret-b")
    assert secret_a == secret_b == "fixed-shared-secret-a"

    # Instance 1 (Device 1 registers user)
    app_device_1 = create_app({"TESTING": True, "DATABASE_PATH": str(db_file), "SECRET_KEY": secret_a})
    client_1 = app_device_1.test_client()
    csrf_1 = extract_csrf(client_1.get("/login").get_data(as_text=True))
    res_reg = client_1.post(
        "/register",
        data={
            "csrf_token": csrf_1,
            "display_name": "Sakthi Narayanan",
            "username": "Sakthi_Dev",
            "role": "participant",
            "password": "my-pass",
        },
        follow_redirects=True,
    )
    assert res_reg.status_code == 200
    assert b"Sakthi Narayanan" in res_reg.data

    # Duplicate differing only in case must be blocked
    ok_dup, msg_dup, _ = create_user(
        str(db_file),
        username="sakthi_dev",
        display_name="Duplicate",
        password="abc",
        role="participant",
    )
    assert ok_dup is False
    assert "taken" in msg_dup.lower() or "exists" in msg_dup.lower()

    # Instance 2 (Device 2 hits fresh server instance backed by same DB and signs in with lowercase/uppercase username)
    app_device_2 = create_app({"TESTING": True, "DATABASE_PATH": str(db_file), "SECRET_KEY": secret_b})
    client_2 = app_device_2.test_client()
    csrf_2 = extract_csrf(client_2.get("/login").get_data(as_text=True))
    res_login = client_2.post(
        "/login",
        data={"csrf_token": csrf_2, "username": "sakthi_dev", "password": "my-pass"},
        follow_redirects=True,
    )
    assert res_login.status_code == 200
    assert b"Sakthi Narayanan" in res_login.data


def test_postgresql_adapter_executes_migrations_auth_and_transactions(monkeypatch, tmp_path):
    """Simulate pg8000 driver over an isolated backing SQLite file to verify Postgres code paths."""
    backing_file = tmp_path / "pg_backing.db"

    class FakePGIntegrityError(Exception):
        pass

    class FakePGError(Exception):
        pass

    class FakePGCursor:
        def __init__(self, conn_obj) -> None:
            self._wrapper = conn_obj
            self._conn = conn_obj._raw
            self.description = None
            self.rowcount = 0
            self._rows = []

        def execute(self, pg_sql: str, params=()):
            if not self._wrapper.autocommit and not self._conn.in_transaction:
                self._conn.execute("BEGIN IMMEDIATE")
            stripped = pg_sql.strip()
            if stripped.upper().startswith("SELECT PG_ADVISORY_"):
                self.description = [("ok",)]
                self._rows = [(1,)]
                self.rowcount = 1
                return

            sqlite_sql = pg_sql.replace("%s", "?").replace("%%", "%")
            try:
                cur = self._conn.execute(sqlite_sql, tuple(params)) if params else self._conn.execute(sqlite_sql)
            except sqlite3.IntegrityError as exc:
                raise FakePGIntegrityError({"S": "ERROR", "C": "23505", "M": str(exc)}) from exc
            except sqlite3.Error as exc:
                raise FakePGError({"S": "ERROR", "C": "42000", "M": str(exc)}) from exc

            self.description = cur.description
            self.rowcount = cur.rowcount if cur.rowcount is not None else 0
            self._rows = [tuple(r) for r in cur.fetchall()] if cur.description else []

        def fetchall(self):
            return list(self._rows)

        def close(self):
            pass

    class FakePGConnection:
        def __init__(self) -> None:
            self._raw = sqlite3.connect(str(backing_file), isolation_level=None, check_same_thread=False)
            self._raw.execute("PRAGMA foreign_keys = ON")
            self.autocommit = True

        def cursor(self):
            return FakePGCursor(self)

        def commit(self):
            if self._raw.in_transaction:
                self._raw.execute("COMMIT")

        def rollback(self):
            if self._raw.in_transaction:
                self._raw.execute("ROLLBACK")

        def close(self):
            self._raw.close()

    captured_kwargs = {}

    def fake_connect(**kwargs):
        captured_kwargs.update(kwargs)
        return FakePGConnection()

    fake_dbapi = types.SimpleNamespace(
        connect=fake_connect,
        IntegrityError=FakePGIntegrityError,
        InterfaceError=FakePGError,
        Error=FakePGError,
    )
    fake_pg8000 = types.SimpleNamespace(dbapi=fake_dbapi)
    monkeypatch.setitem(sys.modules, "pg8000", fake_pg8000)
    monkeypatch.setitem(sys.modules, "pg8000.dbapi", fake_dbapi)

    pg_uri = "postgres://neon_user:s3cret@ep-demo.aws.neon.tech:5432/eventsync?sslmode=require"
    init_database(pg_uri)
    assert captured_kwargs["host"] == "ep-demo.aws.neon.tech"
    assert captured_kwargs["database"] == "eventsync"
    assert captured_kwargs["user"] == "neon_user"
    assert captured_kwargs["password"] == "s3cret"
    assert captured_kwargs["ssl_context"] is not None

    # Create user on Postgres backend and verify case-insensitive sign-in & shared session_secret
    ok, msg, user = create_user(
        pg_uri,
        username="CloudUser",
        display_name="Cloud User",
        password="123",
        role="organizer",
    )
    assert ok, msg
    assert user["username"] == "CloudUser"

    ok_auth, _, auth_user = authenticate_user(pg_uri, "clouduser", "123")
    assert ok_auth is True
    assert auth_user["id"] == user["id"]

    # Ensure strict PostgreSQL GROUP BY query executes cleanly via list_sessions_summary
    sessions = list_sessions_summary(pg_uri)
    assert isinstance(sessions, list)

    s1 = get_or_create_app_setting(pg_uri, "session_secret", "pg-secret-1")
    s2 = get_or_create_app_setting(pg_uri, "session_secret", "pg-secret-2")
    assert s1 == s2 == "pg-secret-1"

    # Full end-to-end Vercel multi-container flow without manual SECRET_KEY
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_URL", pg_uri)
    monkeypatch.delenv("SECRET_KEY", raising=False)

    container_a = create_app()
    container_b = create_app()
    assert container_a.config["DATABASE_BACKEND"] == "postgresql"
    assert container_a.config["IS_EPHEMERAL_VERCEL_DB"] is False
    assert container_a.config["SECRET_KEY"] == container_b.config["SECRET_KEY"]

    # Register on Container A (Device 1 over HTTPS)
    c_dev1 = container_a.test_client()
    r_login_a = c_dev1.get("/login", base_url="https://eventsync-test.vercel.app")
    assert b"Temporary Server Storage" not in r_login_a.data
    csrf_a = extract_csrf(r_login_a.get_data(as_text=True))
    r_reg_a = c_dev1.post(
        "/register",
        base_url="https://eventsync-test.vercel.app",
        data={
            "csrf_token": csrf_a,
            "display_name": "Device One User",
            "username": "device_one_u",
            "role": "participant",
            "password": "pw",
        },
        follow_redirects=True,
    )
    assert r_reg_a.status_code == 200
    assert b"Device One User" in r_reg_a.data

    # Sign out on Device 1 and sign back in with the same created credentials, plus check /api/health
    c_dev2 = container_b.test_client()
    r_health = c_dev2.get("/api/health", base_url="https://eventsync-test.vercel.app")
    health_data = r_health.get_json()
    assert health_data["database_backend"] == "postgresql"
    assert health_data["persistent_database"] is True

    csrf_logout = extract_csrf(r_reg_a.get_data(as_text=True))
    c_dev1.post("/logout", base_url="https://eventsync-test.vercel.app", data={"csrf_token": csrf_logout})
    csrf_relogin = extract_csrf(c_dev1.get("/login", base_url="https://eventsync-test.vercel.app").get_data(as_text=True))
    r_relogin = c_dev1.post(
        "/login",
        base_url="https://eventsync-test.vercel.app",
        data={"csrf_token": csrf_relogin, "username": "device_one_u", "password": "pw"},
        follow_redirects=True,
    )
    assert r_relogin.status_code == 200
    assert b"Device One User" in r_relogin.data

    # Sign in on Container B (Device 2 over HTTPS)
    csrf_b = extract_csrf(c_dev2.get("/login", base_url="https://eventsync-test.vercel.app").get_data(as_text=True))
    r_login_b = c_dev2.post(
        "/login",
        base_url="https://eventsync-test.vercel.app",
        data={"csrf_token": csrf_b, "username": "DEVICE_ONE_U", "password": "pw"},
        follow_redirects=True,
    )
    assert r_login_b.status_code == 200
    assert b"Device One User" in r_login_b.data


def test_turso_http_pipeline_connection_and_row_hydration():
    seen_requests = []

    class FakeResp:
        def __init__(self, payload: dict) -> None:
            self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    def fake_opener(req, timeout=15):
        body = json.loads(req.data.decode("utf-8"))
        seen_requests.append((req.full_url, dict(req.header_items()), body))
        first_req = body["requests"][0]
        if first_req["type"] == "close":
            return FakeResp({"baton": None, "results": [{"type": "ok", "response": {"type": "close"}}]})
        return FakeResp(
            {
                "baton": "baton-123",
                "results": [
                    {
                        "type": "ok",
                        "response": {
                            "type": "execute",
                            "result": {
                                "cols": [{"name": "id"}, {"name": "state_version"}],
                                "rows": [
                                    [{"type": "integer", "value": "1"}, {"type": "integer", "value": "7"}]
                                ],
                                "affected_row_count": 0,
                            },
                        },
                    }
                ],
            }
        )

    conn = _TursoConnection("libsql://my-db-org.turso.io", auth_token="tok-xyz", opener=fake_opener)
    row = conn.execute("SELECT id, state_version FROM meta_state WHERE id = ?", (1,)).fetchone()
    conn.close()

    assert row is not None
    assert row["id"] == 1
    assert row["state_version"] == 7
    assert seen_requests[0][0] == "https://my-db-org.turso.io/v2/pipeline"
    assert seen_requests[0][1]["Authorization"] == "Bearer tok-xyz"
    assert seen_requests[0][2]["requests"][0]["stmt"]["args"] == [{"type": "integer", "value": "1"}]
    assert seen_requests[1][2]["requests"][0]["type"] == "close"
