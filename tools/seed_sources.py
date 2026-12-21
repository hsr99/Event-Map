#!/usr/bin/env python3
"""
tools/seed_sources.py - Seed initial Instagram accounts and starter website sources.

  * Instagram accounts from tools/instagram_accounts.txt -> enabled=True, auto_publish=False
  * Starter Chennai websites -> enabled=False (paused until verified via robots.txt & terms)

Safe to re-run: existing sources keep their current enabled/auto_publish settings.

Usage:
    python tools/seed_sources.py
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend import store  # noqa: E402
from backend.scrapers.instagram import load_accounts_file  # noqa: E402

STARTER_WEBSITES = [
    {
        "name": "Luma Chennai",
        "target": "https://lu.ma/chennai",
        "link_pattern": r"https?://(lu\.ma|luma\.com)/[a-z0-9]{6,}",
        "notes": "Community, tech & creative meetups (JSON-LD with exact coordinates). Verify before enabling.",
    },
    {
        "name": "FOSS United Chennai",
        "target": "https://fossunited.org/c/chennai",
        "link_pattern": r"https?://fossunited\.org/c/chennai/[a-z0-9-]+",
        "notes": "Open-source & developer meetups (poster + page text fallback).",
    },
    {
        "name": "eChai Chennai",
        "target": "https://echai.ventures/chennai",
        "link_pattern": r"https?://echai\.ventures/events/[a-z0-9-]+",
        "notes": "Startup & founder community meetups.",
    },
    {
        "name": "AllEvents Chennai",
        "target": "https://allevents.in/chennai",
        "link_pattern": r"https?://allevents\.in/chennai/[^/]+/\d+",
        "notes": "Broad Chennai workshops, gigs & small events (JSON-LD if robots.txt allows).",
    },
    {
        "name": "Meetup Chennai",
        "target": "https://www.meetup.com/find/?location=in--chennai&source=EVENTS",
        "link_pattern": r"https?://(www\.)?meetup\.com/[^/]+/events/\d+",
        "notes": "Recurring Chennai community groups (check robots.txt before enabling).",
    },
    {
        "name": "Townscript Chennai",
        "target": "https://www.townscript.com/in/chennai",
        "link_pattern": r"https?://(www\.)?townscript\.com/e/[a-z0-9-]+",
        "notes": "Workshops, marathons & college events.",
    },
    {
        "name": "KonfHub Chennai",
        "target": "https://konfhub.com/events?city=Chennai",
        "link_pattern": r"https?://konfhub\.com/[a-z0-9-]+",
        "notes": "Tech conferences, workshops & student events.",
    },
    {
        "name": "Knowafest Chennai (College Fests)",
        "target": "https://www.knowafest.com/cities/chennai",
        "link_pattern": r"https?://(www\.)?knowafest\.com/event/[a-z0-9-]+",
        "notes": "Chennai college culturals, symposiums & techfests.",
    },
]


def main() -> int:
    handles = load_accounts_file()
    ig_count = 0
    for handle in handles:
        store.upsert_scrape_source(
            kind="instagram",
            name=f"@{handle}",
            target=handle,
            enabled=True,
            auto_publish=False,
            notes="Seeded from tools/instagram_accounts.txt",
        )
        ig_count += 1

    web_count = 0
    for site in STARTER_WEBSITES:
        store.upsert_scrape_source(
            kind="web",
            name=site["name"],
            target=site["target"],
            link_pattern=site.get("link_pattern"),
            enabled=False,
            auto_publish=False,
            notes=site.get("notes"),
        )
        web_count += 1

    print(f"[Seed] Ensured {ig_count} Instagram source(s) (enabled) and {web_count} starter website(s) (paused).")
    print("  Open /admin -> Sources to test and turn on websites one at a time.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except store.StoreNotConfigured as exc:
        print(f"[Seed] {exc}", file=sys.stderr)
        sys.exit(1)
