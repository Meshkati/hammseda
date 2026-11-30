"""SQLite schema and connection helpers."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

# {table} lets the migration build the new shape under a temporary name.
RECORDINGS_DDL = """
CREATE TABLE IF NOT EXISTS {table} (
    id              TEXT PRIMARY KEY,
    prompt_id       TEXT NOT NULL REFERENCES prompts(id),
    prompt_text     TEXT NOT NULL,          -- snapshot of exactly what was shown
    audio_key       TEXT NOT NULL,          -- path relative to the audio dir
    mime_type       TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    duration_ms     INTEGER NOT NULL,       -- reported by the browser
    email           TEXT,                   -- PRIVATE: never exported or published.
                                            -- Required on the web, optional in Telegram
    display_name    TEXT,                   -- optional, chosen by the contributor
    credit_opt_in   INTEGER NOT NULL,       -- 1 = list display_name in dataset credits
    consent_version TEXT NOT NULL,          -- consent text the contributor accepted
    dataset_license TEXT NOT NULL,
    client_id       TEXT NOT NULL,          -- anonymous per-browser id, or tg-<user id>
    status          TEXT NOT NULL DEFAULT 'pending', -- pending | approved | rejected
    up_votes        INTEGER NOT NULL DEFAULT 0,
    down_votes      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    source          TEXT NOT NULL DEFAULT 'web', -- web | telegram
    tg_user_id      INTEGER                 -- PRIVATE: Telegram account, never published
);
"""

# Bump when the schema changes, and add a step to migrate().
SCHEMA_VERSION = 2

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
    updated_at  TEXT NOT NULL,
    source      TEXT,                       -- where the idea comes from; shown under
                                            -- the text, never part of the transcript
    source_url  TEXT
);

CREATE TABLE IF NOT EXISTS votes (
    recording_id TEXT NOT NULL REFERENCES recordings(id),
    client_id    TEXT NOT NULL,
    is_valid     INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (recording_id, client_id)
);
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_recordings_status ON recordings(status);
CREATE INDEX IF NOT EXISTS idx_recordings_prompt ON recordings(prompt_id);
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
        has_recordings = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'recordings'"
        ).fetchone()
        if has_recordings:
            migrate(conn)
        else:
            conn.execute(RECORDINGS_DDL.format(table="recordings"))
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.executescript(INDEXES)
    finally:
        conn.close()


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        # v1: email becomes optional (Telegram), plus source and tg_user_id.
        # SQLite can't drop NOT NULL in place, so rebuild the table
        # (https://www.sqlite.org/lang_altertable.html#otheralter).
        old_cols = [r["name"] for r in conn.execute("PRAGMA table_info(recordings)")]
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(RECORDINGS_DDL.format(table="recordings_new"))
            cols = ", ".join(old_cols)
            conn.execute(f"INSERT INTO recordings_new ({cols}) SELECT {cols} FROM recordings")
            conn.execute("DROP TABLE recordings")
            conn.execute("ALTER TABLE recordings_new RENAME TO recordings")
            if conn.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("foreign key check failed while migrating recordings")
            conn.execute("PRAGMA user_version = 1")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    if version < 2:
        # v2: prompts can credit the source of their idea (source, source_url).
        have = {r["name"] for r in conn.execute("PRAGMA table_info(prompts)")}
        for col in ("source", "source_url"):
            if col not in have:
                conn.execute(f"ALTER TABLE prompts ADD COLUMN {col} TEXT")
        conn.execute("PRAGMA user_version = 2")
