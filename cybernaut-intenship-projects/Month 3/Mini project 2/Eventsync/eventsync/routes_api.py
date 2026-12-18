"""JSON REST and SSE streaming endpoints for EventSync."""

from __future__ import annotations

import os
import queue

from flask import Blueprint, Response, current_app, g, jsonify, request, stream_with_context

from eventsync.db import get_meta_state, read_connection, utc_now_iso
from eventsync.realtime import format_sse_message
from eventsync.security import csrf_protected, login_required, roles_required
from eventsync.services import (
    batch_issue_participant_codes,
    build_live_snapshot,
    cancel_participant_pass,
    create_event,
    create_session,
    delete_event,
    delete_session,
    issue_participant_code,
    list_audit_entries,
    reissue_participant_token,
    revoke_participant_token,
    submit_checkin,
    update_event,
    update_session_controls,
)

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.route("/health", methods=["GET"])
def health():
    db_path = current_app.config["DATABASE_PATH"]
    with read_connection(db_path) as conn:
        meta = get_meta_state(conn)
    return jsonify(
        {
            "ok": True,
            "status": "healthy",
            "database_backend": current_app.config.get("DATABASE_BACKEND", "sqlite"),
            "persistent_database": not bool(current_app.config.get("IS_EPHEMERAL_VERCEL_DB", False)),
            "state_version": meta["state_version"],
            "last_updated_at": meta["last_updated_at"],
            "server_time": utc_now_iso(),
        }
    )


@api_bp.route("/live/snapshot", methods=["GET"])
@login_required
def live_snapshot():
    db_path = current_app.config["DATABASE_PATH"]
    snapshot = build_live_snapshot(
        db_path,
        user=g.current_user,
        event_id=request.args.get("event_id", ""),
        session_id=request.args.get("session_id", ""),
        status=request.args.get("status", ""),
        q=request.args.get("q", ""),
    )
    return jsonify({"ok": True, **snapshot})


