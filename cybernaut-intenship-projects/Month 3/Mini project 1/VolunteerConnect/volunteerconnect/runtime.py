"""Runtime configuration and Vercel serverless environment helpers."""
import hashlib
import logging
import os
import shutil
import threading
from collections.abc import Mapping
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key

logger = logging.getLogger("planner")

_BOOTSTRAP_LOCK = threading.Lock()
_SQLITE_BOOTSTRAPPED = False


def env_bool(name: str, default: bool = False, env: Mapping[str, str] | None = None) -> bool:
    """Parse a boolean environment variable safely."""
    source = os.environ if env is None else env
    val = source.get(name)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def is_vercel_env(env: Mapping[str, str] | None = None) -> bool:
    """Detect whether the application is running inside Vercel build or serverless runtime."""
    source = os.environ if env is None else env
    return bool((source.get("VERCEL") or "").strip() or (source.get("VERCEL_ENV") or "").strip())


def resolve_secret_key(
    env: Mapping[str, str] | None = None,
    *,
    debug: bool,
    is_vercel: bool,
) -> str:
    """Resolve DJANGO_SECRET_KEY with deterministic serverless fallback on Vercel."""
    source = os.environ if env is None else env
    secret_key = (source.get("DJANGO_SECRET_KEY") or "").strip()
    if secret_key:
        return secret_key
    if is_vercel:
        seed = (
            (source.get("VERCEL_PROJECT_ID") or "").strip()
            or (source.get("VERCEL_GIT_REPO_ID") or "").strip()
            or "volunteerconnect-vercel"
        )
        return hashlib.sha256(f"vc-secret:{seed}".encode("utf-8")).hexdigest()
    if debug:
        return get_random_secret_key()
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY environment variable must be set when DJANGO_DEBUG is False."
    )


def _split_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_allowed_hosts(
    env: Mapping[str, str] | None = None,
    *,
    is_vercel: bool,
) -> list[str]:
    """Build ALLOWED_HOSTS including Vercel deployment and preview domains."""
    source = os.environ if env is None else env
    default_hosts = "127.0.0.1,localhost,.vercel.app" if is_vercel else "127.0.0.1,localhost"
    hosts = _split_csv(source.get("DJANGO_ALLOWED_HOSTS") or default_hosts)
    if is_vercel:
        for var_name in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
            host = (source.get(var_name) or "").strip()
            if host and host not in hosts:
                hosts.append(host)
        if ".vercel.app" not in hosts and "*" not in hosts:
            hosts.append(".vercel.app")
    return hosts


def build_csrf_trusted_origins(
    env: Mapping[str, str] | None = None,
    *,
    is_vercel: bool,
) -> list[str]:
    """Build CSRF_TRUSTED_ORIGINS for HTTPS deployments on Vercel and custom domains."""
    source = os.environ if env is None else env
    default_origins = "https://*.vercel.app" if is_vercel else ""
    origins = _split_csv(source.get("DJANGO_CSRF_TRUSTED_ORIGINS") or default_origins)
    if is_vercel:
        if "https://*.vercel.app" not in origins:
            origins.append("https://*.vercel.app")
        for var_name in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
            host = (source.get(var_name) or "").strip()
            if host:
                origin = host if host.startswith(("http://", "https://")) else f"https://{host}"
                if origin not in origins:
                    origins.append(origin)
    return origins


def prepare_vercel_sqlite_db(sqlite_path: Path, bundled_path: Path) -> Path:
    """Copy bundled SQLite snapshot into writable /tmp storage on serverless cold start."""
    if not sqlite_path.exists() and bundled_path.exists():
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_copy = sqlite_path.with_name(f"{sqlite_path.name}.{os.getpid()}.tmp")
        try:
            shutil.copy2(bundled_path, tmp_copy)
            os.replace(tmp_copy, sqlite_path)
        finally:
            if tmp_copy.exists() and sqlite_path.exists():
                tmp_copy.unlink(missing_ok=True)
    return sqlite_path


def build_databases_config(
    base_dir: Path,
    env: Mapping[str, str] | None = None,
    *,
    is_vercel: bool,
) -> dict:
    """Configure PostgreSQL via DATABASE_URL/POSTGRES_URL or writable SQLite fallback."""
    source = os.environ if env is None else env
    database_url = (source.get("DATABASE_URL") or source.get("POSTGRES_URL") or "").strip()
    if database_url:
        is_postgres = database_url.startswith(("postgres://", "postgresql://"))
        return {
            "default": dj_database_url.parse(
                database_url,
                conn_max_age=600,
                conn_health_checks=True,
                ssl_require=bool(is_vercel and is_postgres and "sslmode=" not in database_url),
            )
        }

    default_sqlite = "/tmp/db.sqlite3" if is_vercel else str(base_dir / "db.sqlite3")
    sqlite_path = Path((source.get("DJANGO_SQLITE_PATH") or default_sqlite).strip())
    if is_vercel:
        prepare_vercel_sqlite_db(sqlite_path, base_dir / "db.sqlite3")

    return {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_path,
            "OPTIONS": {
                "timeout": 20,
                "transaction_mode": "IMMEDIATE",
                "init_command": (
                    "PRAGMA journal_mode=WAL;"
                    "PRAGMA synchronous=NORMAL;"
                    "PRAGMA busy_timeout=20000;"
                ),
            },
        }
    }


def ensure_runtime_database() -> None:
    """Ensure SQLite schema exists on serverless startup if no bundled snapshot was copied."""
    global _SQLITE_BOOTSTRAPPED
    if _SQLITE_BOOTSTRAPPED:
        return

    from django.conf import settings
    from django.core.management import call_command

    if not getattr(settings, "IS_VERCEL", False):
        _SQLITE_BOOTSTRAPPED = True
        return

    db_conf = settings.DATABASES.get("default", {})
    if "sqlite3" not in db_conf.get("ENGINE", ""):
        _SQLITE_BOOTSTRAPPED = True
        return

    db_path = Path(db_conf["NAME"])
    with _BOOTSTRAP_LOCK:
        if _SQLITE_BOOTSTRAPPED:
            return
        if not db_path.exists():
            db_path.parent.mkdir(parents=True, exist_ok=True)
            call_command("migrate", interactive=False, verbosity=0)
        _SQLITE_BOOTSTRAPPED = True
