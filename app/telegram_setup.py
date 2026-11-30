"""One-off Telegram bot setup: webhook, menu button, commands and descriptions.

Run on the server after setting HAMSEDA_TG_BOT_TOKEN and HAMSEDA_TG_WEBHOOK_SECRET:

    docker compose exec app python -m app.telegram_setup

Safe to run again. The server must reach api.telegram.org (not possible from
inside Iran).
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

from .config import Settings
from .telegram import WELCOME_TEXT


def call(token: str, method: str, **params) -> dict:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = json.load(res)
    except urllib.error.HTTPError as e:
        body = json.load(e)
    if not body.get("ok"):
        raise SystemExit(f"{method} failed: {body.get('description')}")
    return body["result"]


def main() -> None:
    s = Settings()
    if not s.tg_bot_token or not s.tg_webhook_secret:
        sys.exit("Set HAMSEDA_TG_BOT_TOKEN and HAMSEDA_TG_WEBHOOK_SECRET first.")
    base = s.public_url.rstrip("/")
    if not base.startswith("https://"):
        sys.exit("HAMSEDA_PUBLIC_URL must be https:// (Telegram requires it).")

    me = call(s.tg_bot_token, "getMe")
    print(f"bot: @{me['username']}")
    if s.tg_bot_username and s.tg_bot_username.lstrip("@").lower() != me["username"].lower():
        print(f"warning: HAMSEDA_TG_BOT_USERNAME is {s.tg_bot_username}, not {me['username']}")

    call(
        s.tg_bot_token, "setWebhook",
        url=f"{base}/tg/webhook",
        secret_token=s.tg_webhook_secret,
        allowed_updates=["message"],
        drop_pending_updates=True,
    )
    call(
        s.tg_bot_token, "setChatMenuButton",
        menu_button={"type": "web_app", "text": "هم‌صدا", "web_app": {"url": f"{base}/"}},
    )
    call(
        s.tg_bot_token, "setMyCommands",
        commands=[{"command": "start", "description": "شروع و باز کردن هم‌صدا"}],
    )
    call(
        s.tg_bot_token, "setMyShortDescription",
        short_description="دیتاست باز گفتار فارسی با اصطلاحات فنی انگلیسی. متن بخوانید و صدایتان را اهدا کنید.",
    )
    call(s.tg_bot_token, "setMyDescription", description=WELCOME_TEXT[:512])
    print(f"webhook: {base}/tg/webhook")
    print("done. In @BotFather, also set the Main Mini App URL to", f"{base}/")


if __name__ == "__main__":
    main()
