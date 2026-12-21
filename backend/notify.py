"""
backend/notify.py - Send notifications to the operators via Telegram Bot API.

Configure in .env / GitHub secrets:
    TELEGRAM_BOT_TOKEN   from @BotFather
    TELEGRAM_CHAT_ID     one or more comma-separated chat IDs (DMs or a group)

If either variable is unset, send_telegram() is a quiet no-op so local runs
still work without Telegram configured.
"""
import os
import sys
from typing import List

import httpx


def _env(name: str) -> str:
    return os.environ.get(name, "").strip().strip('"').strip("'")


def _chat_ids() -> List[str]:
    raw = _env("TELEGRAM_CHAT_ID")
    return [cid.strip() for cid in raw.split(",") if cid.strip()]


def is_configured() -> bool:
    return bool(_env("TELEGRAM_BOT_TOKEN") and _chat_ids())


def send_telegram(text: str, *, disable_preview: bool = True) -> bool:
    """Send a plain-text Telegram message to every configured chat ID.

    Returns True if at least one delivery succeeded.
    """
    token = _env("TELEGRAM_BOT_TOKEN")
    chat_ids = _chat_ids()
    if not token or not chat_ids:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    delivered = False
    for chat_id in chat_ids:
        payload = {
            "chat_id": chat_id,
            "text": text[:4000],
            "disable_web_page_preview": disable_preview,
        }
        try:
            resp = httpx.post(url, json=payload, timeout=15)
            resp.raise_for_status()
            delivered = True
        except Exception as exc:
            print(f"[notify] Telegram send failed for {chat_id}: {exc}", file=sys.stderr)
    return delivered
