"""Database helpers, predictable ID sequences, and atomic transactions for EventSync."""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from migrations import run_migrations


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 string with millisecond precision."""
    return utc_now().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso_utc(value: str) -> datetime:
    """Parse stored ISO-8601 UTC string into timezone-aware datetime."""
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _open_connection(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path),
        timeout=15.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_database(db_path: str | Path) -> list[str]:
    """Initialize WAL mode (with safe fallback) and run pending SQL migrations."""
    conn = _open_connection(db_path)
    try:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError:
            conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA synchronous = NORMAL")
        return run_migrations(conn)
    finally:
        conn.close()


@contextmanager
def read_connection(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Yield a read-ready SQLite connection and close it safely."""
    conn = _open_connection(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def write_transaction(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Execute an atomic BEGIN IMMEDIATE write transaction with lock retry."""
    conn = _open_connection(db_path)
    started = False
    try:
        for attempt in range(8):
            try:
                conn.execute("BEGIN IMMEDIATE")
                started = True
                break
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() and attempt < 7:
                    time.sleep(0.02 * (attempt + 1))
                    continue
                raise
        yield conn
        conn.execute("COMMIT")
        started = False
    except BaseException:
        if started:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise
    finally:
        conn.close()


def next_predictable_id(conn: sqlite3.Connection, prefix: str, width: int = 4) -> str:
    """Atomically allocate a predictable formatted ID inside an open write transaction."""
    conn.execute(
        """
        INSERT INTO id_sequences (prefix, last_value)
        VALUES (?, 1)
        ON CONFLICT(prefix) DO UPDATE SET last_value = last_value + 1
        """,
        (prefix,),
    )
    row = conn.execute(
        "SELECT last_value FROM id_sequences WHERE prefix = ?",
        (prefix,),
    ).fetchone()
    seq = int(row["last_value"])
    return f"{prefix}-{seq:0{width}d}"


def bump_state_version(conn: sqlite3.Connection, now_iso: str | None = None) -> int:
    """Increment the global live state version inside an open write transaction."""
    ts = now_iso or utc_now_iso()
    conn.execute(
        """
        INSERT INTO meta_state (id, state_version, last_updated_at)
        VALUES (1, 1, ?)
        ON CONFLICT(id) DO UPDATE SET
            state_version = state_version + 1,
            last_updated_at = excluded.last_updated_at
        """,
        (ts,),
    )
    row = conn.execute("SELECT state_version FROM meta_state WHERE id = 1").fetchone()
    return int(row["state_version"])


def get_meta_state(conn: sqlite3.Connection) -> dict[str, object]:
    """Fetch current global live state version and last update timestamp."""
    row = conn.execute(
        "SELECT state_version, last_updated_at FROM meta_state WHERE id = 1"
    ).fetchone()
    if row is None:
        return {"state_version": 1, "last_updated_at": utc_now_iso()}
    return {
        "state_version": int(row["state_version"]),
        "last_updated_at": str(row["last_updated_at"]),
    }
