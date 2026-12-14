"""Manual QC administration. Run inside the app container after startup."""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .config import Settings
from .db import connect
from .qc import EXAMPLES, UI, Answer, password_hash


class Example(BaseModel):
    id: str
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    answer: Answer
    reason: str = Field(default="", max_length=300)


def account(db, command: str, username: str, password: str = "") -> None:
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", username):
        raise ValueError("Use letters, digits, _, . or - for usernames")
    if command != "disable" and not 12 <= len(password) <= 256:
        raise ValueError("Use a password of 12–256 characters")
    encoded = password_hash(password) if command != "disable" else None
    with db:
        db.execute("BEGIN IMMEDIATE")
        if command == "add":
            db.execute("INSERT INTO qc_reviewers(username,password_hash) VALUES (?,?)",
                       (username, encoded))
            return
        if command == "passwd":
            result = db.execute("UPDATE qc_reviewers SET active=1,password_hash=? WHERE username=?",
                                (encoded, username))
        elif command == "disable":
            result = db.execute("UPDATE qc_reviewers SET active=0 WHERE username=?", (username,))
        else:
            raise ValueError("Unknown command")
        if not result.rowcount:
            raise ValueError("Unknown username")
        db.execute("DELETE FROM qc_sessions WHERE reviewer=?", (username,))


def prepare_course(db, audio_dir, ids):
    """Build a private, offline form. Never route the form or its audio through /static."""
    if len(ids) != EXAMPLES or len(set(ids)) != EXAMPLES:
        raise ValueError("Expected ten different recordings")
    clips = []
    for rec_id in ids:
        row = db.execute("SELECT prompt_text,audio_key,mime_type FROM recordings WHERE id=?",
                         (rec_id,)).fetchone()
        if not row:
            raise ValueError(f"Recording not found: {rec_id}")
        audio = (audio_dir / row["audio_key"]).read_bytes()
        clips.append({"id": rec_id, "text": row["prompt_text"],
                      "sha256": hashlib.sha256(audio).hexdigest(),
                      "audio": f"data:{row['mime_type']};base64,{base64.b64encode(audio).decode()}"})
    data = json.dumps(clips, ensure_ascii=False).replace("<", r"\u003c")
    return (UI / "author.html").read_text(encoding="utf-8").replace("__CLIPS__", data)


def import_course(db, audio_dir, raw):
    items = TypeAdapter(list[Example]).validate_json(raw)
    if len(items) != EXAMPLES or len({item.id for item in items}) != EXAMPLES:
        raise ValueError("Expected ten different examples")
    for item in items:
        row = db.execute("SELECT audio_key FROM recordings WHERE id=?", (item.id,)).fetchone()
        if not row:
            raise ValueError(f"Recording not found: {item.id}")
        with (audio_dir / row["audio_key"]).open("rb") as audio:
            if hashlib.file_digest(audio, "sha256").hexdigest() != item.sha256:
                raise ValueError(f"Audio changed: {item.id}")
    with db:
        db.execute("BEGIN IMMEDIATE")
        for i, item in enumerate(items, 1):
            old = db.execute("SELECT recording_id FROM qc_examples WHERE position=?", (i,)).fetchone()
            if old and old[0] != item.id:
                raise ValueError(f"Example {i} is already assigned to another recording")
            if not old and db.execute("SELECT 1 FROM qc_tasks WHERE recording_id=?", (item.id,)).fetchone():
                raise ValueError("Cannot use a live task as a training example")
            db.execute("""
                INSERT INTO qc_examples(position,recording_id,expected,reason) VALUES (?,?,?,?)
                ON CONFLICT(position) DO UPDATE SET expected=excluded.expected,reason=excluded.reason
            """, (i, item.id, item.answer, item.reason.strip()))


def export_reviews(db):
    # One row per non-rejected clip, including those not yet assigned.
    rows = db.execute("""
        SELECT r.id,
            COUNT(CASE WHEN t.answer='yes' THEN 1 END) AS yes,
            COUNT(CASE WHEN t.answer='no' THEN 1 END) AS no,
            COUNT(CASE WHEN t.answer='unsure' THEN 1 END) AS unsure
        FROM recordings r LEFT JOIN qc_tasks t ON t.recording_id=r.id
        WHERE r.status IN ('approved','pending')
          AND NOT EXISTS (SELECT 1 FROM qc_examples WHERE recording_id=r.id)
        GROUP BY r.id ORDER BY r.id
    """)
    for row in rows:
        yes, no = row["yes"], row["no"]
        if yes and no:
            status = "disagreement"
        elif yes >= 2 or no >= 2:
            status = "yes" if yes else "no"
        else:
            status = "needs_reviewer" if row["unsure"] else "pending"
        yield {**row, "reading_correct": status}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("add", "passwd", "disable"):
        commands.add_parser(command).add_argument("username")
    commands.add_parser("prepare", help="Read ten IDs from stdin and write private HTML to stdout")
    commands.add_parser("import-training", help="Read ten labeled examples from stdin")
    commands.add_parser("export", help="Write reading decisions to stdout as JSONL")
    args = parser.parse_args()
    settings = Settings()
    try:
        with closing(connect(settings.db_path)) as db:
            if args.command == "prepare":
                if sys.stdout.isatty():
                    parser.error("Redirect private HTML to a file outside web/")
                print(prepare_course(db, settings.audio_dir, sys.stdin.read().split()))
            elif args.command == "import-training":
                import_course(db, settings.audio_dir, sys.stdin.read())
            elif args.command == "export":
                for row in export_reviews(db):
                    print(json.dumps(row))
            else:
                password = ""
                if args.command != "disable":
                    password = getpass.getpass("New password: ")
                    if password != getpass.getpass("Repeat password: "):
                        raise ValueError("Passwords do not match")
                account(db, args.command, args.username, password)
    except ValidationError:
        parser.error("Invalid training JSON. Each item needs id, sha256, answer and optional reason.")
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
