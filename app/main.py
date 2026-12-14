"""Hamseda web app: serves the static frontend and a small JSON API."""
from __future__ import annotations

import hashlib
import logging
import re
import shutil
import sqlite3
import threading
import time
import hmac
import uuid
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from .assets import Assets
from .config import Settings
from .db import connect, init_db, now_iso
from .limits import BodySizeLimit
from .qc import qc_router
from .ref import clean_ref
from .prompts import GENERAL_DOMAINS, load_prompt_files, sync_prompts
from .telegram import (
    CLIENT_ID_PREFIX, INIT_DATA_HEADER, WEBHOOK_SECRET_HEADER, InvalidInitData, TelegramUser,
    tg_client_id, verify_init_data, webhook_reply,
)

log = logging.getLogger("hamseda")

CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MAX_NAME_LEN = 80
MIN_ID_HASH_KEY_LEN = 16

# base MIME type -> (file extension, magic-bytes check)
AUDIO_TYPES = {
    "audio/webm": ("webm", lambda b: b[:4] == b"\x1a\x45\xdf\xa3"),
    "audio/ogg": ("ogg", lambda b: b[:4] == b"OggS"),
    "audio/mp4": ("m4a", lambda b: b[4:8] == b"ftyp"),
    "audio/x-m4a": ("m4a", lambda b: b[4:8] == b"ftyp"),
    "audio/wav": ("wav", lambda b: b[:4] == b"RIFF"),
    "audio/x-wav": ("wav", lambda b: b[:4] == b"RIFF"),
}
EXT_MIME = {"webm": "audio/webm", "ogg": "audio/ogg", "m4a": "audio/mp4", "wav": "audio/wav"}


class RateLimiter:
    """In-memory sliding-window limiter. Good enough for a single process."""

    MAX_KEYS = 10_000

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, bucket: str, key: str, per_hour: int) -> None:
        if per_hour <= 0:
            return
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > self.MAX_KEYS:  # forget keys idle for an hour
                for k in [k for k, q in self._hits.items() if not q or now - q[-1] > 3600]:
                    del self._hits[k]
            q = self._hits[(bucket, key)]
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= per_hour:
                raise HTTPException(429, "تعداد درخواست‌ها زیاد است؛ کمی بعد دوباره امتحان کنید.")
            q.append(now)


class VoteIn(BaseModel):
    client_id: str | None = None  # not needed inside the Telegram Mini App
    is_valid: bool


@dataclass(frozen=True)
class Identity:
    """Who is calling: a browser (random client_id) or a verified Telegram user."""

    client_id: str
    tg_user: TelegramUser | None = None


def current_goal(goal_hours: tuple[float, ...], approved_ms: int, pending_ms: int) -> dict | None:
    """The first goal not reached yet (the last one once all are reached).

    Goals count all recorded audio that wasn't rejected (approved and still
    waiting for votes), so a recording moves the bar the moment it is sent.
    The approved and pending parts are reported too."""
    if not goal_hours:
        return None
    recorded_minutes = (approved_ms + pending_ms) / 60_000
    number = next(
        (i for i, hours in enumerate(goal_hours, 1) if recorded_minutes < hours * 60),
        len(goal_hours),
    )
    hours = goal_hours[number - 1]
    return {
        "number": number,
        "of": len(goal_hours),
        "hours": int(hours) if hours == int(hours) else hours,
        "reached": recorded_minutes >= hours * 60,
        "recorded_minutes": round(recorded_minutes, 1),
        "approved_minutes": round(approved_ms / 60_000, 1),
        "pending_minutes": round(pending_ms / 60_000, 1),
    }


