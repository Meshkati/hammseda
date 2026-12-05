"""Test data and small helpers shared by the test modules."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlencode

FAKE_WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 4096
FAKE_OGG = b"OggS" + b"\x00" * 4096
WEBM_AUDIO = ("rec.webm", FAKE_WEBM, "audio/webm;codecs=opus")
OGG_AUDIO = ("rec.ogg", FAKE_OGG, "audio/ogg")

# Two tech prompts (domain "test") and one general prompt (domain "office").
PROMPTS = [
    {"id": "test-001", "domain": "test", "kind": "sentence", "register": "colloquial",
     "text": "باید این PR رو قبل از deploy کردن review کنیم."},
    {"id": "test-002", "domain": "test", "kind": "paragraph", "register": "formal",
     "text": "سرویس جدید روی Kubernetes اجرا می‌شود."},
    {"id": "office-001", "domain": "office", "kind": "sentence", "register": "colloquial",
     "text": "این فایل رو برام share کن."},
]

BOT_TOKEN = "123456:TEST-not-a-real-token"
WEBHOOK_SECRET = "webhook-secret-for-tests"
ID_KEY = "id-hash-key-for-tests"
TELEGRAM_SETTINGS = {
    "tg_bot_token": BOT_TOKEN,
    "tg_webhook_secret": WEBHOOK_SECRET,
    "id_hash_key": ID_KEY,
    "tg_bot_username": "@hammseda_bot",
    "tg_init_data_max_age_s": 86400,
    "public_url": "https://hammseda.ir",
}


def write_prompts(directory: Path) -> Path:
    directory.mkdir(exist_ok=True)
    (directory / "test.jsonl").write_text(
        "\n".join(json.dumps(p, ensure_ascii=False) for p in PROMPTS), encoding="utf-8"
    )
    return directory


def make_init_data(
    user_id: int = 1001,
    *,
    token: str = BOT_TOKEN,
    auth_date: int | None = None,
    signature: str | None = None,
    sign_signature: bool = True,
) -> str:
    """Telegram Mini App initData for `user_id`, signed the way Telegram signs it."""
    fields = {
        "query_id": "AAH-test",
        "user": json.dumps({"id": user_id, "first_name": "سارا", "last_name": "Rahimi",
                            "username": "sara"}, ensure_ascii=False, separators=(",", ":")),
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
    }
    if signature is not None:
        fields["signature"] = signature
    signed = {k: v for k, v in fields.items() if sign_signature or k != "signature"}
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(signed.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def telegram_headers(user_id: int = 1001, **init_data_options) -> dict:
    return {"X-Telegram-Init-Data": make_init_data(user_id, **init_data_options)}


def upload(client, *, headers: dict | None = None, audio=WEBM_AUDIO, **form):
    """POST a recording with a valid form; keyword arguments override form fields."""
    fields = {
        "prompt_id": "test-001",
        "consent": "true",
        "consent_version": client.get("/api/config").json()["consent_version"],
        "client_id": "author-browser-1",
        "duration_ms": "4200",
    }
    fields.update(form)
    return client.post("/api/recordings", data=fields, headers=headers or {},
                       files={"audio": audio})


def record_clip(client, **upload_options) -> str:
    """Upload a recording that must be accepted, and return its id."""
    response = upload(client, **upload_options)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def next_clip(client, voter: str | None = None, headers: dict | None = None):
    params = {"client_id": voter} if voter else {}
    return client.get("/api/validate/next", params=params, headers=headers or {})


def vote(client, rec_id: str, voter: str | None = None, *, is_valid: bool = True,
         headers: dict | None = None):
    body = {"is_valid": is_valid}
    if voter:
        body["client_id"] = voter
    return client.post(f"/api/recordings/{rec_id}/votes", json=body, headers=headers or {})


def db_bytes(directory: Path) -> bytes:
    """Everything SQLite left on disk: the database plus its WAL, if any."""
    return b"".join(p.read_bytes() for p in sorted(directory.glob("*.sqlite3*")))


def stored(data_dir: Path, sql: str) -> list[tuple]:
    """Rows from the app's database, for what the API itself doesn't show."""
    db = sqlite3.connect(data_dir / "hamseda.sqlite3")
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()
