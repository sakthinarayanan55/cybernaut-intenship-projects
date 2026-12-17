"""Idempotent SQL migration runner for EventSync (SQLite, PostgreSQL, and Turso)."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).resolve().parent
PRAGMA_STMT_RE = re.compile(r"^\s*PRAGMA\b", re.IGNORECASE)
COLLATE_NOCASE_RE = re.compile(r"\s+COLLATE\s+NOCASE\b", re.IGNORECASE)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with millisecond precision."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def split_sql_statements(script: str) -> list[str]:
    """Split a SQL script into individual statements outside quotes and comments."""
    statements: list[str] = []
    buf: list[str] = []
    state = "OUTSIDE"
    i = 0
    length = len(script)

    while i < length:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < length else ""

        if state == "OUTSIDE":
            if ch == "'":
                state = "SQ"
                buf.append(ch)
            elif ch == '"':
                state = "DQ"
                buf.append(ch)
            elif ch == "-" and nxt == "-":
                state = "LINE_COMMENT"
                buf.append(ch)
                buf.append(nxt)
                i += 2
                continue
            elif ch == "/" and nxt == "*":
                state = "BLOCK_COMMENT"
                buf.append(ch)
                buf.append(nxt)
                i += 2
                continue
            elif ch == ";":
                stmt = "".join(buf).strip()
                if stmt:
                    statements.append(stmt)
                buf.clear()
                i += 1
                continue
            else:
                buf.append(ch)
        elif state == "SQ":
            buf.append(ch)
            if ch == "'":
                if nxt == "'":
                    buf.append(nxt)
                    i += 2
                    continue
                state = "OUTSIDE"
        elif state == "DQ":
            buf.append(ch)
            if ch == '"':
                if nxt == '"':
                    buf.append(nxt)
                    i += 2
                    continue
                state = "OUTSIDE"
        elif state == "LINE_COMMENT":
            buf.append(ch)
            if ch == "\n":
                state = "OUTSIDE"
        elif state == "BLOCK_COMMENT":
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt)
                state = "OUTSIDE"
                i += 2
                continue
        i += 1

    trailing = "".join(buf).strip()
    if trailing:
        statements.append(trailing)
    return statements


def _prepare_statement_for_backend(stmt: str, backend: str) -> str:
    """Adapt SQLite-oriented DDL syntax cleanly for PostgreSQL when needed."""
    cleaned = stmt.strip()
    if not cleaned:
        return ""
    if backend == "postgresql":
        # Strip leading comment-only prefixes before checking PRAGMA
        lines = [ln for ln in cleaned.splitlines() if not ln.lstrip().startswith("--")]
        body = "\n".join(lines).strip()
        if not body or PRAGMA_STMT_RE.match(body):
            return ""
        return COLLATE_NOCASE_RE.sub("", cleaned)
    return cleaned


def run_migrations(conn: Any, backend: str = "sqlite", commit_per_migration: bool = True) -> list[str]:
    """Apply all pending *.sql migrations idempotently across SQLite, PostgreSQL, or Turso."""
    if backend == "sqlite":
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
        if backend == "sqlite" and isinstance(conn, sqlite3.Connection):
            # executescript issues an implicit COMMIT first, then runs all DDL statements.
            conn.executescript(sql_script)
        else:
            for stmt in split_sql_statements(sql_script):
                prepared = _prepare_statement_for_backend(stmt, backend)
                if prepared:
                    conn.execute(prepared)

        now = utc_now_iso()
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?) ON CONFLICT (version) DO NOTHING",
            (version, now),
        )
        conn.execute(
            "INSERT INTO meta_state (id, state_version, last_updated_at) VALUES (1, 1, ?) ON CONFLICT (id) DO NOTHING",
            (now,),
        )
        if commit_per_migration:
            conn.commit()
        newly_applied.append(version)

    return newly_applied
