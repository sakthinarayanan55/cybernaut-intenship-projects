"""Idempotent SQL migration runner for EventSync."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with millisecond precision."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def run_migrations(conn: sqlite3.Connection) -> list[str]:
    """Apply all pending *.sql migrations inside transactions."""
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )
    applied_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    applied = {row[0] for row in applied_rows}

    newly_applied: list[str] = []
    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for sql_file in migration_files:
        version = sql_file.stem
        if version in applied:
            continue
        sql_script = sql_file.read_text(encoding="utf-8")
        # executescript issues an implicit COMMIT first, then runs all DDL statements.
        conn.executescript(sql_script)
        now = utc_now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (version, now),
        )
        conn.execute(
            "INSERT OR IGNORE INTO meta_state (id, state_version, last_updated_at) VALUES (1, 1, ?)",
            (now,),
        )
        conn.commit()
        newly_applied.append(version)

    return newly_applied
