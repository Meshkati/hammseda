"""Upgrading databases written by older versions of the app."""
import sqlite3
from pathlib import Path

import pytest

from app.db import SCHEMA_VERSION, init_db
from app.telegram import tg_client_id

from .support import ID_KEY, TELEGRAM_SETTINGS, db_bytes, record_clip, telegram_headers, vote

OLD_TABLES = """
CREATE TABLE prompts (id TEXT PRIMARY KEY, domain TEXT NOT NULL, kind TEXT NOT NULL,
    register TEXT NOT NULL, text TEXT NOT NULL, word_count INTEGER NOT NULL,
    est_seconds INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL);
CREATE TABLE votes (recording_id TEXT NOT NULL REFERENCES recordings(id),
    client_id TEXT NOT NULL, is_valid INTEGER NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (recording_id, client_id));
CREATE TABLE recordings (
    id TEXT PRIMARY KEY, prompt_id TEXT NOT NULL REFERENCES prompts(id),
    prompt_text TEXT NOT NULL, audio_key TEXT NOT NULL, mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL, duration_ms INTEGER NOT NULL, email TEXT {email_null},
    display_name TEXT, credit_opt_in INTEGER NOT NULL, consent_version TEXT NOT NULL,
    dataset_license TEXT NOT NULL, client_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', up_votes INTEGER NOT NULL DEFAULT 0,
    down_votes INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL{v1_cols}
);
CREATE INDEX idx_recordings_status ON recordings(status);
CREATE INDEX idx_recordings_prompt ON recordings(prompt_id);
INSERT INTO prompts VALUES ('p1', 'd', 'sentence', 'formal', 'متن', 1, 1, 1, 'now');
"""
V0_TABLES = OLD_TABLES.format(email_null="NOT NULL", v1_cols="")
V1_TABLES = OLD_TABLES.format(
    email_null="", v1_cols=", source TEXT NOT NULL DEFAULT 'web', tg_user_id INTEGER"
)

SARA_BROWSER = "browser-123"
ALI_TG_ID, OTHER_TG_ID = 7770001234, 8880005678