def disk_free_mb(path) -> float:
    return shutil.disk_usage(path).free / (1024 * 1024)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    if settings.tg_bot_token and len(settings.id_hash_key) < MIN_ID_HASH_KEY_LEN:
        raise RuntimeError(
            "HAMSEDA_ID_HASH_KEY must be set (at least 16 characters, e.g. `openssl rand "
            "-hex 32`) when HAMSEDA_TG_BOT_TOKEN is set: Telegram ids are stored hashed with it."
        )
    limiter = RateLimiter()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.audio_dir.mkdir(parents=True, exist_ok=True)
        init_db(settings.db_path, settings.id_hash_key)
        conn = connect(settings.db_path)
        try:
            n = sync_prompts(conn, load_prompt_files(settings.prompts_dir))
            log.info("loaded %d prompts from %s", n, settings.prompts_dir)
        finally:
            conn.close()
        yield

    app = FastAPI(title="Hamseda", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
    # The audio file plus 1 MB for the other form fields and multipart framing.
    app.add_middleware(BodySizeLimit, max_bytes=(settings.max_upload_mb + 1) * 1024 * 1024)

    def get_db() -> Iterator[sqlite3.Connection]:
        conn = connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def identify(request: Request, client_id: str | None) -> Identity:
        """Telegram Mini App calls carry signed initData; browsers send client_id."""
        init_data = request.headers.get(INIT_DATA_HEADER)
        if init_data:
            if not settings.tg_bot_token:
                raise HTTPException(503, "ورود با تلگرام فعلاً فعال نیست.")
            try:
                user = verify_init_data(
                    init_data, settings.tg_bot_token, settings.tg_init_data_max_age_s
                )
            except InvalidInitData:
                raise HTTPException(
                    401, "اعتبار ورود تلگرام تمام شده است؛ مینی‌اپ را ببندید و دوباره باز کنید."
                )
            return Identity(tg_client_id(user.id, settings.id_hash_key), user)
        if not CLIENT_ID_RE.match(client_id or "") or client_id.startswith(CLIENT_ID_PREFIX):
            raise HTTPException(400, "شناسه‌ی مرورگر نامعتبر است.")
        return Identity(client_id)

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    app.include_router(qc_router(settings, get_db, limiter))

    # ------------------------------------------------------------------ pages
    # Caching, the way front-end builds do it (see app/assets.py):
    # - pages are always revalidated (no-cache + ETag): a deploy shows up on the
    #   next load, and an unchanged page costs only a short 304;
    # - files under /static/ are named by their content (?v=<hash>), so they
    #   are kept for a year and never asked for again until they change;
    # - API answers are never stored.

    assets = Assets(settings.web_dir)
    PAGE_CACHE = "no-cache"
    VERSIONED_CACHE = "public, max-age=31536000, immutable"
    # An address without the current version (an old page still open, or a
    # link-preview crawler): keep it briefly, then ask again.
    UNVERSIONED_CACHE = "public, max-age=300"

    def make_page(filename: str):
        def page(request: Request) -> Response:
            # Link-preview crawlers need absolute addresses (og:image, og:url)
            # and don't run scripts, so the site's address is filled in here.
            html = assets.page(filename).replace("{{public_url}}", settings.public_url.rstrip("/"))
            body = html.encode("utf-8")
            etag = f'"{hashlib.sha256(body).hexdigest()[:16]}"'
            headers = {"ETag": etag, "Cache-Control": PAGE_CACHE}
            if etag in request.headers.get("if-none-match", ""):
                return Response(status_code=304, headers=headers)
            return Response(body, media_type="text/html; charset=utf-8", headers=headers)

        return page

    pages = {"/": "index.html", "/validate": "validate.html", "/about": "about.html"}
    for route, filename in pages.items():
        app.add_api_route(route, make_page(filename), methods=["GET", "HEAD"], include_in_schema=False)

    # HEAD too: link-preview crawlers check the preview image with it.
    @app.api_route("/static/{name:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def static_file(name: str, request: Request, v: str = "") -> Response:
        asset = assets.get(name)
        if asset is None:
            raise HTTPException(404)
        etag = f'"{asset.version}"'
        headers = {
            "ETag": etag,
            "Cache-Control": VERSIONED_CACHE if v == asset.version else UNVERSIONED_CACHE,
        }
        if etag in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers=headers)
        if asset.body is None:
            return FileResponse(asset.path, media_type=asset.media_type, headers=headers)
        media_type = asset.media_type
        if media_type.startswith("text/") or media_type.endswith("javascript"):
            media_type += "; charset=utf-8"
        return Response(asset.body, media_type=media_type, headers=headers)

    @app.middleware("http")
    async def no_store_api(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path == "/qc" or request.url.path.startswith("/qc/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            )
        return response

    # -------------------------------------------------------------------- api

    @app.get("/api/config")
    def get_config() -> dict:
        return {
            "dataset_license": settings.dataset_license,
            "dataset_license_url": settings.dataset_license_url,
            "consent_version": settings.consent_version,
            "hf_dataset": settings.hf_dataset,
            "repo_url": settings.repo_url,
            "max_duration_s": settings.max_duration_s,
            "min_duration_s": settings.min_duration_s,
            "tg_bot_username": settings.tg_bot_username.lstrip("@") if settings.tg_bot_token else "",
        }

    @app.get("/api/stats")
    def get_stats(db: sqlite3.Connection = Depends(get_db)) -> dict:
        row = db.execute(
            """
            SELECT
              COUNT(*)                                                   AS clips,
              COALESCE(SUM(duration_ms), 0)                              AS ms,
              COALESCE(SUM(CASE WHEN status='approved' THEN 1 END), 0)   AS approved,
              COALESCE(SUM(CASE WHEN status='approved' THEN duration_ms END), 0) AS approved_ms,
              COALESCE(SUM(CASE WHEN status='pending' THEN duration_ms END), 0)  AS pending_ms,
              COUNT(DISTINCT client_id)                                  AS contributors
            FROM recordings WHERE status != 'rejected'
            """
        ).fetchone()
        prompts = db.execute("SELECT COUNT(*) FROM prompts WHERE active = 1").fetchone()[0]
        return {
            "clips": row["clips"],
            "hours": round(row["ms"] / 3_600_000, 2),
            "approved_clips": row["approved"],
            "approved_hours": round(row["approved_ms"] / 3_600_000, 2),
            "contributors": row["contributors"],
            "prompts": prompts,
            "goal": current_goal(settings.goal_hours, row["approved_ms"], row["pending_ms"]),
        }

    @app.get("/api/prompts/next")
    def next_prompt(
        exclude: str | None = None,
        kind: str | None = Query(None, pattern="^(sentence|paragraph|long)$"),
        track: str | None = Query(None, pattern="^(general|tech)$"),
        db: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        """A random prompt, preferring the ones with the fewest recordings.

        `track` narrows the domains: "general" is everyday office and business
        talk, "tech" is everything else. Omit it for all domains.
        """
        sql = """
            SELECT p.id, p.domain, p.kind, p.register, p.text, p.word_count, p.est_seconds,
                   COUNT(r.id) AS n
            FROM prompts p
            LEFT JOIN recordings r ON r.prompt_id = p.id AND r.status != 'rejected'
            WHERE p.active = 1 {kind} {exclude}
            GROUP BY p.id ORDER BY n ASC, RANDOM() LIMIT 1
        """
        params: list = []
        kind_sql = ""
        if kind:
            kind_sql = "AND p.kind = ?"
            params.append(kind)
        if track:
            marks = ",".join("?" * len(GENERAL_DOMAINS))
            kind_sql += f" AND p.domain {'IN' if track == 'general' else 'NOT IN'} ({marks})"
            params.extend(GENERAL_DOMAINS)
        row = None
        if exclude:
            row = db.execute(sql.format(kind=kind_sql, exclude="AND p.id != ?"), [*params, exclude]).fetchone()
        if row is None:  # nothing else left (or no exclude): allow a repeat
            row = db.execute(sql.format(kind=kind_sql, exclude=""), params).fetchone()
        if row is None:
            raise HTTPException(404, "متنی برای نمایش وجود ندارد.")
        out = dict(row)
        out.pop("n")
        return out

    @app.post("/api/recordings", status_code=201)
    async def create_recording(
        request: Request,
        prompt_id: str = Form(...),
        display_name: str = Form(""),
        credit_opt_in: bool = Form(False),
        consent: bool = Form(False),
        consent_version: str = Form(...),
        client_id: str = Form(""),
        duration_ms: int = Form(...),
        ref: str = Form(""),
        audio: UploadFile = File(...),
        db: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        limiter.check("upload-ip", client_ip(request), settings.uploads_per_ip_per_hour)
        who = identify(request, client_id)
        limiter.check("upload", who.client_id, settings.uploads_per_hour)
        if disk_free_mb(settings.data_dir) < settings.min_free_disk_mb:
            log.error("refusing upload: less than %d MB free in %s",
                      settings.min_free_disk_mb, settings.data_dir)
            raise HTTPException(507, "فضای ذخیره‌سازی سرور پر است؛ کمی بعد دوباره تلاش کنید.")

        display_name = " ".join(display_name.split())[:MAX_NAME_LEN]
        if credit_opt_in and not display_name:
            raise HTTPException(400, "برای آمدن نام در فهرست مشارکت‌کنندگان، نام را وارد کنید.")
        if not consent:
            raise HTTPException(400, "بدون رضایت برای انتشار، صدا ذخیره نمی‌شود.")
        if consent_version != settings.consent_version:
            raise HTTPException(409, "متن رضایت‌نامه به‌روز شده است؛ صفحه را دوباره بارگذاری کنید.")
        if not settings.min_duration_s * 1000 <= duration_ms <= settings.max_duration_s * 1000:
            raise HTTPException(400, "مدت ضبط خارج از محدوده‌ی مجاز است.")

        prompt = db.execute(
            "SELECT id, text FROM prompts WHERE id = ? AND active = 1", (prompt_id,)
        ).fetchone()
        if prompt is None:
            raise HTTPException(404, "این متن دیگر در دسترس نیست.")

        base_type = (audio.content_type or "").split(";")[0].strip().lower()
        if base_type not in AUDIO_TYPES:
            raise HTTPException(415, "فرمت صدا پشتیبانی نمی‌شود.")
        ext, looks_ok = AUDIO_TYPES[base_type]
        max_bytes = settings.max_upload_mb * 1024 * 1024
        data = await audio.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise HTTPException(413, "فایل صدا بیش از حد بزرگ است.")
        if len(data) < 1024 or not looks_ok(data):
            raise HTTPException(400, "فایل صدا خراب یا خالی است.")

        rec_id = str(uuid.uuid4())
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        audio_key = f"{month}/{rec_id}.{ext}"
        dest = settings.audio_dir / audio_key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

        try:
            db.execute(
                """
                INSERT INTO recordings (id, prompt_id, prompt_text, audio_key, mime_type,
                    size_bytes, duration_ms, display_name, credit_opt_in,
                    consent_version, dataset_license, client_id, created_at, source, ref)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id, prompt["id"], prompt["text"], audio_key, EXT_MIME[ext], len(data),
                    duration_ms, display_name or None, int(credit_opt_in),
                    consent_version, settings.dataset_license, who.client_id, now_iso(),
                    "telegram" if who.tg_user else "web", clean_ref(ref),
                ),
            )
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        return {"id": rec_id}

    @app.get("/api/validate/next")
    def next_to_validate(
        request: Request,
        client_id: str | None = None,
        exclude: str | None = None,
        db: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        """A pending clip this browser didn't record and hasn't voted on.
        Clips closest to a decision come first."""
        client_id = identify(request, client_id).client_id
        row = db.execute(
            """
            SELECT r.id, r.prompt_text, r.duration_ms, p.kind
            FROM recordings r JOIN prompts p ON p.id = r.prompt_id
            WHERE r.status = 'pending' AND r.client_id != ? AND r.id != ?
              AND NOT EXISTS (SELECT 1 FROM votes v
                              WHERE v.recording_id = r.id AND v.client_id = ?)
            ORDER BY (r.up_votes + r.down_votes) DESC, RANDOM() LIMIT 1
            """,
            (client_id, exclude or "", client_id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "فعلاً صدایی برای بررسی نیست.")
        return {
            "id": row["id"],
            "text": row["prompt_text"],
            "kind": row["kind"],
            "duration_ms": row["duration_ms"],
            "audio_url": f"/api/recordings/{row['id']}/audio",
        }

    @app.get("/api/recordings/{rec_id}/audio")
    def get_audio(rec_id: str, db: sqlite3.Connection = Depends(get_db)) -> FileResponse:
        row = db.execute(
            "SELECT audio_key, mime_type FROM recordings WHERE id = ? AND status != 'rejected'",
            (rec_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "صدا پیدا نشد.")
        path = settings.audio_dir / row["audio_key"]
        if not path.is_file():
            raise HTTPException(404, "صدا پیدا نشد.")
        return FileResponse(path, media_type=row["mime_type"])

    @app.post("/api/recordings/{rec_id}/votes")
    def vote(
        rec_id: str, body: VoteIn, request: Request, db: sqlite3.Connection = Depends(get_db)
    ) -> dict:
        limiter.check("vote", client_ip(request), settings.votes_per_hour)
        client_id = identify(request, body.client_id).client_id
        db.execute("BEGIN IMMEDIATE")
        try:
            rec = db.execute(
                "SELECT client_id, status, up_votes, down_votes FROM recordings WHERE id = ?",
                (rec_id,),
            ).fetchone()
            if rec is None:
                raise HTTPException(404, "صدا پیدا نشد.")
            if rec["client_id"] == client_id:
                raise HTTPException(403, "صدای خودتان را نمی‌توانید تأیید کنید.")
            if rec["status"] != "pending":
                raise HTTPException(409, "بررسی این صدا تمام شده است.")
            try:
                db.execute(
                    "INSERT INTO votes (recording_id, client_id, is_valid, created_at) VALUES (?, ?, ?, ?)",
                    (rec_id, client_id, int(body.is_valid), now_iso()),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "قبلاً به این صدا رأی داده‌اید.")
            up = rec["up_votes"] + int(body.is_valid)
            down = rec["down_votes"] + int(not body.is_valid)
            n = settings.votes_to_decide
            status = "pending"
            if up >= n and up > down:
                status = "approved"
            elif down >= n and down > up:
                status = "rejected"
            db.execute(
                "UPDATE recordings SET up_votes = ?, down_votes = ?, status = ? WHERE id = ?",
                (up, down, status, rec_id),
            )
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return {"status": status, "up_votes": up, "down_votes": down}

    # --------------------------------------------------------------- telegram

    @app.post("/tg/webhook", include_in_schema=False)
    async def telegram_webhook(request: Request) -> dict:
        secret = settings.tg_webhook_secret
        if not (settings.tg_bot_token and secret):
            raise HTTPException(404)
        given = request.headers.get(WEBHOOK_SECRET_HEADER, "")
        if not hmac.compare_digest(given.encode(), secret.encode()):
            raise HTTPException(403)
        try:
            update = await request.json()
        except ValueError:
            return {}
        return webhook_reply(update if isinstance(update, dict) else {}, settings.public_url)

    return app


app = create_app()
