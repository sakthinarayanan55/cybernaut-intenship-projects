# EventSync — Live Workshop Check-In

A real-time Flask workshop registration, short-lived check-in token, and live attendance synchronization application backed by SQLite (WAL mode) and Server-Sent Events (SSE).

## Key Features

- **Role-Based Access Control**: Server-side enforced roles (`organizer`, `checker`, `participant`) with PBKDF2/scrypt password hashing, HTTP-only session cookies, and CSRF token protection.
- **Short-Lived Check-In Tokens**: Configurable token TTL (`20s`–`24h`), live expiry countdowns, participant refresh/reissue, and organizer revocation.
- **Duplicate & Race Protection**: Atomic SQLite `BEGIN IMMEDIATE` transactions, `UNIQUE` database check-in constraints, seat-capacity checks, `X-Idempotency-Key` replay handling, and optimistic session versioning.
- **Real-Time Multi-Browser Updates**: In-process SSE stream (`/api/stream`) with live sync timestamps, automatic stale/disconnected indicators, and reconnect recovery.
- **Server-Side Filtering & Audit Trail**: Parameterized SQL search/filters, empty and permission-denied states, sanitized CSV export, and full audit history capturing accepted, rejected, conflicted, and denied actions.
- **Event & Session Management**: Full create, edit, quick status toggle (`Open` / `Pause`), and force-guarded delete controls for events and sessions, plus batch walk-in token generation and participant pass cancellation.
- **Clean Sidebar UI & Dark Mode**: Spacious full-width tables, Indigo-Emerald palette, persistent Light/Dark toggle, live check-in toasts, and optional Kiosk audio feedback.

## Clean Environment Setup

1. Create and activate a virtual environment (optional if packages are already installed):
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. Configure environment variables:
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` to set a strong `SECRET_KEY` (never commit `.env`).

3. Initialize the database schema and seed sample workshop data:
   ```powershell
   py seed.py
   ```
   `seed.py` creates sample events, sessions, active/expired/revoked tokens, and local role accounts (printing the generated local passwords and writing them to the gitignored `instance/local_demo_accounts.txt` file).

4. Start the application:
   ```powershell
   py app.py
   ```
   Open `http://127.0.0.1:5000` in two browser windows to observe live SSE synchronization across desks.

## Running Automated Tests

```powershell
py -m pytest -v
```
