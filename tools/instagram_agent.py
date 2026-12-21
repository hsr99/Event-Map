#!/usr/bin/env python3
"""
tools/instagram_agent.py - Local background helper on your computer for Instagram scrapes.

Polls Supabase `scrape_runs` every 60 seconds for queued Instagram jobs triggered
from /admin ("Scrape now"), runs them with your spare account's Firefox cookies,
and writes heartbeats to `scrape_agents` so /admin shows "Helper online".

Usage:
    python tools/instagram_agent.py          # run forever (for systemd --user)
    python tools/instagram_agent.py --once   # check the queue once and exit
"""
import argparse
import os
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend import store  # noqa: E402
from backend.notify import send_telegram  # noqa: E402
from backend.scrapers import runs  # noqa: E402
from backend.scrapers.instagram import MAX_POSTERS_PER_RUN, run_instagram_sources  # noqa: E402

POLL_SECONDS = 60


def _admin_url() -> str:
    base = (os.environ.get("SITE_URL") or "https://chennai-events-map.vercel.app").rstrip("/")
    return f"{base}/admin"


def process_one_run(run_row: dict) -> None:
    run_id = run_row["id"]
    source_id = run_row.get("source_id")

    if source_id is not None:
        src = store.get_scrape_source(source_id)
        if not src:
            runs.finish(run_id, status="failed", error=f"Source #{source_id} not found.")
            return
        sources = [src]
        label = src["name"]
    else:
        sources = store.list_scrape_sources(kind="instagram", enabled_only=True)
        label = f"{len(sources)} Instagram account(s)"

    print(f"[Agent] Starting run #{run_id} ({label})...")
    res = run_instagram_sources(sources, limit=MAX_POSTERS_PER_RUN, dry_run=False)

    runs.finish(
        run_id,
        status=res["status"],
        found=res["found"],
        added=res["added"],
        published=res["published"],
        skipped=res["skipped"],
        log=res["log"],
        error=res["error"],
    )
    print(
        f"[Agent] Run #{run_id} {res['status']}: found={res['found']} "
        f"published={res['published']} review={res['added']} skipped={res['skipped']}"
    )

    if res["status"] == "blocked":
        send_telegram(
            f"Gathr Instagram scrape blocked ({label}).\n"
            f"Paused for 24 hours to protect the spare account.\n"
            f"Detail: {(res['error'] or '')[:250]}\n"
            f"Runs tab: {_admin_url()}"
        )
    elif res["status"] == "failed":
        send_telegram(
            f"Gathr Instagram scrape failed ({label}):\n"
            f"{(res['error'] or 'Unknown error')[:300]}"
        )
    elif res["added"] or res["published"]:
        send_telegram(
            f"Gathr Instagram scrape done ({label}):\n"
            f"- {res['published'] + res['added']} new event(s): {res['published']} published, {res['added']} waiting for review.\n"
            f"Review desk: {_admin_url()}"
        )


def poll_once() -> bool:
    store.heartbeat_agent(runs.AGENT_NAME)
    queued = runs.claim_next("instagram")
    if not queued:
        return False
    process_one_run(queued)
    store.heartbeat_agent(runs.AGENT_NAME)
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Local helper that runs queued Instagram scrapes from /admin.")
    ap.add_argument("--once", action="store_true", help="check the queue once and exit")
    ap.add_argument("--interval", type=int, default=POLL_SECONDS, help="seconds between polls")
    args = ap.parse_args()

    print(f"[Agent] Gathr Instagram helper started (polling every {args.interval}s)...")
    if args.once:
        poll_once()
        return 0

    while True:
        try:
            poll_once()
        except KeyboardInterrupt:
            print("\n[Agent] Stopped.")
            return 0
        except Exception as exc:
            print(f"[Agent] Poll error: {exc}", file=sys.stderr)
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            print("\n[Agent] Stopped.")
            return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except store.StoreNotConfigured as exc:
        print(f"[Agent] {exc}", file=sys.stderr)
        sys.exit(1)
