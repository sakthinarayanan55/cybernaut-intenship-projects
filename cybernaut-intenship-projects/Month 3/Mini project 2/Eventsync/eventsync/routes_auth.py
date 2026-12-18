"""Authentication, role-based entry, and account settings routes for EventSync."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from eventsync.security import csrf_protected, get_csrf_token, login_required
from eventsync.services import (
    authenticate_user,
    count_users,
    create_user,
    get_builtin_staff_credentials,
    get_login_stats,
    record_security_denial,
    update_user_account,
)

auth_bp = Blueprint("auth", __name__)


def _home_for_role(role: str) -> str:
    if role == "checker":
        return url_for("views.kiosk")
    if role == "participant":
        return url_for("views.passes")
    return url_for("views.overview")


def _safe_next_url(candidate: str | None, fallback: str) -> str:
    if candidate and candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return fallback


@auth_bp.route("/login", methods=["GET", "POST"])
@auth_bp.route("/auth", methods=["GET", "POST"])
@csrf_protected
def entry():
    if g.current_user:
        return redirect(_home_for_role(g.current_user["role"]))

    db_path = current_app.config["DATABASE_PATH"]
    allow_roles = False
    has_users = count_users(db_path) > 0
    login_stats = get_login_stats(db_path)
    active_tab = request.args.get("tab", "signin")
    next_url = request.args.get("next", "")

    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        next_target = request.form.get("next", "")

        ok, msg, user = authenticate_user(db_path, username, password)
        if not ok or not user:
            flash(msg, "error")
            return (
                render_template(
                    "auth/entry.html",
                    active_tab="signin",
                    allow_roles=allow_roles,
                    has_users=has_users,
                    login_stats=login_stats,
                    next_url=next_target,
                    prefill_username=username,
                    builtin_staff=get_builtin_staff_credentials(),
                ),
                401,
            )

        session.clear()
        session["user_id"] = user["id"]
        session.permanent = True
        get_csrf_token()
        return redirect(_safe_next_url(next_target, _home_for_role(user["role"])))

    return render_template(
        "auth/entry.html",
        active_tab=active_tab if active_tab in ("signin", "register") else "signin",
        allow_roles=allow_roles,
        has_users=has_users,
        login_stats=login_stats,
        next_url=next_url,
        prefill_username="",
        builtin_staff=get_builtin_staff_credentials(),
    )


@auth_bp.route("/register", methods=["POST"])
@csrf_protected
def register():
    if g.current_user:
        return redirect(_home_for_role(g.current_user["role"]))

    db_path = current_app.config["DATABASE_PATH"]
    allow_roles = False
    has_users = count_users(db_path) > 0
    login_stats = get_login_stats(db_path)

    display_name = request.form.get("display_name", "")
    username = request.form.get("username", "")
    password = request.form.get("password", "")
    requested_role = request.form.get("role", "participant").strip().lower()

    if requested_role not in ("", "participant"):
        record_security_denial(
            db_path=db_path,
            actor=None,
            action="ROLE_ESCALATION_BLOCKED",
            entity_type="auth",
            entity_id=username.strip() or "register",
            reason=f"Public registration blocked attempted role '{requested_role}'.",
        )
        flash(
            "Public registration creates Participant accounts only. Sign in with a built-in Organizer or Checker account.",
            "error",
        )
        return (
            render_template(
                "auth/entry.html",
                active_tab="register",
                allow_roles=allow_roles,
                has_users=has_users,
                login_stats=login_stats,
                next_url="",
                prefill_username=username,
                prefill_display=display_name,
                prefill_role="participant",
                builtin_staff=get_builtin_staff_credentials(),
            ),
            403,
        )

    role = "participant"

    ok, msg, user = create_user(
        db_path,
        username=username,
        display_name=display_name,
        password=password,
        role=role,
    )
    if not ok or not user:
        flash(msg, "error")
        return (
            render_template(
                "auth/entry.html",
                active_tab="register",
                allow_roles=allow_roles,
                has_users=has_users,
                login_stats=login_stats,
                next_url="",
                prefill_username=username,
                prefill_display=display_name,
                prefill_role=role,
                builtin_staff=get_builtin_staff_credentials(),
            ),
            400,
        )

    session.clear()
    session["user_id"] = user["id"]
    session.permanent = True
    get_csrf_token()
    flash(f"Signed in as {user['display_name']} ({user['role'].title()}).", "success")
    return redirect(_home_for_role(user["role"]))


@auth_bp.route("/account", methods=["GET", "POST"])
@login_required
@csrf_protected
def account():
    db_path = current_app.config["DATABASE_PATH"]
    if request.method == "POST":
        ok, msg = update_user_account(
            db_path,
            actor=g.current_user,
            display_name=request.form.get("display_name", ""),
            current_password=request.form.get("current_password", ""),
            new_password=request.form.get("new_password", ""),
        )
        flash(msg, "success" if ok else "error")
        return redirect(url_for("auth.account"))

    return render_template("auth/account.html")


@auth_bp.route("/logout", methods=["POST"])
@csrf_protected
def logout():
    session.clear()
    flash("You have signed out.", "info")
    return redirect(url_for("auth.entry"))
