"""Database helpers, multi-backend connections (SQLite, PostgreSQL, Turso), and atomic transactions."""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator, Sequence

from migrations import run_migrations

REMOTE_DB_ENV_KEYS = (
    "EVENTSYNC_DATABASE_URL",
    "DATABASE_URL",
    "POSTGRES_URL",
    "POSTGRESQL_URL",
    "POSTGRES_PRISMA_URL",
    "POSTGRES_URL_NON_POOLING",
    "POSTGRES_URL_NO_SSL",
    "NEON_DATABASE_URL",
    "TURSO_DATABASE_URL",
    "TURSO_DB_URL",
    "LIBSQL_URL",
)

REMOTE_DB_SUFFIXES = (
    "_EVENTSYNC_DATABASE_URL",
    "_POSTGRES_URL",
    "_POSTGRES_PRISMA_URL",
    "_POSTGRES_URL_NON_POOLING",
    "_POSTGRES_URL_NO_SSL",
    "_NEON_DATABASE_URL",
    "_DATABASE_URL",
    "_TURSO_DATABASE_URL",
    "_TURSO_DB_URL",
    "_LIBSQL_URL",
)

_PG_PRAGMA_RE = re.compile(r"^\s*PRAGMA\b", re.IGNORECASE)
_PG_BEGIN_IMMEDIATE_RE = re.compile(r"^\s*BEGIN\s+IMMEDIATE\s*$", re.IGNORECASE)
_PG_INTEGRITY_SQLSTATES = {"23505", "23503", "23514", "23502", "23P01"}
_PG_LOCK_SQLSTATES = {"40001", "40P01", "55P03"}
_PG_WRITE_ADVISORY_LOCK_KEY = 73829105
_PG_MIGRATION_ADVISORY_LOCK_KEY = 73829104


def is_vercel_env() -> bool:
    """Return True when executing inside a Vercel serverless environment."""
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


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


def get_database_backend(db_target: str | Path) -> str:
    """Identify the active database backend from a file path or connection URI."""
    raw = str(db_target or "").strip().lower()
    if raw.startswith(("postgres://", "postgresql://")) or raw.startswith("postgresql+"):
        return "postgresql"
    if raw.startswith(("libsql://", "http://", "https://")):
        return "turso"
    return "sqlite"


def is_ephemeral_vercel_db(db_target: str | Path) -> bool:
    """Return True when hosted on Vercel using temporary container-local SQLite."""
    return is_vercel_env() and get_database_backend(db_target) == "sqlite"


def _normalize_sqlite_target(raw: str, base_dir: Path) -> str:
    text = raw.strip()
    if text.lower().startswith("sqlite:///"):
        text = text[len("sqlite:///") :]
    path = Path(text)
    if not path.is_absolute():
        path = base_dir / path
    return str(path)


def _extract_remote_or_sqlite_uri(raw_val: str, base_dir: Path) -> str | None:
    val = raw_val.strip()
    if not val:
        return None
    lower = val.lower()
    if lower.startswith(("postgres://", "postgresql://", "libsql://", "http://", "https://")) or lower.startswith("postgresql+"):
        return val
    if lower.startswith("sqlite:///"):
        return _normalize_sqlite_target(val, base_dir)
    return None


def resolve_database_target(base_dir: Path, raw_override: str | None = None) -> str:
    """Resolve database connection URI or SQLite file path cleanly from configuration & environment."""
    if raw_override and str(raw_override).strip():
        candidate = str(raw_override).strip()
        if get_database_backend(candidate) in ("postgresql", "turso"):
            return candidate
        return _normalize_sqlite_target(candidate, base_dir)

    for env_key in REMOTE_DB_ENV_KEYS:
        found = _extract_remote_or_sqlite_uri(os.environ.get(env_key, ""), base_dir)
        if found:
            return found

    for env_key in sorted(os.environ.keys()):
        upper_key = env_key.upper()
        if any(upper_key.endswith(suffix) for suffix in REMOTE_DB_SUFFIXES):
            found = _extract_remote_or_sqlite_uri(os.environ.get(env_key, ""), base_dir)
            if found:
                return found

    raw_db_path = os.environ.get("DATABASE_PATH", "").strip()
    if raw_db_path:
        return _normalize_sqlite_target(raw_db_path, base_dir)
    if is_vercel_env():
        return str(Path(tempfile.gettempdir()) / "eventsync.db")
    return str(base_dir / "instance" / "eventsync.db")