@api_bp.route("/stream", methods=["GET"])
@login_required
def stream():
    broker = current_app.extensions["sse_broker"]
    db_path = current_app.config["DATABASE_PATH"]
    single_shot = request.args.get("once") == "1" or current_app.config.get("SSE_SINGLE_SHOT", False)
    is_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))

    def event_generator():
        sub_queue = broker.subscribe()
        try:
            with read_connection(db_path) as conn:
                meta = get_meta_state(conn)
            last_seen_version = int(meta["state_version"])
            if is_vercel:
                yield "retry: 3500\n"
            yield format_sse_message(
                "connected",
                {
                    "version": last_seen_version,
                    "last_updated_at": meta["last_updated_at"],
                    "server_time": utc_now_iso(),
                },
            )
            if single_shot:
                return

            # On Vercel serverless, close cleanly after ~8s so EventSource reconnects without hitting function timeouts.
            max_cycles = 4 if is_vercel else None
            cycles = 0
            while max_cycles is None or cycles < max_cycles:
                cycles += 1
                try:
                    msg = sub_queue.get(timeout=2.0)
                    payload = dict(msg["data"])
                    if "version" in payload:
                        last_seen_version = max(last_seen_version, int(payload["version"]))
                    yield format_sse_message(msg["event"], payload)
                except queue.Empty:
                    with read_connection(db_path) as conn:
                        current_meta = get_meta_state(conn)
                    db_version = int(current_meta["state_version"])
                    if db_version > last_seen_version:
                        last_seen_version = db_version
                        yield format_sse_message(
                            "state_update",
                            {
                                "version": db_version,
                                "action": "SYNC",
                                "timestamp": current_meta["last_updated_at"],
                            },
                        )
                    else:
                        yield format_sse_message(
                            "heartbeat",
                            {
                                "version": last_seen_version,
                                "last_updated_at": current_meta["last_updated_at"],
                                "server_time": utc_now_iso(),
                            },
                        )
        finally:
            broker.unsubscribe(sub_queue)

    return Response(
        stream_with_context(event_generator()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@api_bp.route("/checkin", methods=["POST"])
@roles_required("organizer", "checker")
@csrf_protected
def api_checkin():
    data = request.get_json(silent=True) or request.form
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    idem_key = request.headers.get("X-Idempotency-Key") or data.get("idempotency_key", "")

    status_code, payload = submit_checkin(
        db_path,
        actor=g.current_user,
        session_id=data.get("session_id", ""),
        token_code=data.get("token_code", ""),
        kiosk_label=data.get("kiosk_label", "Kiosk-1"),
        idempotency_key=idem_key,
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/tokens/issue", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def api_tokens_issue():
    data = request.get_json(silent=True) or request.form
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        ttl = int(data.get("ttl_seconds", current_app.config["DEFAULT_TOKEN_TTL_SECONDS"]))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid TTL seconds."}), 400

    status_code, payload = issue_participant_code(
        db_path,
        actor=g.current_user,
        session_id=data.get("session_id", ""),
        participant_ref=data.get("participant_ref", ""),
        participant_label=data.get("participant_label", ""),
        ttl_seconds=ttl,
        owner_user_id=None,
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/tokens/batch", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def api_tokens_batch():
    data = request.get_json(silent=True) or request.form
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        start_number = int(data.get("start_number", 2001))
        count = int(data.get("count", 5))
        ttl = int(data.get("ttl_seconds", current_app.config["DEFAULT_TOKEN_TTL_SECONDS"]))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid batch parameters."}), 400

    status_code, payload = batch_issue_participant_codes(
        db_path,
        actor=g.current_user,
        session_id=data.get("session_id", ""),
        ref_prefix=data.get("ref_prefix", "STU-"),
        start_number=start_number,
        count=count,
        ttl_seconds=ttl,
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/tokens/<code_id>/reissue", methods=["POST"])
@roles_required("organizer", "participant")
@csrf_protected
def api_tokens_reissue(code_id: str):
    data = request.get_json(silent=True) or request.form
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    try:
        ttl = int(data.get("ttl_seconds", current_app.config["DEFAULT_TOKEN_TTL_SECONDS"]))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid TTL seconds."}), 400

    status_code, payload = reissue_participant_token(
        db_path,
        actor=g.current_user,
        code_id=code_id,
        ttl_seconds=ttl,
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/tokens/<code_id>/revoke", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def api_tokens_revoke(code_id: str):
    data = request.get_json(silent=True) or request.form
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    status_code, payload = revoke_participant_token(
        db_path,
        actor=g.current_user,
        code_id=code_id,
        reason=data.get("reason", "Revoked by organizer"),
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/passes/register", methods=["POST"])
@roles_required("participant", "organizer")
@csrf_protected
def api_passes_register():
    data = request.get_json(silent=True) or request.form
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    user = g.current_user
    participant_ref = user.get("participant_ref") or f"STU-{user['id'].split('-')[1]}"

    status_code, payload = issue_participant_code(
        db_path,
        actor=user,
        session_id=data.get("session_id", ""),
        participant_ref=participant_ref,
        participant_label=user["display_name"],
        ttl_seconds=int(current_app.config["DEFAULT_TOKEN_TTL_SECONDS"]),
        owner_user_id=user["id"],
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/passes/<code_id>", methods=["DELETE"])
@roles_required("participant", "organizer")
@csrf_protected
def api_passes_cancel(code_id: str):
    status_code, payload = cancel_participant_pass(
        current_app.config["DATABASE_PATH"],
        actor=g.current_user,
        code_id=code_id,
        broker=current_app.extensions["sse_broker"],
    )
    return jsonify(payload), status_code


@api_bp.route("/events", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def api_events_create():
    data = request.get_json(silent=True) or request.form
    status_code, payload = create_event(
        current_app.config["DATABASE_PATH"],
        actor=g.current_user,
        title=data.get("title", ""),
        venue=data.get("venue", ""),
        event_date=data.get("event_date", ""),
        description=data.get("description", ""),
        status=data.get("status", "live"),
        broker=current_app.extensions["sse_broker"],
    )
    return jsonify(payload), status_code


@api_bp.route("/events/<event_id>", methods=["PATCH", "DELETE"])
@roles_required("organizer")
@csrf_protected
def api_events_modify(event_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    data = request.get_json(silent=True) or request.form

    if request.method == "DELETE":
        force = str(data.get("force", request.args.get("force", ""))).lower() in ("1", "true", "yes")
        status_code, payload = delete_event(
            db_path,
            actor=g.current_user,
            event_id=event_id,
            force=force,
            broker=broker,
        )
        return jsonify(payload), status_code

    status_code, payload = update_event(
        db_path,
        actor=g.current_user,
        event_id=event_id,
        title=data.get("title"),
        venue=data.get("venue"),
        event_date=data.get("event_date"),
        status=data.get("status"),
        description=data.get("description"),
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/sessions", methods=["POST"])
@roles_required("organizer")
@csrf_protected
def api_sessions_create():
    data = request.get_json(silent=True) or request.form
    try:
        max_seats = int(data.get("max_seats", 30))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid seat capacity."}), 400

    status_code, payload = create_session(
        current_app.config["DATABASE_PATH"],
        actor=g.current_user,
        event_id=data.get("event_id", ""),
        title=data.get("title", ""),
        track=data.get("track", "Workshop"),
        room=data.get("room", ""),
        starts_at=data.get("starts_at", ""),
        ends_at=data.get("ends_at", ""),
        max_seats=max_seats,
        status=data.get("status", "open"),
        broker=current_app.extensions["sse_broker"],
    )
    return jsonify(payload), status_code


@api_bp.route("/sessions/<session_id>", methods=["POST", "PATCH", "DELETE"])
@roles_required("organizer")
@csrf_protected
def api_sessions_modify(session_id: str):
    db_path = current_app.config["DATABASE_PATH"]
    broker = current_app.extensions["sse_broker"]
    data = request.get_json(silent=True) or request.form

    if request.method == "DELETE":
        force = str(data.get("force", request.args.get("force", ""))).lower() in ("1", "true", "yes")
        status_code, payload = delete_session(
            db_path,
            actor=g.current_user,
            session_id=session_id,
            force=force,
            broker=broker,
        )
        return jsonify(payload), status_code

    try:
        new_seats = int(data["max_seats"]) if "max_seats" in data and data["max_seats"] is not None else None
        exp_ver = int(data["version"]) if "version" in data and data["version"] is not None else None
    except (TypeError, ValueError):
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": "Invalid numeric parameter."}), 400

    status_code, payload = update_session_controls(
        db_path,
        actor=g.current_user,
        session_id=session_id,
        title=data.get("title"),
        track=data.get("track"),
        room=data.get("room"),
        starts_at=data.get("starts_at"),
        ends_at=data.get("ends_at"),
        new_status=data.get("status"),
        new_max_seats=new_seats,
        expected_version=exp_ver,
        broker=broker,
    )
    return jsonify(payload), status_code


@api_bp.route("/audit", methods=["GET"])
@roles_required("organizer")
def api_audit():
    entries = list_audit_entries(
        current_app.config["DATABASE_PATH"],
        result=request.args.get("result", ""),
        action=request.args.get("action", ""),
        q=request.args.get("q", ""),
        limit=100,
    )
    return jsonify({"ok": True, "entries": entries})
