"""Server-rendered role views, form handlers, and sanitized CSV export for EventSync."""

from __future__ import annotations

import csv
import io
import uuid

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)

from eventsync.db import read_connection, utc_now_iso, write_transaction
from eventsync.security import csrf_protected, login_required, roles_required, sanitize_csv_cell
from eventsync.services import (
    _append_audit,
    batch_issue_participant_codes,
    build_live_snapshot,
    cancel_participant_pass,
    create_event,
    create_session,
    delete_event,
    delete_session,
    issue_participant_code,
    list_audit_entries,
    list_events,
    list_participant_codes,
    list_recent_checkins,
    list_sessions_summary,
    reissue_participant_token,
    revoke_participant_token,
    submit_checkin,
    update_event,
    update_session_controls,
)

views_bp = Blueprint("views", __name__)


@views_bp.route("/")
@login_required
def overview():
    user = g.current_user
    if user["role"] == "checker":
        return redirect(url_for("views.kiosk"))
    if user["role"] == "participant":
        return redirect(url_for("views.passes"))

    db_path = current_app.config["DATABASE_PATH"]
    event_id = request.args.get("event_id", "")
    status = request.args.get("status", "")
    q = request.args.get("q", "")

    snapshot = build_live_snapshot(
        db_path,
        user=user,
        event_id=event_id,
        status=status,
        q=q,
    )
    with read_connection(db_path) as conn:
        events = list_events(db_path, conn=conn)

    return render_template(
        "organizer/overview.html",
        snapshot=snapshot,
        events=events,
        filters={"event_id": event_id, "status": status, "q": q},
    )


@views_bp.route("/kiosk", methods=["GET"])
@roles_required("organizer", "checker")
def kiosk():
    db_path = current_app.config["DATABASE_PATH"]
    code_status = request.args.get("code_status", "")
    q = request.args.get("q", "")

    with read_connection(db_path) as conn:
        sessions = list_sessions_summary(db_path, conn=conn)
        selected_sid = request.args.get("session_id", "").strip().upper()
        if not selected_sid and sessions:
            open_list = [s for s in sessions if s["status"] == "open"]
            selected_sid = open_list[0]["id"] if open_list else sessions[0]["id"]

        selected_session = next((s for s in sessions if s["id"] == selected_sid), None)
        roster = (
            list_participant_codes(db_path, session_id=selected_sid, status=code_status, q=q, limit=80, conn=conn)
            if selected_sid
            else []
        )
        recent_checkins = list_recent_checkins(db_path, session_id=selected_sid, q=q, limit=25, conn=conn)

    return render_template(
        "kiosk/checkin.html",
        sessions=sessions,
        selected_session=selected_session,
        selected_sid=selected_sid,
        roster=roster,
        recent_checkins=recent_checkins,
        filters={"code_status": code_status, "q": q},
        initial_idempotency_key=str(uuid.uuid4()),
    )


