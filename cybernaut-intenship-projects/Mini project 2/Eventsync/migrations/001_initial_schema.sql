-- EventSync - Live Workshop Check-In
-- Migration 001: Normalized relational schema, strict constraints, predictable ID sequences, and indexes.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS id_sequences (
    prefix TEXT PRIMARY KEY,
    last_value INTEGER NOT NULL DEFAULT 0 CHECK (last_value >= 0)
);

CREATE TABLE IF NOT EXISTS meta_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state_version INTEGER NOT NULL DEFAULT 1,
    last_updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('organizer', 'checker', 'participant')),
    participant_ref TEXT UNIQUE,
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    venue TEXT NOT NULL,
    event_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'live' CHECK (status IN ('upcoming', 'live', 'completed', 'archived')),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    track TEXT NOT NULL DEFAULT 'General',
    room TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('draft', 'open', 'paused', 'closed')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_capacities (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    max_seats INTEGER NOT NULL CHECK (max_seats > 0 AND max_seats <= 5000),
    checked_in_count INTEGER NOT NULL DEFAULT 0 CHECK (checked_in_count >= 0 AND checked_in_count <= max_seats),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS participant_codes (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    participant_ref TEXT NOT NULL,
    participant_label TEXT NOT NULL,
    token_code TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'checked_in', 'revoked')),
    ttl_seconds INTEGER NOT NULL CHECK (ttl_seconds >= 10 AND ttl_seconds <= 86400),
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    issued_by TEXT REFERENCES users(id),
    owner_user_id TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL,
    UNIQUE (session_id, participant_ref)
);

CREATE TABLE IF NOT EXISTS checkins (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    participant_code_id TEXT NOT NULL UNIQUE REFERENCES participant_codes(id),
    participant_ref TEXT NOT NULL,
    token_code_used TEXT NOT NULL,
    kiosk_label TEXT NOT NULL DEFAULT 'Desk-1',
    checked_in_by TEXT NOT NULL REFERENCES users(id),
    checked_in_at TEXT NOT NULL,
    idempotency_key TEXT,
    UNIQUE (session_id, participant_ref)
);

CREATE TABLE IF NOT EXISTS idempotency_records (
    idempotency_key TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (idempotency_key, endpoint, actor_id)
);

CREATE TABLE IF NOT EXISTS audit_entries (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    action TEXT NOT NULL,
    actor_id TEXT,
    actor_username TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    old_state TEXT NOT NULL DEFAULT '{}',
    new_state TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL CHECK (result IN ('ACCEPTED', 'REJECTED', 'CONFLICT', 'DENIED')),
    reason TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_sessions_event_status ON sessions(event_id, status);
CREATE INDEX IF NOT EXISTS idx_participant_codes_session_status ON participant_codes(session_id, status);
CREATE INDEX IF NOT EXISTS idx_participant_codes_owner ON participant_codes(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_participant_codes_token ON participant_codes(token_code);
CREATE INDEX IF NOT EXISTS idx_checkins_session_time ON checkins(session_id, checked_in_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_entries(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_result_action ON audit_entries(result, action);
