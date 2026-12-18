"""Flask application factory, configuration, caching/compression, and safe error handlers."""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request, session

from eventsync.db import (
    get_database_backend,
    get_or_create_app_setting,
    init_database,
    is_ephemeral_vercel_db,
    is_vercel_env,
    resolve_database_target,
)
from eventsync.realtime import SSEBroker
from eventsync.routes_api import api_bp
from eventsync.routes_auth import auth_bp
from eventsync.routes_views import views_bp
from eventsync.security import get_csrf_token
from eventsync.services import get_user_by_id

BASE_DIR = Path(__file__).resolve().parent.parent
ASSET_VERSION = "8.0"


def _fmt_utc_short(value: str | None) -> str:
    if not value:
        return "—"
    return str(value)[:19].replace("T", " ") + "Z"


def _fmt_state_pairs(raw_json: str | None) -> list[tuple[str, str]]:
    if not raw_json:
        return []
    try:
        obj = json.loads(raw_json)
        if isinstance(obj, dict):
            return [(str(k), str(v)) for k, v in obj.items()]
    except (TypeError, ValueError):
        pass
    return [("value", str(raw_json))]


def _is_vercel_env() -> bool:
    return is_vercel_env()


def _resolve_secret_key(testing: bool, db_target: str, db_backend: str, configured_override: str | None = None) -> str:
    configured = (configured_override or os.environ.get("SECRET_KEY", "")).strip()
    if configured and configured != "change-this-to-a-random-secret-key":
        return configured
    if testing:
        return secrets.token_hex(32)

    if db_backend in ("postgresql", "turso"):
        return get_or_create_app_setting(db_target, "session_secret", secrets.token_hex(32))

    if _is_vercel_env():
        # Vercel /var/task is read-only; derive stably across instances so CSRF and session cookies stay valid.
        tmp_key = Path(tempfile.gettempdir()) / ".eventsync_secret_key"
        seed_material = (
            os.environ.get("VERCEL_PROJECT_ID")
            or os.environ.get("VERCEL_GIT_REPO_ID")
            or os.environ.get("VERCEL_GIT_COMMIT_SHA")
            or os.environ.get("VERCEL_URL")
            or f"eventsync-vercel-fallback::{BASE_DIR.name}"
        )
        derived = hashlib.sha256(f"eventsync::{seed_material}".encode("utf-8")).hexdigest()
        try:
            tmp_key.write_text(derived, encoding="utf-8")
        except OSError:
            pass
        return derived

    key_file = BASE_DIR / "instance" / ".secret_key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_hex(32)
    key_file.write_text(generated, encoding="utf-8")
    return generated


