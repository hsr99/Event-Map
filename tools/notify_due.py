#!/usr/bin/env python3
"""
tools/notify_due.py - Send the twice-daily Telegram reminder for Instagram scraping.

Triggered by .github/workflows/instagram-reminder.yml at 9:00 AM and 9:00 PM IST.
Checks whether the local helper on your computer is currently online and whether
an Instagram safety cooldown is active.
"""
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend import store  # noqa: E402
from backend.notify import is_configured, send_telegram  # noqa: E402
from backend.scrapers import runs  # noqa: E402


def main() -> int:
    if not is_configured():
        print("[Notify] TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; nothing to send.")
        return 0

    site = (os.environ.get("SITE_URL") or "https://chennai-events-map.vercel.app").rstrip("/")
    admin_url = f"{site}/admin"

    enabled_count = 0
    helper_online = None
    cooldown_note = ""

    if store.is_configured():
        try:
            enabled_count = len(store.list_scrape_sources(kind="instagram", enabled_only=True))
            status = runs.agent_status()
            helper_online = status["online"]
            cd = runs.instagram_cooldown_left()
            if cd:
                left, why = cd
                cooldown_note = f"\nNote: {why} ({runs.format_duration(left)} remaining)"
        except Exception as exc:
            print(f"[Notify] Could not check Supabase status: {exc}", file=sys.stderr)

    lines = [f"Time for a Gathr Instagram scrape ({enabled_count} active account(s))."]
    lines.append(f"Open /admin -> Sources and tap 'Scrape all Instagram': {admin_url}")
    if helper_online is False:
        lines.append("Heads up: your local Instagram helper looks offline. Turn on your PC or start gathr-instagram-agent so the job can run.")
    elif helper_online is True:
        lines.append("Local helper is online and ready.")
    if cooldown_note:
        lines.append(cooldown_note.strip())

    sent = send_telegram("\n".join(lines))
    print("[Notify] Telegram reminder sent." if sent else "[Notify] Failed to send Telegram reminder.")
    return 0 if sent else 1


if __name__ == "__main__":
    sys.exit(main())