def resolve_turso_auth_token() -> str:
    """Resolve Turso/libSQL auth token from default or custom-prefixed Vercel environment variables."""
    for key in ("EVENTSYNC_TURSO_AUTH_TOKEN", "TURSO_AUTH_TOKEN", "LIBSQL_AUTH_TOKEN"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    for key in sorted(os.environ.keys()):
        upper_key = key.upper()
        if upper_key.endswith(("_TURSO_AUTH_TOKEN", "_LIBSQL_AUTH_TOKEN")):
            val = os.environ.get(key, "").strip()
            if val:
                return val
    return ""


def _normalize_db_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return value


class CompatRow:
    """sqlite3.Row-compatible mapping and positional row wrapper for PostgreSQL & Turso."""

    __slots__ = ("_columns", "_values", "_index")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        self._columns = tuple(columns)
        self._values = tuple(_normalize_db_value(v) for v in values)
        self._index = {col: idx for idx, col in enumerate(self._columns)}

    def keys(self) -> tuple[str, ...]:
        return self._columns

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        if isinstance(key, str):
            idx = self._index.get(key)
            if idx is not None:
                return self._values[idx]
            lowered = key.lower()
            for col, col_idx in self._index.items():
                if col.lower() == lowered:
                    return self._values[col_idx]
            raise KeyError(key)
        raise TypeError(f"Unsupported row key type: {type(key).__name__}")

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, item: object) -> bool:
        return item in self._values


class _CompatCursor:
    """Minimal sqlite3.Cursor-compatible result object."""

    def __init__(self, columns: Sequence[str], rows: Sequence[Sequence[Any]], rowcount: int) -> None:
        self._rows = [
            row if isinstance(row, CompatRow) else CompatRow(columns, row)
            for row in rows
        ]
        self._pos = 0
        self.rowcount = rowcount

    def fetchone(self) -> CompatRow | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[CompatRow]:
        if self._pos == 0:
            self._pos = len(self._rows)
            return list(self._rows)
        rem = self._rows[self._pos :]
        self._pos = len(self._rows)
        return list(rem)


def sqlite_placeholders_to_pg(sql: str) -> str:
    """Translate outside-string `?` placeholders to `%s` and escape literal `%` outside quotes."""
    out: list[str] = []
    state = "OUTSIDE"
    i = 0
    length = len(sql)

    while i < length:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < length else ""

        if state == "OUTSIDE":
            if ch == "'":
                state = "SQ"
                out.append(ch)
            elif ch == '"':
                state = "DQ"
                out.append(ch)
            elif ch == "-" and nxt == "-":
                state = "LINE_COMMENT"
                out.append(ch)
                out.append(nxt)
                i += 2
                continue
            elif ch == "/" and nxt == "*":
                state = "BLOCK_COMMENT"
                out.append(ch)
                out.append(nxt)
                i += 2
                continue
            elif ch == "?":
                out.append("%s")
            elif ch == "%":
                out.append("%%")
            else:
                out.append(ch)
        elif state == "SQ":
            out.append(ch)
            if ch == "'":
                if nxt == "'":
                    out.append(nxt)
                    i += 2
                    continue
                state = "OUTSIDE"
        elif state == "DQ":
            out.append(ch)
            if ch == '"':
                if nxt == '"':
                    out.append(nxt)
                    i += 2
                    continue
                state = "OUTSIDE"
        elif state == "LINE_COMMENT":
            out.append(ch)
            if ch == "\n":
                state = "OUTSIDE"
        elif state == "BLOCK_COMMENT":
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                state = "OUTSIDE"
                i += 2
                continue
        i += 1

    return "".join(out)


