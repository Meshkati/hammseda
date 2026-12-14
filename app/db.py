"""SQLite schema and connection helpers."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .telegram import CLIENT_ID_PREFIX, tg_client_id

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
    display_name    TEXT,                   -- optional, chosen by the contributor
    credit_opt_in   INTEGER NOT NULL,       -- 1 = list display_name in dataset credits
    consent_version TEXT NOT NULL,          -- consent text the contributor accepted
    dataset_license TEXT NOT NULL,
    client_id       TEXT NOT NULL,          -- anonymous per-browser id, or tg-<keyed hash
                                            -- of the Telegram user id> (never the raw id)
    status          TEXT NOT NULL DEFAULT 'pending', -- pending | approved | rejected
    up_votes        INTEGER NOT NULL DEFAULT 0,
    down_votes      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    source          TEXT NOT NULL DEFAULT 'web', -- web | telegram
    ref             TEXT                    -- channel label of the link the contributor
                                            -- arrived by (?ref=linkedin), if any
);
"""

# Bump when the schema changes, and add a step to migrate().
SCHEMA_VERSION = 4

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

CREATE TABLE IF NOT EXISTS votes (
    recording_id TEXT NOT NULL REFERENCES recordings(id),
    client_id    TEXT NOT NULL,
    is_valid     INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (recording_id, client_id)
);
"""

QC_SCHEMA = """
CREATE TABLE IF NOT EXISTS qc_reviewers (
    username TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS qc_sessions (
    digest TEXT PRIMARY KEY,
    reviewer TEXT NOT NULL REFERENCES qc_reviewers(username) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS qc_examples (
    position INTEGER PRIMARY KEY CHECK(position BETWEEN 1 AND 10),
    recording_id TEXT UNIQUE NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    expected TEXT NOT NULL CHECK(expected IN ('yes', 'no', 'unsure')),
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qc_tasks (
    reviewer TEXT NOT NULL REFERENCES qc_reviewers(username),
    recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    token TEXT UNIQUE NOT NULL,
    answer TEXT CHECK(answer IN ('yes', 'no', 'unsure')),
    answered_at TEXT,
    -- An answered practice task stays open until feedback is acknowledged.
    finished INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (reviewer, recording_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS qc_one_open ON qc_tasks(reviewer) WHERE finished=0;
CREATE INDEX IF NOT EXISTS qc_by_recording ON qc_tasks(recording_id);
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


def init_db(path: Path, id_hash_key: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        has_recordings = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'recordings'"
        ).fetchone()
        if has_recordings:
            migrate(conn, id_hash_key)
        else:
            conn.execute(RECORDINGS_DDL.format(table="recordings"))
            conn.executescript(QC_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.executescript(INDEXES)
    finally:
        conn.close()


def migrate(conn: sqlite3.Connection, id_hash_key: str = "") -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 2:
        _migrate_to_v2(conn, id_hash_key)
    if version < 3:
        # v3 adds the channel label. The v2 step builds the table from the
        # current DDL, so a database that just went through it already has it.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(recordings)")}
        if "ref" not in cols:
            conn.execute("ALTER TABLE recordings ADD COLUMN ref TEXT")
        conn.execute("PRAGMA user_version = 3")
    if version < 4:
        conn.executescript(QC_SCHEMA)
        conn.execute("PRAGMA user_version = 4")


def _migrate_to_v2(conn: sqlite3.Connection, id_hash_key: str) -> None:
    # v1 made email optional and added source and tg_user_id (Telegram).
    # v2 stops storing identities: email and tg_user_id are dropped, and the
    # raw Telegram id inside client_id ("tg-123456789") becomes a keyed hash.
    # SQLite can't change columns in place, so rebuild the table
    # (https://www.sqlite.org/lang_altertable.html#otheralter). Starting from
    # v0 or v1 is the same step: copy the columns that still exist.
    old_cols = {r["name"] for r in conn.execute("PRAGMA table_info(recordings)")}
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(RECORDINGS_DDL.format(table="recordings_new"))
        new_cols = [r["name"] for r in conn.execute("PRAGMA table_info(recordings_new)")]
        cols = ", ".join(c for c in new_cols if c in old_cols)
        conn.execute(f"INSERT INTO recordings_new ({cols}) SELECT {cols} FROM recordings")
        conn.execute("DROP TABLE recordings")
        conn.execute("ALTER TABLE recordings_new RENAME TO recordings")

        n = len(CLIENT_ID_PREFIX)
        raw_ids = [
            r[0]
            for r in conn.execute(
                "SELECT client_id FROM recordings WHERE substr(client_id, 1, ?) = ? "
                "UNION SELECT client_id FROM votes WHERE substr(client_id, 1, ?) = ?",
                (n, CLIENT_ID_PREFIX, n, CLIENT_ID_PREFIX),
            )
            if r[0][n:].isdigit()
        ]
        if raw_ids and not id_hash_key:
            raise RuntimeError(
                "HAMSEDA_ID_HASH_KEY must be set to migrate the stored Telegram ids"
            )
        for raw in raw_ids:
            hashed = tg_client_id(raw[n:], id_hash_key)
            conn.execute("UPDATE recordings SET client_id = ? WHERE client_id = ?", (hashed, raw))
            conn.execute("UPDATE votes SET client_id = ? WHERE client_id = ?", (hashed, raw))

        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("foreign key check failed while migrating recordings")
        conn.execute("PRAGMA user_version = 2")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    # The dropped emails and ids are still in the file's free pages and in the
    # WAL until both are rewritten.
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
