#!/usr/bin/env python3
"""
tools/scrape_web.py - Website scraper worker for GitHub Actions and local runs.

Usage:
    python tools/scrape_web.py                   # queued web runs + all due web sources (6h)
    python tools/scrape_web.py --run-id 42       # process one specific queued run (Scrape now)
    python tools/scrape_web.py --source 7 --dry-run
    python tools/scrape_web.py --refresh         # re-scrape existing review & published events
    python tools/scrape_web.py --refresh --event 26
"""
import argparse
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend import store  # noqa: E402
from backend.notify import send_telegram  # noqa: E402
from backend.scrapers import runs  # noqa: E402
from backend.scrapers.http import PoliteClient  # noqa: E402
from backend.scrapers.web import DEFAULT_AI_BUDGET, rescrape_event, run_web_source  # noqa: E402


def _admin_url() -> str:
    base = (os.environ.get("SITE_URL") or "https://chennai-events-map.vercel.app").rstrip("/")
    return f"{base}/admin"


def _execute_run(run_row: Dict[str, Any], budget: Dict[str, int]) -> Dict[str, Any]:
    run_id = run_row["id"]
    runs.mark_running(run_id)
    source_id = run_row.get("source_id")

    if source_id is not None:
        src = store.get_scrape_source(source_id)
        if not src:
            runs.finish(run_id, status="failed", error=f"Source #{source_id} no longer exists.")
            return {"status": "failed", "found": 0, "added": 0, "published": 0, "skipped": 0, "blocked_names": [], "failed_names": [f"#{source_id}"]}
        sources = [src]
    else:
        sources = store.list_scrape_sources(kind="web", enabled_only=True)

    totals = {"found": 0, "added": 0, "published": 0, "skipped": 0}
    combined_log: List[Dict[str, Any]] = []
    blocked_names: List[str] = []
    failed_names: List[str] = []
    errors: List[str] = []

    for src in sources:
        print(f"[WebScrape] Running '{src['name']}' ({src['target']})...")
        res = run_web_source(src, budget=budget, dry_run=False)
        for k in totals:
            totals[k] += res.get(k, 0)
        for entry in res.get("log") or []:
            combined_log.append({"source": src["name"], **entry})
        store.touch_source_last_run(src["id"])
        if res["status"] == "blocked":
            blocked_names.append(src["name"])
            if res.get("error"):
                errors.append(f"{src['name']}: {res['error']}")
        elif res["status"] == "failed":
            failed_names.append(src["name"])
            if res.get("error"):
                errors.append(f"{src['name']}: {res['error']}")
        print(
            f"  -> {res['status']}: found={res['found']} published={res['published']} "
            f"review={res['added']} skipped={res['skipped']}"
        )

    final_status = "done"
    if len(sources) == 1 and blocked_names:
        final_status = "blocked"
    elif len(sources) == 1 and failed_names:
        final_status = "failed"
    elif failed_names and not (totals["added"] or totals["published"]):
        final_status = "failed"

    runs.finish(
        run_id,
        status=final_status,
        found=totals["found"],
        added=totals["added"],
        published=totals["published"],
        skipped=totals["skipped"],
        log=combined_log,
        error="; ".join(errors) if errors else None,
    )
    return {
        "status": final_status,
        **totals,
        "blocked_names": blocked_names,
        "failed_names": failed_names,
    }


