"""Runtime settings, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(f"HAMSEDA_{name}", default)


def parse_goal_hours(value: str) -> tuple[float, ...]:
    """ "1,5,15,30" -> (1.0, 5.0, 15.0, 30.0): positive numbers, smallest first."""
    hours = sorted({float(part) for part in value.split(",") if part.strip()})
    if any(h <= 0 for h in hours):
        raise ValueError("HAMSEDA_GOAL_HOURS must be positive numbers, e.g. 1,5,15,30")
    return tuple(hours)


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
    # Uploads are refused (507) once the data disk has less free space than this,
    # so a flood of uploads can't fill the disk and take the database down with it.
    min_free_disk_mb: int = field(default_factory=lambda: int(_env("MIN_FREE_DISK_MB", "1024")))
    min_duration_s: float = field(default_factory=lambda: float(_env("MIN_DURATION_S", "1")))
    max_duration_s: int = field(default_factory=lambda: int(_env("MAX_DURATION_S", "420")))
    # A clip is approved/rejected once one side has this many votes and leads.
    votes_to_decide: int = field(default_factory=lambda: int(_env("VOTES_TO_DECIDE", "2")))

    # Goals shown on the site, in hours of approved audio. The site shows the
    # first one not reached yet; empty hides the goal.
    goal_hours: tuple[float, ...] = field(
        default_factory=lambda: parse_goal_hours(_env("GOAL_HOURS", "1,5,15,30"))
    )

    # Rate limits (requests per hour). 0 disables.
    # Uploads are counted per contributor (browser id or Telegram account), so
    # colleagues behind one office address don't use up each other's share.
    uploads_per_hour: int = field(default_factory=lambda: int(_env("UPLOADS_PER_HOUR", "120")))
    # Browser ids are free to make up, so one address is also capped as a whole.
    # Keep it several times the per-contributor limit: offices and mobile
    # carriers put many people behind one address.
    uploads_per_ip_per_hour: int = field(
        default_factory=lambda: int(_env("UPLOADS_PER_IP_PER_HOUR", "600"))
    )
    # Votes are counted per address.
    votes_per_hour: int = field(default_factory=lambda: int(_env("VOTES_PER_HOUR", "600")))

    # What contributors agree to. Changing the license or the consent wording
    # must bump CONSENT_VERSION; every recording stores the version it was given.
    dataset_license: str = field(default_factory=lambda: _env("DATASET_LICENSE", "CC-BY-4.0"))
    dataset_license_url: str = field(
        default_factory=lambda: _env(
            "DATASET_LICENSE_URL", "https://creativecommons.org/licenses/by/4.0/deed.fa"
        )
    )
    consent_version: str = field(default_factory=lambda: _env("CONSENT_VERSION", "2026-12-v1"))
    hf_dataset: str = field(
        default_factory=lambda: _env("HF_DATASET", "hammseda/persian-english-codeswitch-speech")
    )
    repo_url: str = field(
        default_factory=lambda: _env("REPO_URL", "https://github.com/Meshkati/hammseda")
    )

    # Telegram Mini App. Leave the token empty to turn Telegram support off.
    # The token verifies the initData the Mini App sends with every API call.
    tg_bot_token: str = field(default_factory=lambda: _env("TG_BOT_TOKEN", ""))
    # Without @, e.g. "hammseda_bot". Only used for links on the site.
    tg_bot_username: str = field(default_factory=lambda: _env("TG_BOT_USERNAME", ""))
    # Random string; Telegram sends it back on every webhook call.
    tg_webhook_secret: str = field(default_factory=lambda: _env("TG_WEBHOOK_SECRET", ""))
    # Random string, required with the bot token. Telegram user ids are stored
    # only as an HMAC with this key. Keep it out of the data dir and backups,
    # and never change it: contributors would turn into new, unknown people.
    id_hash_key: str = field(default_factory=lambda: _env("ID_HASH_KEY", ""))
    # How long a Mini App session (initData) stays valid.
    tg_init_data_max_age_s: int = field(
        default_factory=lambda: int(_env("TG_INIT_DATA_MAX_AGE_S", "86400"))
    )
    # The site's public address: opened by the bot's Mini App buttons and put in
    # the pages' link-preview tags (og:url, og:image), which must be absolute.
    public_url: str = field(default_factory=lambda: _env("PUBLIC_URL", "https://hammseda.ir"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hamseda.sqlite3"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"