def make_old_db(path: Path, script: str, version: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(script)
    db.execute(f"PRAGMA user_version = {version}")
    db.commit()
    db.close()
    return path


def make_v0_db(directory: Path) -> Path:
    """Schema v0: every recording has an email. One web recording, one vote."""
    return make_old_db(directory / "old.sqlite3", V0_TABLES + f"""
        INSERT INTO recordings VALUES ('r1', 'p1', 'متن', 'a/r1.webm', 'audio/webm', 2000, 3000,
            'someone@example.com', 'Sara', 1, 'v1', 'CC-BY-4.0', '{SARA_BROWSER}', 'pending',
            1, 0, 'now');
        INSERT INTO votes VALUES ('r1', 'voter-1', 1, 'now');
    """, version=0)


def make_v1_db(directory: Path) -> Path:
    """Schema v1: optional emails, raw Telegram ids in client_id and tg_user_id.

    r1 is Sara's web clip; r2 and r3 are Ali's Telegram clips. Ali and another
    Telegram user voted on r1, Sara and the other user voted on r2."""
    rec = "'p1', 'متن', 'a/x.webm', 'audio/webm', 2000, 3000"
    tail = "1, 'v1', 'CC-BY-4.0'"
    ali, other = f"tg-{ALI_TG_ID}", f"tg-{OTHER_TG_ID}"
    return make_old_db(directory / "old.sqlite3", V1_TABLES + f"""
        INSERT INTO recordings VALUES ('r1', {rec}, 'someone@example.com', 'Sara', {tail},
            '{SARA_BROWSER}', 'pending', 1, 1, 'now', 'web', NULL);
        INSERT INTO recordings VALUES ('r2', {rec}, NULL, 'Ali', {tail},
            '{ali}', 'approved', 2, 0, 'now', 'telegram', {ALI_TG_ID});
        INSERT INTO recordings VALUES ('r3', {rec}, 'tg@example.com', NULL, {tail},
            '{ali}', 'pending', 0, 0, 'now', 'telegram', {ALI_TG_ID});
        INSERT INTO votes VALUES ('r1', '{ali}', 1, 'now');
        INSERT INTO votes VALUES ('r1', '{other}', 0, 'now');
        INSERT INTO votes VALUES ('r2', '{SARA_BROWSER}', 1, 'now');
        INSERT INTO votes VALUES ('r2', '{other}', 1, 'now');
    """, version=1)


def query(path: Path, sql: str) -> list[tuple]:
    db = sqlite3.connect(path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def dump(path: Path) -> list[str]:
    db = sqlite3.connect(path)
    try:
        return list(db.iterdump())
    finally:
        db.close()


# ---------------------------------------------------------------------- v0

def test_v0_migration_keeps_recordings(tmp_path):
    # given
    path = make_v0_db(tmp_path)
    # when: there are no Telegram rows, so no hash key is needed
    init_db(path)
    # then
    assert query(path, "SELECT id, display_name, client_id, source, up_votes FROM recordings") \
        == [("r1", "Sara", SARA_BROWSER, "web", 1)]


def test_v0_migration_keeps_votes(tmp_path):
    # given
    path = make_v0_db(tmp_path)
    # when
    init_db(path)
    # then
    assert query(path, "SELECT * FROM votes") == [("r1", "voter-1", 1, "now")]


def test_v0_migration_erases_emails_from_disk(tmp_path):
    # given
    path = make_v0_db(tmp_path)
    assert b"someone@example.com" in db_bytes(tmp_path), "the old database should hold the email"
    # when
    init_db(path)
    # then
    assert b"someone@example.com" not in db_bytes(tmp_path)


# ---------------------------------------------------------------------- v1

def test_v1_migration_without_the_hash_key_is_refused(tmp_path):
    # given
    path = make_v1_db(tmp_path)
    # when / then
    with pytest.raises(RuntimeError, match="HAMSEDA_ID_HASH_KEY"):
        init_db(path)


def test_refused_v1_migration_leaves_the_database_unchanged(tmp_path):
    # given
    path = make_v1_db(tmp_path)
    before = dump(path)
    # when
    with pytest.raises(RuntimeError):
        init_db(path)
    # then
    assert dump(path) == before


def test_v1_migration_keeps_recordings(tmp_path):
    # given
    path = make_v1_db(tmp_path)
    # when
    init_db(path, ID_KEY)
    # then
    assert query(path, "SELECT id, display_name, status, up_votes, source FROM recordings "
                       "ORDER BY id") == [
        ("r1", "Sara", "pending", 1, "web"),
        ("r2", "Ali", "approved", 2, "telegram"),
        ("r3", None, "pending", 0, "telegram"),
    ]


def test_v1_migration_hashes_the_telegram_ids_of_recordings(tmp_path):
    # given
    path = make_v1_db(tmp_path)
    # when
    init_db(path, ID_KEY)
    # then
    ali = tg_client_id(ALI_TG_ID, ID_KEY)
    assert query(path, "SELECT id, client_id FROM recordings ORDER BY id") == [
        ("r1", SARA_BROWSER), ("r2", ali), ("r3", ali),
    ]


def test_v1_migration_hashes_the_telegram_ids_of_votes(tmp_path):
    # given
    path = make_v1_db(tmp_path)
    # when
    init_db(path, ID_KEY)
    # then
    ali, other = tg_client_id(ALI_TG_ID, ID_KEY), tg_client_id(OTHER_TG_ID, ID_KEY)
    assert set(query(path, "SELECT recording_id, client_id, is_valid FROM votes")) == {
        ("r1", ali, 1), ("r1", other, 0), ("r2", SARA_BROWSER, 1), ("r2", other, 1),
    }


@pytest.mark.parametrize("personal_data", [
    b"someone@example.com", b"tg@example.com", str(ALI_TG_ID).encode(),
    str(OTHER_TG_ID).encode(),
])
def test_v1_migration_erases_personal_data_from_disk(tmp_path, personal_data):
    # given
    path = make_v1_db(tmp_path)
    # when
    init_db(path, ID_KEY)
    # then
    assert personal_data not in db_bytes(tmp_path)


# ---------------------------------------------------------------------- v2

V2_TABLES = OLD_TABLES.format(email_null="", v1_cols=", source TEXT NOT NULL DEFAULT 'web'") \
    .replace(" email TEXT ,", "")


def make_v2_db(directory: Path, name: str = "old.sqlite3") -> Path:
    """Schema v2: no identities, and no channel label yet. One web recording."""
    return make_old_db(directory / name, V2_TABLES + f"""
        INSERT INTO recordings VALUES ('r1', 'p1', 'متن', 'a/r1.webm', 'audio/webm', 2000, 3000,
            'Sara', 1, 'v1', 'CC-BY-4.0', '{SARA_BROWSER}', 'approved', 2, 0, 'now', 'web');
    """, version=2)


def test_v2_migration_keeps_recordings(tmp_path):
    # given
    path = make_v2_db(tmp_path)
    # when
    init_db(path)
    # then
    assert query(path, "SELECT id, display_name, client_id, status, up_votes, source "
                       "FROM recordings") == [("r1", "Sara", SARA_BROWSER, "approved", 2, "web")]


def test_v2_migration_leaves_old_recordings_without_a_channel_label(tmp_path):
    # given
    path = make_v2_db(tmp_path)
    # when
    init_db(path)
    # then
    assert query(path, "SELECT ref FROM recordings") == [(None,)]


@pytest.mark.parametrize("make_db", [make_v0_db, make_v2_db])
def test_migration_ends_at_the_current_schema_version(tmp_path, make_db):
    # given
    path = make_db(tmp_path)
    # when
    init_db(path)
    # then
    assert query(path, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_upload_to_a_migrated_v2_database_keeps_its_channel_label(make_client, tmp_path):
    # given
    path = make_v2_db(tmp_path / "var", "hamseda.sqlite3")
    with make_client() as client:
        # when
        record_clip(client, ref="linkedin")
    # then
    assert query(path, "SELECT ref FROM recordings WHERE id != 'r1'") == [("linkedin",)]


def test_migrating_a_migrated_database_changes_nothing(tmp_path):
    # given
    path = make_v1_db(tmp_path)
    init_db(path, ID_KEY)
    migrated = dump(path)
    # when
    init_db(path, ID_KEY)
    # then
    assert dump(path) == migrated


def test_migrated_telegram_author_still_cannot_vote_on_their_own_clip(make_client, tmp_path):
    # given: a v1 clip recorded by Telegram user 1001, before ids were hashed
    make_old_db(tmp_path / "var" / "hamseda.sqlite3", V1_TABLES + """
        INSERT INTO recordings VALUES ('r1', 'p1', 'متن', 'a/x.webm', 'audio/webm', 2000, 3000,
            NULL, 'Sara', 1, 'v1', 'CC-BY-4.0', 'tg-1001', 'pending', 0, 0, 'now', 'telegram', 1001);
    """, version=1)
    with make_client(**TELEGRAM_SETTINGS) as client:
        # when
        response = vote(client, "r1", headers=telegram_headers(1001))
    # then
    assert response.status_code == 403