def _notify_summary(results: List[Dict[str, Any]]) -> None:
    added = sum(r["added"] for r in results)
    published = sum(r["published"] for r in results)
    blocked = [name for r in results for name in r["blocked_names"]]
    failed = [name for r in results for name in r["failed_names"]]

    if not (added or published or blocked or failed):
        return

    lines = ["Gathr website scrape finished:"]
    if added or published:
        lines.append(f"- {published + added} new event(s): {published} published, {added} waiting for review.")
    if blocked:
        lines.append(f"- Blocked (robots.txt / 403 / 429): {', '.join(dict.fromkeys(blocked))}")
    if failed:
        lines.append(f"- Failed: {', '.join(dict.fromkeys(failed))}")
    if added or blocked or failed:
        lines.append(f"Open review desk: {_admin_url()}")
    send_telegram("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser(description="Run scheduled or queued website scrapes.")
    ap.add_argument("--run-id", type=int, help="process one specific queued scrape_runs ID")
    ap.add_argument("--source", type=int, help="run one specific scrape_sources ID directly")
    ap.add_argument("--refresh", action="store_true", help="re-scrape existing review/published events to enrich missing fields")
    ap.add_argument("--event", type=int, help="with --refresh: re-scrape only this single event ID")
    ap.add_argument("--match", help="with --refresh: only refresh events whose booking_link or source_url contains this text (e.g. allevents)")
    ap.add_argument("--no-vlm", action="store_true", help="with --refresh: skip poster VLM reads (fast, zero AI quota)")
    ap.add_argument("--dry-run", action="store_true", help="with --source or --refresh: print results without saving")
    ap.add_argument("--ai-budget", type=int, default=DEFAULT_AI_BUDGET, help="max VLM reads for this run")
    args = ap.parse_args()

    budget = {"remaining": args.ai_budget}

    if args.refresh:
        if args.event is not None:
            ev = store.get_admin_event(args.event)
            if not ev:
                print(f"[WebScrape] Event #{args.event} not found.", file=sys.stderr)
                return 1
            targets = [ev]
        else:
            targets = store.list_admin_events("review") + store.list_admin_events("published")
            if args.match:
                needle = args.match.lower()
                targets = [
                    ev for ev in targets
                    if needle in ((ev.get("booking_link") or "") + " " + ((ev.get("submission") or {}).get("source_url") or "")).lower()
                ]
        print(f"[WebScrape] Refreshing {len(targets)} event(s){' (no VLM)' if args.no_vlm else ''}{' (dry run)' if args.dry_run else ''}...")
        updated_count = 0
        with PoliteClient() as client:
            for ev in targets:
                updated, changed = rescrape_event(ev, client=client, dry_run=args.dry_run, use_vlm=not args.no_vlm)
                title = (ev.get("title") or "Untitled")[:45]
                if changed:
                    updated_count += 1
                    verb = "would update" if args.dry_run else "updated"
                    extra = f" -> {updated.get('booking_link')}" if "booking_link" in changed and not args.dry_run else ""
                    print(f"  [#{ev['id']}] {title} -> {verb}: {', '.join(changed)}{extra}")
                else:
                    print(f"  [#{ev['id']}] {title} -> no new details")
        print(f"\n[WebScrape] Refresh done: {updated_count}/{len(targets)} event(s) had new details.")
        return 0

    if args.source is not None:
        src = store.get_scrape_source(args.source)
        if not src or src["kind"] != "web":
            print(f"[WebScrape] Website source #{args.source} not found.", file=sys.stderr)
            return 1
        if args.dry_run:
            res = run_web_source(src, budget=budget, dry_run=True)
            for item in res["log"]:
                print(f"  [{item['outcome']}] {item['url']} -> {item['reason']}")
            print(
                f"\n[WebScrape] Dry run {res['status']}: found={res['found']} "
                f"published={res['published']} review={res['added']} skipped={res['skipped']}"
            )
            return 0
        run_row = runs.enqueue("web", source_id=src["id"], trigger="manual")
        summary = _execute_run(run_row, budget)
        _notify_summary([summary])
        return 0

    results: List[Dict[str, Any]] = []

    if args.run_id is not None:
        run_row = store.get_scrape_run(args.run_id)
        if not run_row:
            print(f"[WebScrape] Run #{args.run_id} not found.", file=sys.stderr)
            return 1
        if run_row["status"] != "queued":
            print(f"[WebScrape] Run #{args.run_id} is already {run_row['status']}.")
            return 0
        results.append(_execute_run(run_row, budget))
        _notify_summary(results)
        return 0

    # Default mode (6h schedule): drain any manually queued web runs first...
    while True:
        queued = runs.claim_next("web")
        if not queued:
            break
        results.append(_execute_run(queued, budget))

    # ...then run every enabled website source whose last_run_at is >= 6 hours old.
    due = runs.due_web_sources()
    if due:
        print(f"[WebScrape] {len(due)} enabled website source(s) due.")
        for src in due:
            run_row = runs.enqueue("web", source_id=src["id"], trigger="schedule")
            results.append(_execute_run(run_row, budget))
    else:
        print("[WebScrape] No website sources due right now.")

    _notify_summary(results)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except store.StoreNotConfigured as exc:
        print(f"[WebScrape] {exc}", file=sys.stderr)
        sys.exit(1)
