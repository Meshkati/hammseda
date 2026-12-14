"""Private, independent reading reviews. Public votes and statuses are read-only here."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, SecretStr

from .config import Settings
from .db import now_iso

UI = Path(__file__).with_name("qc_ui")
COOKIE = "hammseda_qc"
SESSION_SECONDS = 12 * 3600
EXAMPLES = 10
Answer = Literal["yes", "no", "unsure"]
STALE = "این مورد دیگر در صف شما نیست. دوباره بارگذاری کنید."


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt),
                         n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    return f"{salt}:{key.hex()}"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Login(BaseModel):
    username: str = Field(max_length=64)
    password: SecretStr


class Vote(BaseModel):
    answer: Answer


def check_write(request: Request) -> None:
    # No cross-origin CORS permissions. A plain cross-site form cannot set this header.
    if request.method == "POST" and request.headers.get("X-QC") != "1":
        raise HTTPException(403)


def require_course(db: sqlite3.Connection) -> None:
    if db.execute("SELECT COUNT(*) FROM qc_examples").fetchone()[0] != EXAMPLES:
        raise HTTPException(503, "ده نمونهٔ آموزشی هنوز آماده نیست. با مسئول داوری تماس بگیر.")


# A live task can become ineligible while the reviewer is listening.
OPEN_TASK = """
    SELECT t.token, t.answer, r.prompt_text, r.audio_key, r.mime_type, r.duration_ms,
           e.position, e.expected, e.reason
    FROM qc_tasks t JOIN recordings r ON r.id=t.recording_id
    LEFT JOIN qc_examples e ON e.recording_id=r.id
    WHERE t.reviewer=? AND t.finished=0
      AND (e.position IS NOT NULL OR (
          r.status IN ('approved','pending') AND NOT EXISTS (
              SELECT 1 FROM qc_examples required
              WHERE NOT EXISTS (
                  SELECT 1 FROM qc_tasks done WHERE done.reviewer=t.reviewer
                    AND done.recording_id=required.recording_id AND done.finished=1
              )
          )
      ))
"""
LIVE = """
    FROM recordings r
    WHERE r.status IN ('approved','pending')
      AND NOT EXISTS (SELECT 1 FROM qc_examples e WHERE e.recording_id=r.id)