@views_bp.route("/kiosk/checkin", methods=["POST"])
@roles_required("organizer", "checker")
@csrf_protected
def kiosk_checkin_post():
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    session_id = request.form.get("session_id", "")
    token_code = request.form.get("token_code", "")
    kiosk_label = request.form.get("kiosk_label", "Kiosk-1")
    idem_key = request.form.get("idempotency_key", "")

    status_code, payload = submit_checkin(
        db_path,
        actor=g.current_user,
        session_id=session_id,
        token_code=token_code,
        kiosk_label=kiosk_label,
        idempotency_key=idem_key,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    return redirect(url_for("views.kiosk", session_id=session_id.strip().upper()))


@views_bp.route("/sessions", methods=["GET"])
@roles_required("organizer")
def sessions_manage():
    db_path = current_app.config["DATABASE_PATH"]
    event_id = request.args.get("event_id", "")
    status = request.args.get("status", "")
    q = request.args.get("q", "")

    with read_connection(db_path) as conn:
        events = list_events(db_path, conn=conn)
        sessions = list_sessions_summary(db_path, event_id=event_id, status=status, q=q, conn=conn)

    return render_template(
        "organizer/sessions.html",
        events=events,
        sessions=sessions,
        filters={"event_id": event_id, "status": status, "q": q},
    )


@views_bp.route("/events/create", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def events_create_post():
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    status_code, payload = create_event(
        db_path,
        actor=g.current_user,
        title=request.form.get("title", ""),
        venue=request.form.get("venue", ""),
        event_date=request.form.get("event_date", ""),
        description=request.form.get("description", ""),
        status=request.form.get("status", "live"),
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 201 else "error")
    return redirect(url_for("views.sessions_manage"))


@views_bp.route("/events/<event_id>/update", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def events_update_post(event_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    status_code, payload = update_event(
        db_path,
        actor=g.current_user,
        event_id=event_id,
        title=request.form.get("title"),
        venue=request.form.get("venue"),
        event_date=request.form.get("event_date"),
        status=request.form.get("status"),
        description=request.form.get("description"),
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    return redirect(url_for("views.sessions_manage"))


@views_bp.route("/events/<event_id>/delete", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def events_delete_post(event_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    force = request.form.get("force", "").lower() in ("1", "true", "on", "yes")
    status_code, payload = delete_event(
        db_path,
        actor=g.current_user,
        event_id=event_id,
        force=force,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    return redirect(url_for("views.sessions_manage"))


@views_bp.route("/sessions/create", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def sessions_create_post():
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        max_seats = int(request.form.get("max_seats", "30"))
    except ValueError:
        flash("Max seats must be a valid integer.", "error")
        return redirect(url_for("views.sessions_manage"))

    status_code, payload = create_session(
        db_path,
        actor=g.current_user,
        event_id=request.form.get("event_id", ""),
        title=request.form.get("title", ""),
        track=request.form.get("track", "Workshop"),
        room=request.form.get("room", ""),
        starts_at=request.form.get("starts_at", ""),
        ends_at=request.form.get("ends_at", ""),
        max_seats=max_seats,
        status=request.form.get("status", "open"),
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 201 else "error")
    return redirect(url_for("views.sessions_manage"))


@views_bp.route("/sessions/<session_id>/update", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def sessions_update_post(session_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    new_status = request.form.get("status")
    max_seats_raw = request.form.get("max_seats")
    version_raw = request.form.get("version")

    try:
        new_max_seats = int(max_seats_raw) if max_seats_raw else None
        expected_version = int(version_raw) if version_raw else None
    except ValueError:
        flash("Invalid numeric capacity or version.", "error")
        return redirect(url_for("views.sessions_manage"))

    status_code, payload = update_session_controls(
        db_path,
        actor=g.current_user,
        session_id=session_id,
        title=request.form.get("title"),
        track=request.form.get("track"),
        room=request.form.get("room"),
        starts_at=request.form.get("starts_at"),
        ends_at=request.form.get("ends_at"),
        new_status=new_status,
        new_max_seats=new_max_seats,
        expected_version=expected_version,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    return redirect(url_for("views.sessions_manage"))


@views_bp.route("/sessions/<session_id>/delete", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def sessions_delete_post(session_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    force = request.form.get("force", "").lower() in ("1", "true", "on", "yes")
    status_code, payload = delete_session(
        db_path,
        actor=g.current_user,
        session_id=session_id,
        force=force,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    return redirect(url_for("views.sessions_manage"))


@views_bp.route("/tokens", methods=["GET"])
@roles_required("organizer")
def tokens():
    db_path = current_app.config["DATABASE_PATH"]
    session_id = request.args.get("session_id", "")
    status = request.args.get("status", "")
    q = request.args.get("q", "")

    with read_connection(db_path) as conn:
        sessions = list_sessions_summary(db_path, conn=conn)
        codes = list_participant_codes(db_path, session_id=session_id, status=status, q=q, limit=150, conn=conn)

    return render_template(
        "organizer/tokens.html",
        sessions=sessions,
        codes=codes,
        default_ttl=current_app.config["DEFAULT_TOKEN_TTL_SECONDS"],
        filters={"session_id": session_id, "status": status, "q": q},
    )


@views_bp.route("/tokens/issue", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def tokens_issue_post():
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        ttl = int(request.form.get("ttl_seconds", str(current_app.config["DEFAULT_TOKEN_TTL_SECONDS"])))
    except ValueError:
        flash("TTL seconds must be a valid integer.", "error")
        return redirect(url_for("views.tokens"))

    status_code, payload = issue_participant_code(
        db_path,
        actor=g.current_user,
        session_id=request.form.get("session_id", ""),
        participant_ref=request.form.get("participant_ref", ""),
        participant_label=request.form.get("participant_label", ""),
        ttl_seconds=ttl,
        owner_user_id=None,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 201 else "error")
    return redirect(url_for("views.tokens", session_id=request.form.get("session_id", "")))


@views_bp.route("/tokens/batch", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def tokens_batch_post():
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        start_num = int(request.form.get("start_number", "2001"))
        count = int(request.form.get("count", "5"))
        ttl = int(request.form.get("ttl_seconds", str(current_app.config["DEFAULT_TOKEN_TTL_SECONDS"])))
    except ValueError:
        flash("Batch start number, count, and TTL must be integers.", "error")
        return redirect(url_for("views.tokens"))

    status_code, payload = batch_issue_participant_codes(
        db_path,
        actor=g.current_user,
        session_id=request.form.get("session_id", ""),
        ref_prefix=request.form.get("ref_prefix", "STU-"),
        start_number=start_num,
        count=count,
        ttl_seconds=ttl,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 201 else "error")
    return redirect(url_for("views.tokens", session_id=request.form.get("session_id", "")))


@views_bp.route("/tokens/<code_id>/reissue", methods=["POST"])
@roles_required("organizer", "participant")
@csrf_protected
def tokens_reissue_post(code_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        ttl = int(request.form.get("ttl_seconds", str(current_app.config["DEFAULT_TOKEN_TTL_SECONDS"])))
    except ValueError:
        ttl = current_app.config["DEFAULT_TOKEN_TTL_SECONDS"]

    status_code, payload = reissue_participant_token(
        db_path,
        actor=g.current_user,
        code_id=code_id,
        ttl_seconds=ttl,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    if g.current_user["role"] == "participant":
        return redirect(url_for("views.passes"))
    return redirect(url_for("views.tokens"))


@views_bp.route("/tokens/<code_id>/revoke", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def tokens_revoke_post(code_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    reason = request.form.get("reason", "Revoked by organizer")
    status_code, payload = revoke_participant_token(
        db_path,
        actor=g.current_user,
        code_id=code_id,
        reason=reason,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    return redirect(url_for("views.tokens"))


@views_bp.route("/passes/<code_id>/cancel", methods=["POST"])
@roles_required("participant", "organizer")
@csrf_protected
def passes_cancel_post(code_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    status_code, payload = cancel_participant_pass(
        db_path,
        actor=g.current_user,
        code_id=code_id,
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 200 else "error")
    if g.current_user["role"] == "organizer" and request.form.get("return_to") == "tokens":
        return redirect(url_for("views.tokens"))
    return redirect(url_for("views.passes"))


@views_bp.route("/audit", methods=["GET"])
@roles_required("organizer")
def audit():
    db_path = current_app.config["DATABASE_PATH"]
    result_filter = request.args.get("result", "")
    action_filter = request.args.get("action", "")
    q = request.args.get("q", "")

    entries = list_audit_entries(
        db_path,
        result=result_filter,
        action=action_filter,
        q=q,
        limit=150,
    )
    return render_template(
        "organizer/audit.html",
        entries=entries,
        filters={"result": result_filter, "action": action_filter, "q": q},
    )


@views_bp.route("/export/checkins.csv", methods=["GET"])
@roles_required("organizer")
def export_checkins_csv():
    db_path = current_app.config["DATABASE_PATH"]
    session_id = request.args.get("session_id", "").strip().upper()
    rows = list_recent_checkins(db_path, session_id=session_id, limit=5000)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["Checkin ID", "Session ID", "Session Title", "Participant Ref", "Participant Label", "Kiosk", "Verified By", "Checked In At (UTC)"]
    )
    for row in rows:
        writer.writerow(
            [
                sanitize_csv_cell(row["id"]),
                sanitize_csv_cell(row["session_id"]),
                sanitize_csv_cell(row["session_title"]),
                sanitize_csv_cell(row["participant_ref"]),
                sanitize_csv_cell(row["participant_label"]),
                sanitize_csv_cell(row["kiosk_label"]),
                sanitize_csv_cell(row["checker_username"]),
                sanitize_csv_cell(row["checked_in_at"]),
            ]
        )

    with write_transaction(db_path) as conn:
        _append_audit(
            conn,
            action="EXPORT_ATTENDANCE",
            actor=g.current_user,
            entity_type="checkin_export",
            entity_id=session_id or "ALL",
            old_state={},
            new_state={"exported_rows": len(rows)},
            result="ACCEPTED",
            reason="Sanitized attendance summary exported.",
            created_at=utc_now_iso(),
        )

    filename = f"eventsync-attendance-{session_id.lower() if session_id else 'all'}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@views_bp.route("/passes", methods=["GET"])
@roles_required("participant", "organizer")
def passes():
    db_path = current_app.config["DATABASE_PATH"]
    user = g.current_user
    event_id = request.args.get("event_id", "")
    q = request.args.get("q", "")

    with read_connection(db_path) as conn:
        events = list_events(db_path, conn=conn)
        sessions = list_sessions_summary(db_path, event_id=event_id, status="open", q=q, conn=conn)
        my_passes = list_participant_codes(db_path, owner_user_id=user["id"], limit=50, conn=conn)

    registered_session_ids = {p["session_id"] for p in my_passes}

    return render_template(
        "participant/passes.html",
        events=events,
        sessions=sessions,
        my_passes=my_passes,
        registered_session_ids=registered_session_ids,
        filters={"event_id": event_id, "q": q},
    )


@views_bp.route("/passes/register", methods=["POST"])
@roles_required("participant", "organizer")
@csrf_protected
def passes_register_post():
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    user = g.current_user
    session_id = request.form.get("session_id", "")
    participant_ref = user.get("participant_ref") or f"STU-{user['id'].split('-')[1]}"
    ttl = current_app.config["DEFAULT_TOKEN_TTL_SECONDS"]

    status_code, payload = issue_participant_code(
        db_path,
        actor=user,
        session_id=session_id,
        participant_ref=participant_ref,
        participant_label=user["display_name"],
        ttl_seconds=ttl,
        owner_user_id=user["id"],
        broker=broker,
    )
    flash(payload["message"], "success" if status_code == 201 else "error")
    return redirect(url_for("views.passes"))
