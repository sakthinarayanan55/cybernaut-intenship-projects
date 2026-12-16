"""Entrypoint and CLI commands for EventSync - Live Workshop Check-In."""

from __future__ import annotations

import getpass
import os
import threading

import click
from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

from eventsync import create_app
from eventsync.db import init_database
from eventsync.services import create_user
from seed import seed_database

# Enable persistent HTTP/1.1 connections so browsers reuse TCP sockets across assets & API calls.
WSGIRequestHandler.protocol_version = "HTTP/1.1"

app = create_app()


class FastLoopbackServer(ThreadedWSGIServer):
    """High-backlog daemon-threaded WSGI server for responsive multi-tab local execution."""

    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = True


@app.cli.command("init-db")
def init_db_cmd() -> None:
    """Apply pending SQLite schema migrations."""
    applied = init_database(app.config["DATABASE_PATH"])
    if applied:
        click.echo(f"Applied migrations: {', '.join(applied)}")
    else:
        click.echo("Database schema is already up to date.")


@app.cli.command("seed-db")
def seed_db_cmd() -> None:
    """Seed sample events, sessions, codes, and local role accounts."""
    res = seed_database(app.config["DATABASE_PATH"])
    if res.get("seeded"):
        click.echo("Database seeded successfully.")
        for role, info in res.get("credentials", {}).items():
            click.echo(f"  {role}: username={info['username']} password={info['password']}")
    else:
        click.echo(f"Skipped: {res.get('reason')}")


@app.cli.command("create-user")
@click.option("--username", required=True)
@click.option("--display-name", required=True)
@click.option("--role", type=click.Choice(["organizer", "checker", "participant"]), required=True)
@click.option("--password", default="", help="Prompted interactively if omitted.")
def create_user_cmd(username: str, display_name: str, role: str, password: str) -> None:
    """Create an application user with hashed credentials."""
    pw = password or getpass.getpass("Password: ")
    ok, msg, user = create_user(
        app.config["DATABASE_PATH"],
        username=username,
        display_name=display_name,
        password=pw,
        role=role,
    )
    if not ok:
        raise click.ClickException(msg)
    click.echo(f"Created {user['role']} '{user['username']}' ({user['id']}).")


def run_dual_loopback_server(port: int) -> None:
    """Serve both 127.0.0.1 and ::1 on the same port to eliminate Windows localhost IPv6 fallback lag."""
    srv4 = FastLoopbackServer("127.0.0.1", port, app)
    srv6 = None
    try:
        srv6 = FastLoopbackServer("::1", port, app)
    except OSError:
        srv6 = None

    print(f" * EventSync running on http://127.0.0.1:{port} and http://localhost:{port}")
    if srv6 is not None:
        t6 = threading.Thread(target=srv6.serve_forever, daemon=True)
        t6.start()
    try:
        srv4.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv4.shutdown()
        if srv6 is not None:
            srv6.shutdown()


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1").strip()
    port = int(os.environ.get("PORT", "5000"))
    if host in ("127.0.0.1", "localhost"):
        run_dual_loopback_server(port)
    else:
        app.run(host=host, port=port, debug=False, threaded=True)