"""


def current(db, username, token):
    require_course(db)
    row = db.execute(OPEN_TASK + " AND t.token=?", (username, token)).fetchone()
    if not row:
        raise HTTPException(409, STALE)
    return row


def assign(db, username):
    """Resume the same task across reloads/tabs. Training always precedes live work."""
    require_course(db)
    row = db.execute(OPEN_TASK, (username,)).fetchone()
    if not row:
        # Discard a stale live assignment after a rejection or course replacement.
        db.execute("DELETE FROM qc_tasks WHERE reviewer=? AND finished=0", (username,))
        candidate = db.execute("""
            SELECT e.recording_id FROM qc_examples e
            WHERE NOT EXISTS (SELECT 1 FROM qc_tasks t
                WHERE t.reviewer=? AND t.recording_id=e.recording_id)
            ORDER BY e.position LIMIT 1
        """, (username,)).fetchone()
        if not candidate:
            candidate = db.execute("SELECT r.id " + LIVE + """
                AND NOT EXISTS (SELECT 1 FROM qc_tasks t
                    WHERE t.reviewer=? AND t.recording_id=r.id)
                ORDER BY RANDOM() LIMIT 1
            """, (username,)).fetchone()
        if not candidate:
            return {"phase": "done"}
        db.execute("INSERT INTO qc_tasks(reviewer,recording_id,token) VALUES (?,?,?)",
                   (username, candidate[0], secrets.token_urlsafe(24)))
        row = db.execute(OPEN_TASK, (username,)).fetchone()

    result = {"token": row["token"], "text": row["prompt_text"], "duration_ms": row["duration_ms"]}
    if row["position"]:
        result.update(phase="practice", number=row["position"], total=EXAMPLES)
        if row["answer"]:
            result["feedback"] = {"answer": row["answer"], "expected": row["expected"],
                                  "reason": row["reason"]}
    else:
        total, done = db.execute("""
            SELECT COUNT(*), COUNT((SELECT 1 FROM qc_tasks t
                WHERE t.reviewer=? AND t.recording_id=r.id AND t.finished=1))
        """ + LIVE, (username,)).fetchone()
        result.update(phase="review", number=done + 1, total=total)
    return result


def qc_router(settings: Settings, get_db, limiter) -> APIRouter:
    router = APIRouter(prefix="/qc", include_in_schema=False, dependencies=[Depends(check_write)])

    def identity(request: Request, db=Depends(get_db)):
        key = digest(request.cookies.get(COOKIE, ""))
        row = db.execute("""
            SELECT reviewer FROM qc_sessions s JOIN qc_reviewers u ON u.username=s.reviewer
            WHERE s.digest=? AND s.expires>? AND u.active=1
        """, (key, int(time.time()))).fetchone()
        return row[0] if row else None

    def reviewer(username=Depends(identity)):
        if not username:
            raise HTTPException(401, "دوباره وارد شو.")
        return username

    @router.get("")
    def page(username=Depends(identity)):
        return FileResponse(UI / ("review.html" if username else "login.html"))

    @router.get("/login.js")
    def login_script():
        return FileResponse(UI / "login.js")

    @router.get("/review.js")
    def review_script(username=Depends(reviewer)):
        return FileResponse(UI / "review.js")

    @router.get("/style.css")
    def style():
        return FileResponse(UI / "style.css")

    @router.post("/login")
    def login(body: Login, request: Request, response: Response, db=Depends(get_db)):
        limiter.check("qc-login", request.client.host if request.client else "unknown", 30)
        if len(body.password.get_secret_value()) > 256:
            raise HTTPException(401, "نام کاربری یا رمز درست نیست.")
        stored = db.execute("SELECT password_hash FROM qc_reviewers WHERE username=? AND active=1",
                            (body.username,)).fetchone()
        encoded = stored[0] if stored else "0" * 32 + ":" + "0" * 128
        check = password_hash(body.password.get_secret_value(), encoded.split(":")[0])
        if not hmac.compare_digest(check, encoded):
            raise HTTPException(401, "نام کاربری یا رمز درست نیست.")
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM qc_sessions WHERE expires<=?", (now,))
        # Recheck the credential in case a password reset raced the slow hash.
        inserted = db.execute("""
            INSERT INTO qc_sessions(digest,reviewer,expires)
            SELECT ?,username,? FROM qc_reviewers WHERE username=? AND active=1 AND password_hash=?
        """, (digest(token), now + SESSION_SECONDS, body.username, encoded))
        if not inserted.rowcount:
            raise HTTPException(401)
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path="/qc", httponly=True,
                            secure=settings.public_url.startswith("https://"), samesite="strict")
        return {"ok": True}

    @router.post("/logout")
    def logout(request: Request, response: Response, db=Depends(get_db)):
        db.execute("DELETE FROM qc_sessions WHERE digest=?", (digest(request.cookies.get(COOKIE, "")),))
        response.delete_cookie(COOKIE, path="/qc")
        return {"ok": True}

    @router.post("/next")
    def next_task(username=Depends(reviewer), db=Depends(get_db)):
        with db:
            db.execute("BEGIN IMMEDIATE")
            return assign(db, username)

    @router.get("/{token}/audio")
    def audio(token: str, username=Depends(reviewer), db=Depends(get_db)):
        row = current(db, username, token)
        path = settings.audio_dir / row["audio_key"]
        if not path.is_file():
            raise HTTPException(404, "فایل صدا موجود نیست.")
        return FileResponse(path, media_type=row["mime_type"])

    @router.post("/{token}/answer")
    def answer(token: str, body: Vote, username=Depends(reviewer), db=Depends(get_db)):
        with db:
            db.execute("BEGIN IMMEDIATE")
            task = current(db, username, token)
            if task["answer"]:
                raise HTTPException(409, STALE)
            db.execute("UPDATE qc_tasks SET answer=?, answered_at=?, finished=? WHERE token=?",
                       (body.answer, now_iso(), task["position"] is None, token))
            return assign(db, username)

    @router.post("/{token}/continue")
    def acknowledge(token: str, username=Depends(reviewer), db=Depends(get_db)):
        with db:
            db.execute("BEGIN IMMEDIATE")
            task = current(db, username, token)
            if not task["position"] or not task["answer"]:
                raise HTTPException(409, STALE)
            db.execute("UPDATE qc_tasks SET finished=1 WHERE token=?", (token,))
            return assign(db, username)

    @router.post("/{token}/undo")
    def undo(token: str, username=Depends(reviewer), db=Depends(get_db)):
        # Only the latest live answer can be undone. Never rewind a revealed example.
        with db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("""
                SELECT t.token FROM qc_tasks t JOIN recordings r ON t.recording_id=r.id
                WHERE t.reviewer=? AND t.finished=1 AND r.status IN ('pending','approved')
                  AND NOT EXISTS (SELECT 1 FROM qc_examples e WHERE e.recording_id=t.recording_id)
                ORDER BY t.rowid DESC LIMIT 1
            """, (username,)).fetchone()
            if db.execute("SELECT 1 FROM qc_tasks WHERE reviewer=? AND finished=0 AND answer IS NOT NULL",
                          (username,)).fetchone():
                raise HTTPException(409, STALE)
            if not latest or latest[0] != token:
                raise HTTPException(409, STALE)
            db.execute("DELETE FROM qc_tasks WHERE reviewer=? AND finished=0 AND answer IS NULL",
                       (username,))
            db.execute("""
                UPDATE qc_tasks SET token=?, answer=NULL, answered_at=NULL, finished=0 WHERE token=?
            """, (secrets.token_urlsafe(24), token))
            return assign(db, username)

    return router
