"""Load the prompt texts from data/prompts/*.jsonl into the database.

The JSONL files are the source of truth. On every startup they are upserted;
prompts that disappeared from the files are deactivated (never deleted, since
recordings reference them). Full validation lives in scripts/check_prompts.py.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from .db import now_iso

log = logging.getLogger("hamseda.prompts")

KINDS = {"sentence", "paragraph", "long"}
REGISTERS = {"formal", "colloquial"}
WORDS_PER_SECOND = 2.0  # keep in sync with scripts/check_prompts.py


def estimate_seconds(text: str) -> int:
    return max(1, round(len(text.split()) / WORDS_PER_SECOND))


def load_prompt_files(prompts_dir: Path) -> list[dict]:
    items: list[dict] = []
    for path in sorted(prompts_dir.glob("*.jsonl")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                log.warning("skipping invalid JSON at %s:%d", path.name, lineno)
                continue
            ok = (
                isinstance(item.get("id"), str)
                and isinstance(item.get("text"), str)
                and item["text"].strip()
                and item.get("kind") in KINDS
                and item.get("register") in REGISTERS
            )
            if not ok:
                log.warning("skipping malformed prompt at %s:%d", path.name, lineno)
                continue
            item.setdefault("domain", path.stem)
            for key in ("source", "source_url"):  # optional credit, not read aloud
                value = item.get(key)
                item[key] = value.strip() if isinstance(value, str) and value.strip() else None
            if item["source_url"] and not item["source_url"].startswith("https://"):
                item["source_url"] = None
            item["text"] = item["text"].strip()
            items.append(item)
    return items


def sync_prompts(conn: sqlite3.Connection, items: list[dict]) -> int:
    ts = now_iso()
    conn.execute("BEGIN")
    try:
        conn.execute("UPDATE prompts SET active = 0")
        for it in items:
            conn.execute(
                """
                INSERT INTO prompts (id, domain, kind, register, text, word_count,
                                     est_seconds, active, updated_at, source, source_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    domain = excluded.domain, kind = excluded.kind,
                    register = excluded.register, text = excluded.text,
                    word_count = excluded.word_count, est_seconds = excluded.est_seconds,
                    active = 1, updated_at = excluded.updated_at,
                    source = excluded.source, source_url = excluded.source_url
                """,
                (
                    it["id"], it["domain"], it["kind"], it["register"], it["text"],
                    len(it["text"].split()), estimate_seconds(it["text"]), ts,
                    it.get("source"), it.get("source_url"),
                ),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return len(items)
