import hashlib
import hmac
import json
import sqlite3
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import init_db
from app.main import create_app
from app.telegram import InvalidInitData, tg_client_id, verify_init_data

from .test_api import FAKE_WEBM, PROMPTS

TOKEN = "123456:TEST-not-a-real-token"
SECRET = "webhook-secret-for-tests"
ID_KEY = "id-hash-key-for-tests"


def make_init_data(user_id=1001, token=TOKEN, auth_date=None, signature=None, sign_signature=True):
    fields = {
        "query_id": "AAH-test",
        "user": json.dumps({"id": user_id, "first_name": "سارا", "last_name": "Rahimi",
                            "username": "sara"}, ensure_ascii=False, separators=(",", ":")),
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
    }
    if signature is not None:
        fields["signature"] = signature
    signed = {k: v for k, v in fields.items() if sign_signature or k != "signature"}
    check = "\n".join(f"{k}={v}" for k, v in sorted(signed.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


# ------------------------------------------------------------ initData check

def test_verify_init_data_accepts_valid():
    user = verify_init_data(make_init_data(), TOKEN, 3600)
    assert user.id == 1001 and user.full_name == "سارا Rahimi"


def test_tg_client_id_is_a_keyed_hash():
    cid = tg_client_id(1001, ID_KEY)
    assert cid.startswith("tg-") and len(cid) == 35 and "1001" not in cid
    assert cid == tg_client_id("1001", ID_KEY)  # stable, int or str
    assert cid != tg_client_id(1002, ID_KEY)
    assert cid != tg_client_id(1001, "another-key-for-tests")


@pytest.mark.parametrize("sign_signature", [True, False])
def test_verify_init_data_with_signature_field(sign_signature):
    data = make_init_data(signature="ed25519sig", sign_signature=sign_signature)
    assert verify_init_data(data, TOKEN, 3600).id == 1001


def test_verify_init_data_rejects_bad_input():
    good = make_init_data()
    with pytest.raises(InvalidInitData):
        verify_init_data(good, "999:other-token", 3600)
    with pytest.raises(InvalidInitData):  # tampered user id
        verify_init_data(good.replace("1001", "1002"), TOKEN, 3600)
    with pytest.raises(InvalidInitData):
        verify_init_data(make_init_data(auth_date=int(time.time()) - 7200), TOKEN, 3600)
    for junk in ("", "hash=abc", "not a query string", "user=1&auth_date=1"):
        with pytest.raises(InvalidInitData):
            verify_init_data(junk, TOKEN, 3600)


# ---------------------------------------------------------------------- API

@pytest.fixture
def make_client(tmp_path):
    def make(**overrides):
        prompts_dir = tmp_path / "prompts"
        prompts_dir.mkdir(exist_ok=True)
        (prompts_dir / "test.jsonl").write_text(
            "\n".join(json.dumps(p, ensure_ascii=False) for p in PROMPTS), encoding="utf-8"
        )
        opts = dict(data_dir=tmp_path / "var", prompts_dir=prompts_dir, uploads_per_hour=0,
                    votes_per_hour=0, tg_bot_token=TOKEN, tg_webhook_secret=SECRET,
                    id_hash_key=ID_KEY,
                    tg_bot_username="@hammseda_bot", public_url="https://hammseda.ir")
        opts.update(overrides)
        return TestClient(create_app(Settings(**opts)))
    return make


@pytest.fixture
def client(make_client):
    with make_client() as c:
        yield c


def tg_headers(user_id=1001, **kw):
    return {"X-Telegram-Init-Data": make_init_data(user_id, **kw)}


def tg_submit(client, user_id=1001, **overrides):
    cfg = client.get("/api/config").json()
    data = {"prompt_id": "test-001", "display_name": "سارا", "credit_opt_in": "true",
            "consent": "true", "consent_version": cfg["consent_version"], "duration_ms": "4200"}
    data.update(overrides)
    return client.post("/api/recordings", data=data, headers=tg_headers(user_id),
                       files={"audio": ("rec.ogg", b"OggS" + b"\0" * 4096, "audio/ogg")})


def test_config_exposes_bot_username(client):
    assert client.get("/api/config").json()["tg_bot_username"] == "hammseda_bot"


def test_telegram_upload_stores_only_the_hashed_id(client, tmp_path):
    r = tg_submit(client)
    assert r.status_code == 201, r.text
    db = sqlite3.connect(tmp_path / "var" / "hamseda.sqlite3")
    row = db.execute("SELECT client_id, source, display_name FROM recordings").fetchone()
    assert row == (tg_client_id(1001, ID_KEY), "telegram", "سارا")
    cols = {r[1] for r in db.execute("PRAGMA table_info(recordings)")}
    assert not cols & {"email", "tg_user_id"}
    assert client.get("/api/stats").json()["contributors"] == 1


def test_email_is_ignored_and_not_stored(client, tmp_path):
    # Older cached frontends may still send the field.
    assert tg_submit(client, email="Sara@Example.com").status_code == 201
    assert b"Sara@Example.com".lower() not in db_bytes(tmp_path / "var").lower()


def test_bot_token_requires_id_hash_key(make_client):
    for key in ("", "too-short"):
        with pytest.raises(RuntimeError, match="HAMSEDA_ID_HASH_KEY"):
            make_client(id_hash_key=key)


def test_telegram_identity_overrides_client_id(client):
    # A body client_id can't make a Telegram user pass as someone else.
    assert tg_submit(client, client_id="someone-elses-browser").status_code == 201
    rec_id = client.get("/api/validate/next", params={"client_id": "voter-browser-1"}).json()["id"]
    # the author (same Telegram account) can't see or vote on it
    assert client.get("/api/validate/next", headers=tg_headers(1001)).status_code == 404
    r = client.post(f"/api/recordings/{rec_id}/votes", json={"is_valid": True}, headers=tg_headers(1001))
    assert r.status_code == 403
    # other Telegram users can, once each
    clip = client.get("/api/validate/next", headers=tg_headers(2002)).json()
    assert clip["id"] == rec_id
    r = client.post(f"/api/recordings/{rec_id}/votes", json={"is_valid": True}, headers=tg_headers(2002))
    assert r.json()["status"] == "pending"
    r = client.post(f"/api/recordings/{rec_id}/votes",
                    json={"client_id": "fresh-browser-id", "is_valid": True}, headers=tg_headers(2002))
    assert r.status_code == 409
    r = client.post(f"/api/recordings/{rec_id}/votes", json={"is_valid": True}, headers=tg_headers(3003))
    assert r.json()["status"] == "approved"


def test_browsers_cannot_use_telegram_ids(client):
    assert tg_submit(client).status_code == 201
    for cid in ("tg-1001", tg_client_id(1001, ID_KEY)):
        r = client.get("/api/validate/next", params={"client_id": cid})
        assert r.status_code == 400
        r = client.post("/api/recordings/x/votes", json={"client_id": cid, "is_valid": True})
        assert r.status_code == 400


def test_bad_or_expired_init_data(client):
    assert client.get("/api/validate/next",
                      headers={"X-Telegram-Init-Data": make_init_data(token="1:other")}).status_code == 401
    old = int(time.time()) - 3 * 86400
    assert client.get("/api/validate/next", headers=tg_headers(auth_date=old)).status_code == 401


def test_web_upload_needs_no_email(client):
    cfg = client.get("/api/config").json()
    r = client.post("/api/recordings",
                    data={"prompt_id": "test-001", "consent": "true", "client_id": "author-browser-1",
                          "consent_version": cfg["consent_version"], "duration_ms": "3000"},
                    files={"audio": ("rec.webm", FAKE_WEBM, "audio/webm")})
    assert r.status_code == 201


def test_telegram_disabled_without_token(make_client):
    with make_client(tg_bot_token="") as c:
        assert c.get("/api/config").json()["tg_bot_username"] == ""
        assert c.get("/api/validate/next", headers=tg_headers()).status_code == 503
        assert c.post("/tg/webhook", json={}).status_code == 404


# ------------------------------------------------------------------ webhook

def start_update(chat_type="private"):
    return {"update_id": 1, "message": {"message_id": 5, "text": "/start",
                                        "chat": {"id": 1001, "type": chat_type}}}


def test_webhook_checks_secret(client):
    assert client.post("/tg/webhook", json=start_update()).status_code == 403
    r = client.post("/tg/webhook", json=start_update(),
                    headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
    assert r.status_code == 403


def test_webhook_start_replies_with_mini_app_buttons(client):
    h = {"X-Telegram-Bot-Api-Secret-Token": SECRET}
    body = client.post("/tg/webhook", json=start_update(), headers=h).json()
    assert body["method"] == "sendMessage" and body["chat_id"] == 1001
    urls = [b[0]["web_app"]["url"] for b in body["reply_markup"]["inline_keyboard"]]
    assert urls == ["https://hammseda.ir/", "https://hammseda.ir/validate"]
    # groups and non-text updates are ignored
    assert client.post("/tg/webhook", json=start_update("group"), headers=h).json() == {}
    assert client.post("/tg/webhook", json={"update_id": 2}, headers=h).json() == {}


# ---------------------------------------------------------------- migration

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


def db_bytes(directory):
    """Everything SQLite left on disk: the database plus its WAL, if any."""
    return b"".join(p.read_bytes() for p in sorted(directory.glob("*.sqlite3*")))


def make_old_db(path, script, version):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(script)
    db.execute(f"PRAGMA user_version = {version}")
    db.commit()
    db.close()


def check_migrated(path):
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    cols = {r[1] for r in db.execute("PRAGMA table_info(recordings)")}
    assert not cols & {"email", "tg_user_id"}
    indexes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_recordings_status", "idx_recordings_prompt"} <= indexes
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    return db


def test_migrates_v0_database(tmp_path):
    path = tmp_path / "old.sqlite3"
    make_old_db(path, V0_TABLES + """
        INSERT INTO recordings VALUES ('r1', 'p1', 'متن', 'a/r1.webm', 'audio/webm', 2000, 3000,
            'someone@example.com', 'Sara', 1, 'v1', 'CC-BY-4.0', 'browser-123', 'pending', 1, 0, 'now');
        INSERT INTO votes VALUES ('r1', 'voter-1', 1, 'now');
    """, version=0)
    assert b"someone@example.com" in db_bytes(tmp_path)

    init_db(path)  # no Telegram rows, so no key is needed
    init_db(path)  # idempotent

    db = check_migrated(path)
    assert db.execute(
        "SELECT id, display_name, client_id, source, up_votes FROM recordings"
    ).fetchall() == [("r1", "Sara", "browser-123", "web", 1)]
    assert db.execute("SELECT * FROM votes").fetchall() == [("r1", "voter-1", 1, "now")]
    assert b"someone@example.com" not in db_bytes(tmp_path)


def test_migrates_v1_database(tmp_path):
    path = tmp_path / "old.sqlite3"
    rec = "'p1', 'متن', 'a/x.webm', 'audio/webm', 2000, 3000"
    tail = "1, 'v1', 'CC-BY-4.0'"
    make_old_db(path, V1_TABLES + f"""
        INSERT INTO recordings VALUES ('r1', {rec}, 'someone@example.com', 'Sara', {tail},
            'browser-123', 'pending', 1, 1, 'now', 'web', NULL);
        INSERT INTO recordings VALUES ('r2', {rec}, NULL, 'Ali', {tail},
            'tg-7770001234', 'approved', 2, 0, 'now', 'telegram', 7770001234);
        INSERT INTO recordings VALUES ('r3', {rec}, 'tg@example.com', NULL, {tail},
            'tg-7770001234', 'pending', 0, 0, 'now', 'telegram', 7770001234);
        INSERT INTO votes VALUES ('r1', 'tg-7770001234', 1, 'now');
        INSERT INTO votes VALUES ('r1', 'tg-8880005678', 0, 'now');
        INSERT INTO votes VALUES ('r2', 'browser-123', 1, 'now');
        INSERT INTO votes VALUES ('r2', 'tg-8880005678', 1, 'now');
    """, version=1)

    # Telegram ids can't be hashed without the key: nothing may change.
    with pytest.raises(RuntimeError, match="HAMSEDA_ID_HASH_KEY"):
        init_db(path)
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM recordings WHERE email IS NOT NULL").fetchone()[0] == 2
    db.close()

    init_db(path, ID_KEY)
    init_db(path, ID_KEY)  # idempotent

    sara, ali = "browser-123", tg_client_id(7770001234, ID_KEY)
    other = tg_client_id(8880005678, ID_KEY)
    db = check_migrated(path)
    assert db.execute(
        "SELECT id, display_name, client_id, status, up_votes, source FROM recordings ORDER BY id"
    ).fetchall() == [
        ("r1", "Sara", sara, "pending", 1, "web"),
        ("r2", "Ali", ali, "approved", 2, "telegram"),
        ("r3", None, ali, "pending", 0, "telegram"),
    ]
    assert set(db.execute("SELECT recording_id, client_id, is_valid FROM votes")) == {
        ("r1", ali, 1), ("r1", other, 0), ("r2", sara, 1), ("r2", other, 1),
    }
    leftover = db_bytes(tmp_path)
    for secret in (b"someone@example.com", b"tg@example.com", b"7770001234", b"8880005678"):
        assert secret not in leftover


def test_migrated_telegram_user_keeps_their_identity(make_client, tmp_path):
    # After the migration the same account still can't vote on its own clip.
    (tmp_path / "var").mkdir()
    make_old_db(tmp_path / "var" / "hamseda.sqlite3", V1_TABLES + """
        INSERT INTO recordings VALUES ('r1', 'p1', 'متن', 'a/x.webm', 'audio/webm', 2000, 3000,
            NULL, 'Sara', 1, 'v1', 'CC-BY-4.0', 'tg-1001', 'pending', 0, 0, 'now', 'telegram', 1001);
    """, version=1)
    with make_client() as c:
        assert c.get("/api/validate/next", headers=tg_headers(1001)).status_code == 404
        r = c.post("/api/recordings/r1/votes", json={"is_valid": True}, headers=tg_headers(1001))
        assert r.status_code == 403
        assert c.get("/api/validate/next", headers=tg_headers(2002)).json()["id"] == "r1"
