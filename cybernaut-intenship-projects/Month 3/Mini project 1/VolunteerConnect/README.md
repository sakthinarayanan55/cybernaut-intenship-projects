# VolunteerConnect - Live Shift Planner

**Django / SRS 10 — Real-Time Multi-Role Volunteer Coordination Portal**

VolunteerConnect prevents overlapping volunteer shift assignments, stale headcounts, and uncoordinated schedule changes with database-enforced constraints, separate role control workspaces, optimistic & transaction locking, idempotent APIs, immutable audit trails, and live browser synchronization.

---

## Key Capabilities

- **Normalized Relational Schema (`planner/models.py`)**: `Zone`, `Volunteer`, `Event`, `Shift`, `Signup`, `Attendance`, `Announcement`, `AuditLog`, `IdempotencyRecord`, and `LiveSyncState` with predictable IDs (`Z-01`, `VOL-001`, `EVT-001`, `SHF-001`, `SIG-0001`, `ATT-0001`, `ANN-0001`, `AUD-00001`), timestamps, and database `CheckConstraint` / partial `UniqueConstraint` rules.
- **Role-Separated Workspaces (`planner/permissions.py`)**:
  - **Volunteer** (`/`, `/schedule/`): Browse shifts, self sign-up (subject to role approval, overlap & capacity rules), view personal schedule, withdraw active signups.
  - **Zone Lead** (`/zone-control/`): Dedicated zone workspace to manage shifts, approve pending signups, assign volunteers, mark attendance, and post notices strictly within assigned zones.
  - **Organizer** (`/organizer/`): Dedicated coordination hub to create/edit events and zones, publish shifts with preset or manually typed custom roles, approve custom volunteer roles, manage global capacity, and export protected CSV rosters.
  - **Administrator** (`/admin-console/`): Dedicated admin console to create new user accounts with custom username & password, assign portal roles and zone scopes, reset passwords, suspend/reactivate accounts, and monitor rejected security events.
- **Concurrency, Conflict & Idempotency (`planner/services.py`)**:
  - SQLite `WAL` mode + `BEGIN IMMEDIATE` transaction locking (and `select_for_update()` compatibility) serializes simultaneous last-seat signups so zero excess-capacity assignments occur.
  - Optimistic version locks (`Shift.version`, `Signup.version`) prevent stale concurrent overwrites (`409 CONFLICT_STALE_VERSION`).
  - `X-Idempotency-Key` deduplicates retries without duplicate signups or conflicting state.
- **Live Sync & Disconnected/Stale Indicator (`static/js/app.js`)**:
  - 2-second version-cursor polling (`/api/live-state/`) + same-browser `BroadcastChannel` updates KPIs, shift vacancies, announcements, and audit activity across open browsers, displaying last update timestamp and revision (`Rev #N`).
  - Transitions automatically to a **Disconnected / Stale** banner when offline, paused, or unreachable.
- **Theme Studio (`static/css/app.css`)**:
  - Pre-paint persistent `Light`, `Dark`, and `Auto (System)` modes plus selectable `Teal`, `Cobalt`, `Indigo`, and `Amber` accents.

---

## Clean Environment Setup & Run Instructions

### 1. Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### 2. Configure environment variables

Copy `.env.example` to `.env` and set `DJANGO_SECRET_KEY`:

```powershell
Copy-Item .env.example .env
```

### 3. Apply database migrations & create your Administrator or seed data

Option A — Create your own Administrator account directly and configure everything manually through the Admin Console:

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Option B — Seed reproducible synthetic demo accounts and shifts for testing:

```powershell
python manage.py migrate
python manage.py seed_demo --reset
python manage.py runserver
```

*(If `DEMO_SEED_PASSWORD` is empty in `.env`, pass `--password <your-dev-password>` or copy the generated password printed to the terminal.)*

---

## Running Automated Tests

```powershell
python manage.py test -v 2
```

All automated checks cover database constraints, predictable IDs, multi-threaded simultaneous last-seat races, time overlaps, custom role approval, mid-session capacity updates, optimistic version locks, idempotency replay/conflict, role-separated workspace access control, Admin account/password creation, CSRF protection, CSV formula sanitization, live state sync, and Vercel runtime configuration.

---

## Deploying to Vercel

VolunteerConnect supports Vercel's zero-configuration Django runtime out of the box:

- Set the Vercel Project **Root Directory** to `cybernaut-intenship-projects/Month 3/Mini project 1/VolunteerConnect`.
- `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, proxy SSL headers (`X-Forwarded-Proto`), WhiteNoise static serving, and writable `/tmp/db.sqlite3` initialization are handled automatically when running on Vercel.
- For persistent production storage across serverless instances, configure `DATABASE_URL` (PostgreSQL, e.g. Neon or Supabase) and `DJANGO_SECRET_KEY` in **Vercel Project Settings -> Environment Variables**, then run `python manage.py migrate` against your production database. Without `DATABASE_URL`, Vercel falls back to an ephemeral `/tmp/db.sqlite3` copy per serverless instance.
