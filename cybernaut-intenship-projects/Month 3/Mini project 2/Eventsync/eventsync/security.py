"""Security, CSRF protection, password hashing, RBAC decorators, and PII/input guards."""

from __future__ import annotations

import hmac
import re
import secrets
from functools import wraps
from typing import Callable

from flask import (
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
PARTICIPANT_REF_RE = re.compile(r"^[A-Z0-9_-]{3,24}$")
TOKEN_CODE_RE = re.compile(r"^[A-Z0-9-]{4,24}$")
EMAIL_LIKE_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
LONG_DIGITS_RE = re.compile(r"\d{10,}")


def hash_password(password: str) -> str:
    """Hash a plaintext password using fast, strong salted PBKDF2-SHA256."""
    return generate_password_hash(password, method="pbkdf2:sha256:150000")


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a password against its stored hash."""
    if not password_hash or not password:
        return False
    return check_password_hash(password_hash, password)


def get_csrf_token() -> str:
    """Return the active session CSRF token, generating one if absent."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return str(token)


def validate_csrf_request() -> bool:
    """Verify CSRF token from form field or X-CSRF-Token header."""
    expected = session.get("_csrf_token")
    if not expected:
        return False
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


def _is_api_request() -> bool:
    return (
        request.path.startswith("/api/")
        or request.accept_mimetypes.best == "application/json"
        or request.is_json
    )


def _record_denied_audit(action: str, entity_type: str, entity_id: str, reason: str) -> None:
    """Write a DENIED audit entry cleanly without breaking request handling."""
    from eventsync.services import record_security_denial

    actor = getattr(g, "current_user", None)
    record_security_denial(
        db_path=current_app.config["DATABASE_PATH"],
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        reason=reason,
    )


def csrf_protected(fn: Callable) -> Callable:
    """Enforce CSRF token validation on state-changing routes."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if not validate_csrf_request():
                _record_denied_audit(
                    action="CSRF_VALIDATION",
                    entity_type="route",
                    entity_id=request.path,
                    reason="Missing or invalid CSRF token.",
                )
                if _is_api_request():
                    return (
                        jsonify(
                            {
                                "ok": False,
                                "code": "CSRF_FAILED",
                                "message": "Security validation failed. Refresh the page and try again.",
                            }
                        ),
                        403,
                    )
                return (
                    render_template(
                        "errors/403.html",
                        reason="Security validation failed (invalid CSRF token). Please refresh and retry.",
                    ),
                    403,
                )
        return fn(*args, **kwargs)

    return wrapper


def login_required(fn: Callable) -> Callable:
    """Require an authenticated active session."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not getattr(g, "current_user", None):
            if _is_api_request():
                return (
                    jsonify(
                        {
                            "ok": False,
                            "code": "UNAUTHORIZED",
                            "message": "Authentication required.",
                        }
                    ),
                    401,
                )
            return redirect(url_for("auth.entry", next=request.full_path.rstrip("?")))
        return fn(*args, **kwargs)

    return wrapper


def roles_required(*allowed_roles: str) -> Callable:
    """Require authentication and membership in one of the specified roles."""

    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = getattr(g, "current_user", None)
            if not user:
                if _is_api_request():
                    return (
                        jsonify(
                            {
                                "ok": False,
                                "code": "UNAUTHORIZED",
                                "message": "Authentication required.",
                            }
                        ),
                        401,
                    )
                return redirect(url_for("auth.entry", next=request.full_path.rstrip("?")))

            if user["role"] not in allowed_roles:
                reason = (
                    f"Role '{user['role']}' is not permitted for {request.method} {request.path}."
                )
                _record_denied_audit(
                    action="UNAUTHORIZED_ACCESS",
                    entity_type="route",
                    entity_id=request.path,
                    reason=reason,
                )
                if _is_api_request():
                    return (
                        jsonify(
                            {
                                "ok": False,
                                "code": "FORBIDDEN",
                                "message": "You do not have permission to perform this action.",
                            }
                        ),
                        403,
                    )
                return (
                    render_template(
                        "errors/403.html",
                        reason=f"Your role ({user['role'].title()}) does not have permission to access this view.",
                    ),
                    403,
                )
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def validate_username(username: str) -> str | None:
    cleaned = username.strip()
    if not USERNAME_RE.match(cleaned):
        return "Username must be 3-32 characters using letters, numbers, '.', '_' or '-'."
    return None


def validate_participant_ref(ref: str) -> str | None:
    cleaned = ref.strip().upper()
    if not PARTICIPANT_REF_RE.match(cleaned):
        return "Participant code must be 3-24 characters (A-Z, 0-9, '-' or '_')."
    if LONG_DIGITS_RE.search(cleaned):
        return "Use a synthetic campus/workshop handle rather than phone or national ID numbers."
    return None


def validate_minimal_label(label: str, field_name: str = "Display label") -> str | None:
    cleaned = label.strip()
    if len(cleaned) < 2 or len(cleaned) > 60:
        return f"{field_name} must be between 2 and 60 characters."
    if EMAIL_LIKE_RE.search(cleaned) or LONG_DIGITS_RE.search(cleaned):
        return f"{field_name} must not contain personal email addresses, phone numbers, or ID numbers."
    return None


def sanitize_csv_cell(value: object) -> str:
    """Prevent spreadsheet formula injection when exporting CSV files."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text
