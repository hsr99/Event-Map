#!/usr/bin/env python3
"""
tools/watch_instagram.py - CLI wrapper to check enabled Instagram accounts from
Supabase `scrape_sources` for new event posters and send them to /admin.

Usage:
    python tools/watch_instagram.py
    python tools/watch_instagram.py --dry-run
    python tools/watch_instagram.py --auto-publish
"""
import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend import store  # noqa: E402
from backend.scrapers import runs  # noqa: E402
from backend.scrapers.instagram import (  # noqa: E402
    MAX_POSTERS_PER_RUN,
    run_instagram_sources,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Send new event posters from Instagram to the review desk.")
    ap.add_argument("--dry-run", action="store_true", help="read posters and print, save nothing")
    ap.add_argument("--limit", type=int, default=MAX_POSTERS_PER_RUN, help="max posts to check this run")
    ap.add_argument("--auto-publish", action="store_true",
                    help="put confident events straight on the map (default: all go to review)")
    args = ap.parse_args()

    sources = store.list_scrape_sources(kind="instagram", enabled_only=True)
    if not sources:
        print("[Instagram] No enabled Instagram accounts in Supabase. Add them in /admin -> Sources.")
        return 1

    # Same cooldown as "Scrape now": a dry run reads Instagram too, so it counts.
    cooldown = runs.instagram_cooldown_left()
    if cooldown:
        left, reason = cooldown
        print(f"[Instagram] {reason} Try again in {runs.format_duration(left)}.")
        return 3

    run_id = store.create_scrape_run(kind="instagram", trigger="manual", status="running")["id"]
    try:
        res = run_instagram_sources(
            sources,
            limit=args.limit,
            dry_run=args.dry_run,
            force_auto_publish=args.auto_publish,
        )
    except BaseException as exc:  # includes Ctrl+C: never leave the run marked "running"
        runs.finish(run_id, status="failed", error=f"Manual run stopped: {type(exc).__name__}")
        raise

    runs.finish(
        run_id,
        # "failed" means setup didn't pass and nothing was read, so no cooldown.
        status="cancelled" if res["status"] == "failed" else res["status"],
        found=res["found"],
        added=res["added"],
        published=res["published"],
        skipped=res["skipped"],
        log=res["log"],
        error=res["error"],
    )

    if res["status"] == "blocked":
        print(f"\n[Instagram] Instagram pushed back:\n  {res['error']}")
        print("  Stopped for 24 hours. If it keeps happening, open the spare account in Firefox,")
        print("  clear any security check, delete data/instagram_cookies.txt, close Firefox and try again.")
        return 2
    if res["status"] == "failed":
        print(f"[Instagram] {res['error']}", file=sys.stderr)
        return 1

    print(
        f"\n[Instagram] Checked {res['found']} post(s): {res['published']} published, "
        f"{res['added']} sent to review, {res['skipped']} skipped"
        f"{' (dry run: nothing saved)' if args.dry_run else ''}."
    )
    if res["added"] and not args.dry_run:
        print("  Review them at /admin.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except store.StoreNotConfigured as exc:
        print(f"[Instagram] {exc}", file=sys.stderr)
        sys.exit(1)
