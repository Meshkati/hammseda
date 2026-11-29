"""SQLite schema and connection helpers."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompts (
    id          TEXT PRIMARY KEY,
    domain      TEXT NOT NULL,
    kind        TEXT NOT NULL,              -- sentence | paragraph | long
    register    TEXT NOT NULL,              -- formal | colloquial
    text        TEXT NOT NULL,
    word_count  INTEGER NOT NULL,
    est_seconds INTEGER NOT NULL,
    active      INTEGER NOT NULL DEFAULT 1, -- 0 once removed from data/prompts
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recordings (
    id              TEXT PRIMARY KEY,
    prompt_id       TEXT NOT NULL REFERENCES prompts(id),
    prompt_text     TEXT NOT NULL,          -- snapshot of exactly what was shown
    audio_key       TEXT NOT NULL,          -- path relative to the audio dir
    mime_type       TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    duration_ms     INTEGER NOT NULL,       -- reported by the browser
    email           TEXT NOT NULL,          -- PRIVATE: never exported or published
    display_name    TEXT,                   -- optional, chosen by the contributor
    credit_opt_in   INTEGER NOT NULL,       -- 1 = list display_name in dataset credits
    consent_version TEXT NOT NULL,          -- consent text the contributor accepted
    dataset_license TEXT NOT NULL,
    client_id       TEXT NOT NULL,          -- anonymous per-browser id
    status          TEXT NOT NULL DEFAULT 'pending', -- pending | approved | rejected
    up_votes        INTEGER NOT NULL DEFAULT 0,
    down_votes      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recordings_status ON recordings(status);
CREATE INDEX IF NOT EXISTS idx_recordings_prompt ON recordings(prompt_id);

CREATE TABLE IF NOT EXISTS votes (
    recording_id TEXT NOT NULL REFERENCES recordings(id),
    client_id    TEXT NOT NULL,
    is_valid     INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (recording_id, client_id)
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
    finally:
        conn.close()