def _extract_pg_sqlstate(exc: BaseException) -> str:
    if exc.args and isinstance(exc.args[0], dict):
        return str(exc.args[0].get("C", ""))
    return ""


def _map_pg_exception(exc: BaseException, integrity_cls: type[BaseException]) -> sqlite3.Error:
    sqlstate = _extract_pg_sqlstate(exc)
    if isinstance(exc, integrity_cls) or sqlstate in _PG_INTEGRITY_SQLSTATES:
        return sqlite3.IntegrityError(str(exc))
    if sqlstate in _PG_LOCK_SQLSTATES:
        return sqlite3.OperationalError(f"database is locked: {exc}")
    return sqlite3.Error(str(exc))


def _parse_postgres_connect_kwargs(uri: str) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(uri)
    query = urllib.parse.parse_qs(parsed.query)
    sslmode = (query.get("sslmode", [""])[0] or "").strip().lower()
    host = parsed.hostname or "localhost"
    port = int(parsed.port or 5432)
    database = urllib.parse.unquote(parsed.path.lstrip("/") or "postgres")
    user = urllib.parse.unquote(parsed.username or "postgres")
    password = urllib.parse.unquote(parsed.password or "")

    if sslmode == "disable" or (not sslmode and host in ("localhost", "127.0.0.1", "::1")):
        ssl_context: Any = False
    elif sslmode in ("allow", "prefer", "no-verify"):
        ssl_context = ssl.create_default_context()
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
    else:
        ssl_context = ssl.create_default_context()

    kwargs: dict[str, Any] = {
        "user": user,
        "password": password,
        "host": host,
        "port": port,
        "database": database,
        "timeout": 15,
        "ssl_context": ssl_context,
    }
    return kwargs


class _PostgresConnection:
    """Thin DB-API compatibility wrapper over pg8000 for EventSync."""

    def __init__(self, uri: str) -> None:
        import pg8000.dbapi

        self._dbapi = pg8000.dbapi
        connect_kwargs = _parse_postgres_connect_kwargs(uri)
        last_exc: BaseException | None = None
        for attempt in range(2):
            try:
                self._conn = pg8000.dbapi.connect(**connect_kwargs)
                self._conn.autocommit = True
                return
            except (OSError, pg8000.dbapi.InterfaceError) as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.5)
                    continue
        if last_exc is not None:
            raise sqlite3.OperationalError(f"PostgreSQL connection error: {last_exc}") from last_exc

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _CompatCursor:
        cleaned = sql.strip()
        if not cleaned or _PG_PRAGMA_RE.match(cleaned):
            return _CompatCursor((), (), 0)
        if _PG_BEGIN_IMMEDIATE_RE.match(cleaned):
            cleaned = "BEGIN"
            params = ()

        pg_sql = sqlite_placeholders_to_pg(cleaned) if params else cleaned
        cur = self._conn.cursor()
        try:
            if params:
                cur.execute(pg_sql, tuple(params))
            else:
                cur.execute(pg_sql)
            cols = [desc[0] for desc in (cur.description or ())]
            rows = cur.fetchall() if cur.description else []
            rowcount = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
            return _CompatCursor(cols, rows, rowcount)
        except self._dbapi.Error as exc:
            raise _map_pg_exception(exc, self._dbapi.IntegrityError) from exc
        finally:
            cur.close()

    def begin(self) -> None:
        # pg8000 starts a transaction automatically on the first statement while autocommit is False.
        self._conn.autocommit = False

    def commit(self) -> None:
        try:
            self._conn.commit()
        finally:
            self._conn.autocommit = True

    def rollback(self) -> None:
        try:
            self._conn.rollback()
        finally:
            self._conn.autocommit = True

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


def _encode_turso_arg(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode("ascii")}
    return {"type": "text", "value": str(value)}