def create_app(test_config: dict | None = None) -> Flask:
    load_dotenv(BASE_DIR / ".env")
    testing = bool(test_config and test_config.get("TESTING"))

    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )

    override_db = str(test_config["DATABASE_PATH"]) if test_config and test_config.get("DATABASE_PATH") else None
    db_target = resolve_database_target(BASE_DIR, override_db)
    db_backend = get_database_backend(db_target)
    ephemeral_vercel = False if testing else is_ephemeral_vercel_db(db_target)

    logging.basicConfig(
        level=logging.INFO if not testing else logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    init_database(db_target)
    if not testing:
        from eventsync.services import count_users, ensure_builtin_staff_accounts, list_events
        from seed import seed_database

        if (is_vercel_env() or db_backend in ("postgresql", "turso")) and count_users(db_target) == 0 and not list_events(db_target):
            seed_database(db_target, write_local_summary=False)
        else:
            ensure_builtin_staff_accounts(db_target)

    override_secret = str(test_config["SECRET_KEY"]) if test_config and test_config.get("SECRET_KEY") else None
    resolved_secret = _resolve_secret_key(testing, db_target, db_backend, override_secret)

    app.config.update(
        SECRET_KEY=resolved_secret,
        DATABASE_PATH=db_target,
        DATABASE_BACKEND=db_backend,
        IS_EPHEMERAL_VERCEL_DB=ephemeral_vercel,
        DEFAULT_TOKEN_TTL_SECONDS=int(os.environ.get("DEFAULT_TOKEN_TTL_SECONDS", "600")),
        ALLOW_ROLE_REGISTRATION=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(
            os.environ.get("SESSION_COOKIE_SECURE", "true" if _is_vercel_env() else "false").lower() == "true"
        ),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SEND_FILE_MAX_AGE_DEFAULT=3600 if not testing else 0,
        SSE_SINGLE_SHOT=False,
    )

    if test_config:
        app.config.update(test_config)
        app.config["DATABASE_BACKEND"] = get_database_backend(app.config["DATABASE_PATH"])
        if not testing:
            app.config["IS_EPHEMERAL_VERCEL_DB"] = is_ephemeral_vercel_db(app.config["DATABASE_PATH"])

    app.extensions["sse_broker"] = SSEBroker()

    @app.route("/favicon.ico")
    def favicon():
        return ("", 204, {"Cache-Control": "public, max-age=86400"})

    @app.before_request
    def load_authenticated_user():
        g.current_user = None
        # Skip DB session lookup on static assets and lightweight health/favicon endpoints.
        if request.endpoint == "static" or request.path.startswith("/static/") or request.path in ("/favicon.ico", "/api/health"):
            return
        uid = session.get("user_id")
        if uid:
            user = get_user_by_id(app.config["DATABASE_PATH"], str(uid))
            if user:
                g.current_user = user
            else:
                session.clear()

    @app.context_processor
    def inject_template_globals():
        return {
            "csrf_token": get_csrf_token,
            "current_user": getattr(g, "current_user", None),
            "asset_version": ASSET_VERSION,
            "is_ephemeral_vercel_db": bool(app.config.get("IS_EPHEMERAL_VERCEL_DB", False)),
            "database_backend": app.config.get("DATABASE_BACKEND", "sqlite"),
        }

    app.jinja_env.filters["fmt_utc"] = _fmt_utc_short
    app.jinja_env.filters["state_pairs"] = _fmt_state_pairs

    @app.after_request
    def apply_headers_and_compression(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.endpoint != "static" and not request.path.startswith("/static/") and request.path != "/favicon.ico":
            response.headers.setdefault("Cache-Control", "no-store, private, max-age=0")
            response.headers.setdefault("Pragma", "no-cache")

        if (
            not response.direct_passthrough
            and response.status_code == 200
            and response.mimetype in ("text/html", "text/css", "application/javascript", "application/json")
            and "gzip" in request.headers.get("Accept-Encoding", "").lower()
            and "Content-Encoding" not in response.headers
        ):
            data = response.get_data()
            if len(data) > 512:
                compressed = gzip.compress(data, compresslevel=5)
                response.set_data(compressed)
                response.headers["Content-Encoding"] = "gzip"
                response.headers["Content-Length"] = str(len(compressed))
                response.headers["Vary"] = "Accept-Encoding"
        return response

    app.register_blueprint(auth_bp)
    app.register_blueprint(views_bp)
    app.register_blueprint(api_bp)

    def _wants_json() -> bool:
        return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"

    @app.errorhandler(400)
    def handle_400(_err):
        if _wants_json():
            return jsonify({"ok": False, "code": "BAD_REQUEST", "message": "Invalid request."}), 400
        return render_template("errors/403.html", title="Bad Request", code=400, reason="The submitted request could not be processed."), 400

    @app.errorhandler(403)
    def handle_403(_err):
        if _wants_json():
            return jsonify({"ok": False, "code": "FORBIDDEN", "message": "Permission denied."}), 403
        return render_template("errors/403.html", reason="You do not have permission to view this resource."), 403

    @app.errorhandler(404)
    def handle_404(_err):
        if _wants_json():
            return jsonify({"ok": False, "code": "NOT_FOUND", "message": "Resource not found."}), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(405)
    def handle_405(_err):
        if _wants_json():
            return jsonify({"ok": False, "code": "METHOD_NOT_ALLOWED", "message": "Method not allowed."}), 405
        return render_template("errors/404.html"), 405

    @app.errorhandler(500)
    def handle_500(err):
        app.logger.error("Unhandled internal error on %s %s: %s", request.method, request.path, type(err).__name__)
        if _wants_json():
            return jsonify({"ok": False, "code": "INTERNAL_ERROR", "message": "An unexpected error occurred."}), 500
        return render_template("errors/500.html"), 500

    return app
