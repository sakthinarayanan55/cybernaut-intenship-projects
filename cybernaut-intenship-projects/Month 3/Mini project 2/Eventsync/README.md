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
   Public signup on `/login` creates **Participant** accounts only. Built-in staff accounts (**Organizer**: `organizer_lead` / `Organizer@2026`, **Checker**: `kiosk_checker` / `Checker@2026`, overridable via `SEED_ORGANIZER_PASSWORD` and `SEED_CHECKER_PASSWORD`) are created automatically on startup and seeded by `seed.py`.

4. Start the application:
   ```powershell
   py app.py
   ```
   Open `http://127.0.0.1:5000` in two browser windows to observe live SSE synchronization across desks.

## Running Automated Tests

```powershell
py -m pytest -v
```

## Deploying on Vercel (Multi-Device Cloud Sync)

1. Push the updated `Eventsync/` folder (including [vercel.json](vercel.json) and [api/index.py](api/index.py)) to your GitHub repository.
2. In the Vercel dashboard (**Project Settings → General → Root Directory**), set the Root Directory to:
   `cybernaut-intenship-projects/Month 3/Mini project 2/Eventsync`
3. **Connect a shared database so accounts, events, and check-ins sync across all devices:**
   - Option A (Easiest in Vercel): Open your Vercel project → **Storage → Create / Connect Database** → choose **Neon Serverless Postgres** (or **Supabase** / **Postgres**). Vercel automatically injects `DATABASE_URL` / `POSTGRES_URL` into Environment Variables.
   - Option B (Turso / libSQL): Add `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` in **Project Settings → Environment Variables**.
4. Optionally set `SECRET_KEY` in **Environment Variables** (when a shared Postgres or Turso database is connected, EventSync also automatically persists a shared signing secret in `app_settings` across all serverless instances).
5. **Redeploy**. Without a cloud database URL, Vercel falls back cleanly to temporary per-instance `/tmp/eventsync.db` for single-session demos.