def _decode_turso_cell(cell: dict[str, Any]) -> Any:
    ctype = cell.get("type")
    if ctype == "null" or cell.get("value") is None and ctype != "blob":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "blob":
        return base64.b64decode(cell.get("base64", ""))
    return cell.get("value")


def _build_turso_pipeline_url(uri: str) -> str:
    raw = uri.strip()
    if raw.lower().startswith("libsql://"):
        raw = "https://" + raw[len("libsql://") :]
    return raw.rstrip("/") + "/v2/pipeline"


class _TursoConnection:
    """Pure-stdlib HTTP/JSON Hrana v2 connection wrapper for Turso/libSQL databases."""

    def __init__(self, uri: str, auth_token: str | None = None, opener: Any = None) -> None:
        self._pipeline_url = _build_turso_pipeline_url(uri)
        self._auth_token = (auth_token if auth_token is not None else resolve_turso_auth_token()).strip()
        self._baton: str | None = None
        self._in_tx = False
        self._opener = opener or urllib.request.urlopen

    def _send(self, requests_payload: list[dict[str, Any]]) -> dict[str, Any]:
        body = json.dumps(
            {
                "baton": self._baton,
                "requests": requests_payload,
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"
        req = urllib.request.Request(self._pipeline_url, data=body, headers=headers, method="POST")
        try:
            with self._opener(req, timeout=15) as resp:
                raw_text = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            raise sqlite3.OperationalError(f"Turso HTTP {exc.code}: {err_body or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise sqlite3.OperationalError(f"Turso network error: {exc.reason}") from exc

        payload = json.loads(raw_text)
        if "baton" in payload:
            self._baton = payload.get("baton")
        return payload

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _CompatCursor:
        cleaned = sql.strip()
        if not cleaned:
            return _CompatCursor((), (), 0)
        upper = cleaned.upper()
        stmt = {
            "sql": cleaned,
            "args": [_encode_turso_arg(p) for p in params],
        }
        payload = self._send([{"type": "execute", "stmt": stmt}])
        results = payload.get("results") or []
        if not results:
            raise sqlite3.OperationalError("Empty Turso pipeline response.")
        first = results[0]
        if first.get("type") == "error":
            err = first.get("error") or {}
            msg = str(err.get("message") or "Turso query execution error.")
            upper = msg.upper()
            if any(k in upper for k in ("UNIQUE", "FOREIGN KEY", "CHECK CONSTRAINT", "NOT NULL", "CONSTRAINT")):
                raise sqlite3.IntegrityError(msg)
            if "BUSY" in upper or "LOCKED" in upper:
                raise sqlite3.OperationalError(msg)
            raise sqlite3.Error(msg)

        if upper.startswith("BEGIN"):
            self._in_tx = True
        elif upper in ("COMMIT", "ROLLBACK"):
            self._in_tx = False

        res = (first.get("response") or {}).get("result") or {}
        cols = [str(c.get("name", f"col_{i}")) for i, c in enumerate(res.get("cols") or [])]
        raw_rows = res.get("rows") or []
        decoded_rows = [[_decode_turso_cell(cell) for cell in row] for row in raw_rows]
        rowcount = int(res.get("affected_row_count") or 0)
        return _CompatCursor(cols, decoded_rows, rowcount)

    def commit(self) -> None:
        if self._in_tx:
            try:
                self.execute("COMMIT")
            except sqlite3.Error:
                pass
            finally:
                self._in_tx = False

    def rollback(self) -> None:
        if self._in_tx:
            try:
                self.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            finally:
                self._in_tx = False

    def close(self) -> None:
        if self._baton:
            try:
                self._send([{"type": "close"}])
            except Exception:
                pass
            finally:
                self._baton = None


def _open_connection(db_path: str | Path) -> Any:
    target = str(db_path)
    backend = get_database_backend(target)
    if backend == "postgresql":
        return _PostgresConnection(target)
    if backend == "turso":
        return _TursoConnection(target)

    path = Path(target)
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
    """Initialize schema migrations idempotently across SQLite, PostgreSQL, and Turso."""
    backend = get_database_backend(db_path)
    conn = _open_connection(db_path)
    try:
        if backend == "sqlite":
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError:
                conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("PRAGMA synchronous = NORMAL")
            return run_migrations(conn, backend="sqlite")

        if backend == "postgresql":
            conn.begin()
            try:
                conn.execute(f"SELECT pg_advisory_xact_lock({_PG_MIGRATION_ADVISORY_LOCK_KEY})")
                applied = run_migrations(conn, backend="postgresql", commit_per_migration=False)
                conn.commit()
                return applied
            except BaseException:
                conn.rollback()
                raise

        return run_migrations(conn, backend="turso")
    finally:
        conn.close()


@contextmanager
def read_connection(db_path: str | Path) -> Iterator[Any]:
    """Yield a read-ready connection and close it safely."""
    conn = _open_connection(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def write_transaction(db_path: str | Path) -> Iterator[Any]:
    """Execute an atomic serialized write transaction with lock retry across backends."""
    backend = get_database_backend(db_path)
    conn = _open_connection(db_path)
    started = False
    try:
        for attempt in range(8):
            try:
                if backend == "postgresql":
                    conn.begin()
                    conn.execute(f"SELECT pg_advisory_xact_lock({_PG_WRITE_ADVISORY_LOCK_KEY})")
                else:
                    conn.execute("BEGIN IMMEDIATE")
                started = True
                break
            except sqlite3.OperationalError as exc:
                if backend == "postgresql":
                    conn.rollback()
                if ("locked" in str(exc).lower() or "busy" in str(exc).lower()) and attempt < 7:
                    time.sleep(0.02 * (attempt + 1))
                    continue
                raise
        yield conn
        conn.commit() if backend == "postgresql" else conn.execute("COMMIT")
        started = False
    except BaseException:
        if started:
            try:
                conn.rollback() if backend == "postgresql" else conn.execute("ROLLBACK")
            except Exception:
                pass
        raise
    finally:
        conn.close()


def next_predictable_id(conn: Any, prefix: str, width: int = 4) -> str:
    """Atomically allocate a predictable formatted ID inside an open write transaction."""
    conn.execute(
        """
        INSERT INTO id_sequences (prefix, last_value)
        VALUES (?, 1)
        ON CONFLICT(prefix) DO UPDATE SET last_value = id_sequences.last_value + 1
        """,
        (prefix,),
    )
    row = conn.execute(
        "SELECT last_value FROM id_sequences WHERE prefix = ?",
        (prefix,),
    ).fetchone()
    seq = int(row["last_value"])
    return f"{prefix}-{seq:0{width}d}"


def bump_state_version(conn: Any, now_iso: str | None = None) -> int:
    """Increment the global live state version inside an open write transaction."""
    ts = now_iso or utc_now_iso()
    conn.execute(
        """
        INSERT INTO meta_state (id, state_version, last_updated_at)
        VALUES (1, 1, ?)
        ON CONFLICT(id) DO UPDATE SET
            state_version = meta_state.state_version + 1,
            last_updated_at = excluded.last_updated_at
        """,
        (ts,),
    )
    row = conn.execute("SELECT state_version FROM meta_state WHERE id = 1").fetchone()
    return int(row["state_version"])


def get_meta_state(conn: Any) -> dict[str, object]:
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


def get_or_create_app_setting(db_path: str | Path, key_name: str, default_value: str) -> str:
    """Atomically persist and return an application-wide setting stored in the shared database."""
    ts = utc_now_iso()
    with write_transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key_name, value_text, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT (key_name) DO NOTHING
            """,
            (key_name, default_value, ts),
        )
        row = conn.execute(
            "SELECT value_text FROM app_settings WHERE key_name = ?",
            (key_name,),
        ).fetchone()
        return str(row["value_text"]) if row else default_value
