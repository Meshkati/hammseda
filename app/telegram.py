"""Telegram Mini App support.

The Mini App is the same web frontend opened inside Telegram. Instead of a
random browser id, it identifies the contributor by the Telegram account:
every API call carries Telegram's signed `initData`, which we verify with the
bot token (https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app).
The account id itself is never stored, only a keyed hash of it (tg_client_id).

The bot itself only has to answer /start with a button that opens the Mini
App, which it does by replying in the webhook response body; no outgoing
calls to api.telegram.org are made while serving requests.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl

from .ref import clean_ref

INIT_DATA_HEADER = "X-Telegram-Init-Data"
WEBHOOK_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
# Prefix of the client_id given to Telegram users. Browsers may not use it, so
# nobody can vote or record as someone else's account.
CLIENT_ID_PREFIX = "tg-"


def tg_client_id(user_id: int | str, key: str) -> str:
    """The client_id stored for a Telegram account: an HMAC of the user id.

    Telegram ids are short numbers, so a plain hash could be reversed by trying
    them all. The key lives in the environment, not in the database, so a
    leaked database alone doesn't tell which account recorded what."""
    digest = hmac.new(key.encode(), f"tg:{user_id}".encode(), hashlib.sha256).hexdigest()
    return f"{CLIENT_ID_PREFIX}{digest[:32]}"


class InvalidInitData(ValueError):
    pass


@dataclass(frozen=True)
class TelegramUser:
    id: int
    first_name: str
    last_name: str
    username: str

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name) if p)


def _check_string(fields: dict[str, str], skip: set[str]) -> bytes:
    return "\n".join(f"{k}={v}" for k, v in sorted(fields.items()) if k not in skip).encode()


def verify_init_data(
    init_data: str, bot_token: str, max_age_s: int, now: float | None = None
) -> TelegramUser:
    """Return the user from a Mini App's initData, or raise InvalidInitData."""
    if not init_data or not bot_token or len(init_data) > 4096:
        raise InvalidInitData("missing")
    try:
        fields = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError as e:
        raise InvalidInitData("malformed") from e
    received = fields.get("hash", "")
    if not received:
        raise InvalidInitData("unsigned")

    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    # Clients since Bot API 8.0 also send a `signature` field. The docs say to
    # sign every field except `hash`; accept the variant without `signature`
    # as well. Both are HMACs with the bot token, so neither can be forged.
    ok = any(
        hmac.compare_digest(
            hmac.new(secret, _check_string(fields, skip), hashlib.sha256).hexdigest(), received
        )
        for skip in ({"hash"}, {"hash", "signature"})
    )
    if not ok:
        raise InvalidInitData("bad signature")

    try:
        auth_date = int(fields.get("auth_date", ""))
    except ValueError as e:
        raise InvalidInitData("no auth_date") from e
    now = time.time() if now is None else now
    if max_age_s > 0 and now - auth_date > max_age_s:
        raise InvalidInitData("expired")

    try:
        user = json.loads(fields["user"])
        return TelegramUser(
            id=int(user["id"]),
            first_name=str(user.get("first_name", "")),
            last_name=str(user.get("last_name", "")),
            username=str(user.get("username", "")),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise InvalidInitData("no user") from e


WELCOME_TEXT = (
    "سلام! به هم‌صدا خوش آمدید 🎙\n\n"
    "هم‌صدا یک دیتاست باز از گفتار فارسی با کلمه‌های انگلیسی می‌سازد "
    "(مثل «این فایل رو برام share کن») تا مدل‌های تشخیص گفتار، "
    "حرف زدن واقعی ما را سر کار بهتر بفهمند.\n\n"
    "• ضبط: جمله‌های کوتاه را یکی‌یکی بخوانید و بفرستید؛ ده جمله حدود دو دقیقه است. "
    "جمله‌ها عمومی یا فنی‌اند، به انتخاب خودتان.\n"
    "• بررسی: به صدای دیگران گوش بدهید و بگویید با متن می‌خواند یا نه.\n\n"
    "ایمیل و ثبت‌نام لازم نیست. شناسه‌ی تلگرام شما ذخیره نمی‌شود."
)


def webhook_reply(update: dict, public_url: str) -> dict:
    """Answer an incoming update. The returned dict is sent back as the webhook
    response, which Telegram executes as a Bot API call ({} = do nothing)."""
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private" or "text" not in msg:
        return {}
    base = public_url.rstrip("/")
    # t.me/<bot>?start=linkedin arrives as "/start linkedin": pass the channel
    # label on to the site, which stores it with the recordings (see app/ref.py).
    command, _, payload = msg["text"].strip().partition(" ")
    ref = clean_ref(payload) if command.split("@")[0] == "/start" else None
    query = f"?ref={ref}" if ref else ""
    return {
        "method": "sendMessage",
        "chat_id": chat["id"],
        "text": WELCOME_TEXT,
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "🎙 ضبط صدا", "web_app": {"url": f"{base}/{query}"}}],
                [{"text": "🎧 بررسی صداها", "web_app": {"url": f"{base}/validate{query}"}}],
            ]
        },
    }
