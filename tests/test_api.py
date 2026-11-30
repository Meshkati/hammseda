import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent
FAKE_WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 4096

PROMPTS = [
    {"id": "test-001", "domain": "test", "kind": "sentence", "register": "colloquial",
     "text": "باید این PR رو قبل از deploy کردن review کنیم."},
    {"id": "test-002", "domain": "test", "kind": "paragraph", "register": "formal",
     "text": "سرویس جدید روی Kubernetes اجرا می‌شود.",
     "source": "یک کتاب، فصل ۱", "source_url": "https://example.com/ch01.html"},
]


@pytest.fixture
def client(tmp_path):
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "test.jsonl").write_text(
        "\n".join(json.dumps(p, ensure_ascii=False) for p in PROMPTS), encoding="utf-8"
    )
    settings = Settings(data_dir=tmp_path / "var", prompts_dir=prompts_dir,
                        uploads_per_hour=0, votes_per_hour=0)
    with TestClient(create_app(settings)) as c:
        yield c


def submit(client, client_id="author-browser-1", **overrides):
    cfg = client.get("/api/config").json()
    data = {
        "prompt_id": "test-001",
        "email": "Someone@Example.com",
        "display_name": "  Sara  ",
        "credit_opt_in": "true",
        "consent": "true",
        "consent_version": cfg["consent_version"],
        "client_id": client_id,
        "duration_ms": "4200",
    }
    data.update(overrides)
    return client.post(
        "/api/recordings", data=data,
        files={"audio": ("rec.webm", FAKE_WEBM, "audio/webm;codecs=opus")},
    )


def test_pages_served(client):
    for path in ("/", "/validate", "/about", "/static/css/style.css"):
        assert client.get(path).status_code == 200, path


def test_next_prompt_filters_and_excludes(client):
    p = client.get("/api/prompts/next", params={"kind": "sentence"}).json()
    assert p["id"] == "test-001" and p["est_seconds"] >= 1
    p = client.get("/api/prompts/next", params={"exclude": "test-001"}).json()
    assert p["id"] == "test-002"
    # only one sentence exists: excluding it falls back to a repeat
    p = client.get("/api/prompts/next", params={"kind": "sentence", "exclude": "test-001"}).json()
    assert p["id"] == "test-001"


def test_prompt_source_is_optional_credit(client):
    p = client.get("/api/prompts/next", params={"kind": "sentence"}).json()
    assert p["source"] is None and p["source_url"] is None
    p = client.get("/api/prompts/next", params={"kind": "paragraph"}).json()
    assert p["source"] == "یک کتاب، فصل ۱"
    assert p["source_url"] == "https://example.com/ch01.html"
    # the credit never leaks into the transcript that is stored with a recording
    assert submit(client, prompt_id="test-002").status_code == 201
    clip = client.get("/api/validate/next", params={"client_id": "another-browser-1"}).json()
    assert clip["text"] == "سرویس جدید روی Kubernetes اجرا می‌شود."


def test_upload_requires_consent_and_valid_email(client):
    assert submit(client, consent="false").status_code == 400
    assert submit(client, email="not-an-email").status_code == 400
    assert submit(client, credit_opt_in="true", display_name="").status_code == 400
    assert submit(client, consent_version="old").status_code == 409
    assert submit(client, duration_ms="999999").status_code == 400


def test_upload_rejects_non_audio(client):
    cfg = client.get("/api/config").json()
    r = client.post(
        "/api/recordings",
        data={"prompt_id": "test-001", "email": "a@b.co", "consent": "true",
              "consent_version": cfg["consent_version"], "client_id": "author-browser-1",
              "duration_ms": "3000"},
        files={"audio": ("x.webm", b"not really audio" * 200, "audio/webm")},
    )
    assert r.status_code == 400


def test_validation_flow(client):
    r = submit(client)
    assert r.status_code == 201, r.text
    rec_id = r.json()["id"]

    # the author can't see or vote on their own clip
    assert client.get("/api/validate/next", params={"client_id": "author-browser-1"}).status_code == 404
    assert client.post(f"/api/recordings/{rec_id}/votes",
                       json={"client_id": "author-browser-1", "is_valid": True}).status_code == 403

    clip = client.get("/api/validate/next", params={"client_id": "voter-browser-1"}).json()
    assert clip["id"] == rec_id
    assert clip["text"] == PROMPTS[0]["text"]
    assert "email" not in json.dumps(clip)
    audio = client.get(clip["audio_url"])
    assert audio.status_code == 200 and audio.content == FAKE_WEBM

    r = client.post(f"/api/recordings/{rec_id}/votes", json={"client_id": "voter-browser-1", "is_valid": True})
    assert r.json()["status"] == "pending"
    assert client.post(f"/api/recordings/{rec_id}/votes",
                       json={"client_id": "voter-browser-1", "is_valid": True}).status_code == 409
    r = client.post(f"/api/recordings/{rec_id}/votes", json={"client_id": "voter-browser-2", "is_valid": True})
    assert r.json()["status"] == "approved"

    stats = client.get("/api/stats").json()
    assert stats["clips"] == 1 and stats["approved_clips"] == 1 and stats["contributors"] == 1


def test_rejected_clip_is_hidden(client):
    rec_id = submit(client).json()["id"]
    for voter in ("voter-browser-1", "voter-browser-2"):
        client.post(f"/api/recordings/{rec_id}/votes", json={"client_id": voter, "is_valid": False})
    assert client.get(f"/api/recordings/{rec_id}/audio").status_code == 404
    assert client.get("/api/stats").json()["clips"] == 0


def test_prompt_files_pass_checker():
    """The real prompt files in data/prompts must satisfy the text guidelines."""
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_prompts.py")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:]
