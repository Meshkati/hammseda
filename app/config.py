"""Runtime settings, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(f"HAMSEDA_{name}", default)


@dataclass(frozen=True)
class Settings:
    # Where the SQLite database and the audio files live. Mount this as a volume.
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(ROOT / "var"))))
    # Where the prompt JSONL files are read from at startup.
    prompts_dir: Path = field(
        default_factory=lambda: Path(_env("PROMPTS_DIR", str(ROOT / "data" / "prompts")))
    )
    web_dir: Path = ROOT / "web"

    max_upload_mb: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "20")))
    min_duration_s: float = field(default_factory=lambda: float(_env("MIN_DURATION_S", "1")))
    max_duration_s: int = field(default_factory=lambda: int(_env("MAX_DURATION_S", "420")))
    # A clip is approved/rejected once one side has this many votes and leads.
    votes_to_decide: int = field(default_factory=lambda: int(_env("VOTES_TO_DECIDE", "2")))

    # Simple per-IP rate limits (requests per hour). 0 disables.
    uploads_per_hour: int = field(default_factory=lambda: int(_env("UPLOADS_PER_HOUR", "60")))
    votes_per_hour: int = field(default_factory=lambda: int(_env("VOTES_PER_HOUR", "600")))

    # What contributors agree to. Changing the license or the consent wording
    # must bump CONSENT_VERSION; every recording stores the version it was given.
    dataset_license: str = field(default_factory=lambda: _env("DATASET_LICENSE", "CC-BY-4.0"))
    dataset_license_url: str = field(
        default_factory=lambda: _env(
            "DATASET_LICENSE_URL", "https://creativecommons.org/licenses/by/4.0/deed.fa"
        )
    )
    consent_version: str = field(default_factory=lambda: _env("CONSENT_VERSION", "2026-11-v1"))
    hf_dataset: str = field(
        default_factory=lambda: _env("HF_DATASET", "hammseda/persian-english-codeswitch-speech")
    )
    repo_url: str = field(
        default_factory=lambda: _env("REPO_URL", "https://github.com/Meshkati/hammseda")
    )

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hamseda.sqlite3"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"
