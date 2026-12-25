"""
backend/scrapers/instagram.py - Shared Instagram poster scraping logic.

Used by both:
  * tools/instagram_agent.py (polls Supabase scrape_runs on your PC)
  * tools/watch_instagram.py (manual CLI runs)

Reads Instagram via gallery-dl using Firefox cookies from a spare account.
Stops immediately on any sign of pushback (429, login, checkpoint, challenge).
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from backend import dedupe, store
from backend.caption_check import check_caption, rules_out
from backend.classify import format_full_description, normalize_schedule, summarize_description
from backend.confidence import assess
from backend.contacts import normalize_instagram, normalize_link, normalize_phone
from backend.extractor import extract_poster_details
from backend.geocoder import choose_area
from backend.places import pin_venue
from backend.posters import InvalidPoster, inspect_poster
from backend.qr import apply_qr
from backend.scrapers import in_chennai, is_over, is_too_far
from backend.scrapers.jsonld import is_form_url, same_url

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
SEEN_FILE = ROOT_DIR / "data" / "instagram_seen.json"
COOKIES_FILE = ROOT_DIR / "data" / "instagram_cookies.txt"
GALLERY_DL = Path(sys.executable).with_name("gallery-dl.exe" if sys.platform == "win32" else "gallery-dl")

LOOKBACK_DAYS = 30
POSTS_SCANNED = 6
LATEST_POSTS = 3
MAX_POSTERS_PER_RUN = 25
SEEN_KEPT = 60

PUSHBACK_SIGNS = (
    "429", "too many requests", "login", "challenge", "checkpoint",
    "401", "403", "rate limit", "please wait",
)


class InstagramPushback(Exception):
    """Instagram rate-limited or challenged the session; stop for 24 hours."""


def pause(low: float, high: float) -> None:
    time.sleep(random.uniform(low, high))


def load_seen() -> Dict[str, List[str]]:
    try:
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_seen(seen: Dict[str, List[str]]) -> None:
    SEEN_FILE.parent.mkdir(exist_ok=True)
    SEEN_FILE.write_text(json.dumps(seen, indent=1, sort_keys=True), encoding="utf-8")


def save_login(handle: str) -> bool:
    COOKIES_FILE.parent.mkdir(exist_ok=True)
    subprocess.run(
        [
            str(GALLERY_DL),
            "--cookies-from-browser", "firefox",
            "--cookies-export", str(COOKIES_FILE),
            "--post-range", "1", "-s",
            f"https://www.instagram.com/{handle}/posts/",
        ],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    return COOKIES_FILE.exists() and "sessionid" in COOKIES_FILE.read_text(encoding="utf-8")


def ensure_ready(first_handle: str) -> Tuple[bool, str]:
    """Verify gallery-dl is installed and cookies exist (exporting once from Firefox if needed)."""
    if not GALLERY_DL.exists():
        return False, "gallery-dl isn't installed in this Python environment (pip install gallery-dl)."
    if not COOKIES_FILE.exists():
        print("[Instagram] Copying the spare account's login from Firefox (close Firefox if this fails)...")
        if not save_login(first_handle):
            COOKIES_FILE.unlink(missing_ok=True)
            return (
                False,
                "No Instagram login found in Firefox. Log in to the spare account on instagram.com "
                "in Firefox, close Firefox completely, and run again.",
            )
        pause(5, 15)
    return True, ""


def fetch_posts(handle: str) -> List[Dict[str, Any]]:
    cmd = [
        str(GALLERY_DL),
        "--cookies", str(COOKIES_FILE),
        "--post-range", f"1-{POSTS_SCANNED}",
        "--sleep-request", "3-8",
        "-j",
        f"https://www.instagram.com/{handle}/posts/",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    errors = "\n".join(line for line in result.stderr.splitlines() if "[error]" in line or "[warning]" in line)
    if errors and any(sign in errors.lower() for sign in PUSHBACK_SIGNS):
        raise InstagramPushback(errors.strip()[:300])
    try:
        messages = json.loads(result.stdout or "[]")
    except ValueError:
        raise RuntimeError((errors or result.stderr or "no output").strip()[:300])
    if not isinstance(messages, list):
        return []

    posts: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for message in messages:
        if not (isinstance(message, list) and len(message) == 3 and message[0] == 3):
            continue
        url, meta = message[1], message[2]
        code = meta.get("post_shortcode") or meta.get("shortcode")
        if not code or code in posts:
            continue
        posts[code] = {
            "shortcode": code,
            "date": datetime.strptime(meta["post_date"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc),
            "pinned": bool(meta.get("pinned")),
            "image_url": meta.get("display_url") or (url if meta.get("type") == "image" else None),
            "format": meta.get("type") or "",
            "caption": meta.get("description") or "",
        }
    return list(posts.values())


def new_posts(posts: List[Dict[str, Any]], seen_ids: set, cutoff: datetime) -> List[Dict[str, Any]]:
    latest = sorted(posts, key=lambda p: p["date"], reverse=True)[:LATEST_POSTS]
    return [p for p in latest if p["date"] >= cutoff and p["shortcode"] not in seen_ids and p["image_url"]]


def _build_event_from_details(
    details: Dict[str, Any], caption: str = "", save: bool = True
) -> Tuple[Dict[str, Any], List[str], str]:
    geo = pin_venue(details["venue"], details["area"], save=save)
    review = list(details["needs_review"])
    if geo["precision"] in ("city", "road"):
        review.append("location")
    title = details["title"][:200]
    description = summarize_description(title, details["description"])
    full_description = (
        details.get("full_description")
        or format_full_description(title, caption, description)
    )
    event = {
        "title": title,
        "category": details["category"],
        "venue": geo.get("venue") or details["venue"] or "Chennai, Tamil Nadu",
        "area": choose_area(details["area"], geo),
        "date": details["date"],
        "end_date": details["end_date"],
        "price": details["price"],
        "is_free": details["isFree"],
        "prize_pool": (details.get("prize_pool") or "").strip()[:80] or None,
        "description": description,
        "full_description": full_description,
        "schedule": normalize_schedule(details.get("schedule")),
        "booking_link": normalize_link(details["booking_link"]),
        "website_url": normalize_link(details.get("website_url")),
        "contact_phone": normalize_phone(details.get("contact_phone")),
        "instagram": normalize_instagram(details.get("instagram")),
        "lat": geo["lat"],
        "lng": geo["lng"],
    }
    return event, review, geo["precision"]


def handle_post(
    handle: str,
    post: Dict[str, Any],
    *,
    dry_run: bool = False,
    auto_publish: bool = False,
    source_id: Optional[int] = None,
) -> Tuple[str, str]:
    """Process one Instagram post. Returns (outcome, reason) where outcome is added|published|skipped|retry."""
    link = f"https://www.instagram.com/p/{post['shortcode']}/"

    def say(msg: str) -> None:
        print(f"    {link} [{post['format'] or '?'}] {msg}")

    if store.find_submission_by_source_url(link):
        say("skip, post URL already saved")
        return "skipped", "post URL already saved"

    # 1. Caption check: cheap text-only filter
    caption_result = check_caption(post["caption"], post["date"], handle)
    if rules_out(caption_result):
        reason = f"caption ruled out ({caption_result['reason']})"
        say(f"skip, {reason}")
        return "skipped", reason

    # 2. Download poster image and read with VLM + caption context
    resp = httpx.get(post["image_url"], timeout=30, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True)
    resp.raise_for_status()
    data = resp.content
    try:
        info = inspect_poster(data)
    except InvalidPoster as exc:
        reason = f"image unusable ({exc})"
        say(f"skip, {reason}")
        return "skipped", reason

    if store.find_submission_by_hash(info.sha256):
        say("skip, exact poster already on record")
        return "skipped", "exact poster already on record"

    details = extract_poster_details(data, filename=f"ig-{handle}-{post['shortcode']}.jpg", context=post["caption"])
    if details["backend"] == "heuristic":
        say("retry next run: models unavailable")
        return "retry", "models unavailable"

    # 3. Rules: valid future date within horizon, inside Chennai, not a duplicate
    if "date" in details["needs_review"]:
        reason = f"no event date found (caption: {caption_result['announces_event']})"
        say(f"skip, {reason}")
        return "skipped", reason

    now = datetime.now(timezone.utc)
    if is_over(details, now):
        reason = f"already over ({details['date'][:10]})"
        say(f"skip, '{details['title'][:40]}' {reason}")
        return "skipped", reason
    if is_too_far(details, now):
        reason = f"more than 120 days out ({details['date'][:10]})"
        say(f"skip, '{details['title'][:40]}' {reason}")
        return "skipped", reason

    event, review, precision = _build_event_from_details(
        details, caption=post.get("caption") or "", save=not dry_run
    )
    event["instagram"] = event["instagram"] or handle
    qr = apply_qr(event, data)
    review.extend(qr["flags"])
    if qr["pin"]:
        precision = "qr"
        review = [r for r in review if r != "location"]  # the poster gave the exact pin
    # If the post has no registration link (e.g. "DM for details") or only a bare form,
    # point "Know more" directly to the Instagram post itself.
    if not event.get("website_url") and (
        not event.get("booking_link") or is_form_url(event.get("booking_link"))
    ):
        event["website_url"] = link
    if same_url(event.get("website_url"), event.get("booking_link")):
        event["website_url"] = None
    if not in_chennai(event.get("lat"), event.get("lng")):
        reason = f"outside Chennai ({(event['venue'] or event['area'] or '?')[:40]})"
        say(f"skip, {reason}")
        return "skipped", reason

    matches = store.find_duplicates(event, info.fingerprint)
    block = dedupe.blocking_match(matches)
    if block:
        reason = f"already on the map as #{block['id']}"
        say(f"skip, {reason}")
        return "skipped", reason
    if matches:
        review.append("possible duplicate of " + ", ".join(f"#{m['id']}" for m in matches[:3]))
    if caption_result["announces_event"] != "yes":
        review.append("caption didn't clearly announce an event")

    raw = details.get("raw") if isinstance(details.get("raw"), dict) else {}
    confidence = assess(event, precision=precision, duplicates=matches, needs_review=details["needs_review"],
                        weekday=raw.get("weekday"), notes=review, now=now)
    if confidence["level"] == "drop":
        reason = "; ".join(confidence["reasons"])
        say(f"skip, {reason}")
        return "skipped", reason

    confident = not review and confidence["level"] == "high"
    event["status"] = "published" if auto_publish and confident else "review"
    where = event["venue"][:30] or event["area"] or "?"
    summary = f"'{event['title'][:40]}' | {event['category']} | {event['date'][:16]} | {where}"
    verdict = (
        "published"
        if event["status"] == "published"
        else ("review (confident)" if confident else "review: " + ", ".join(review or confidence["reasons"]))
    )
    say(f"{summary} -> {verdict}")
    if dry_run:
        return "retry", f"[dry-run] {summary} -> {verdict}"

    event["image_url"] = store.upload_poster(data, info)
    store.create_event(
        event,
        source="instagram_share",
        source_url=link,
        poster=info,
        extracted_data={
            **raw,
            "source_id": source_id,
            "instagram_post": link,
            "instagram_caption": post["caption"][:2000],
            "qr": qr["codes"],
            "confidence": confidence,
            "pipeline": {"caption_check": caption_result, "confident": confident, "review_reasons": review},
        },
    )
    return ("published" if event["status"] == "published" else "added"), f"{verdict}: {event['title'][:60]}"


def run_instagram_sources(
    sources: List[Dict[str, Any]],
    *,
    limit: int = MAX_POSTERS_PER_RUN,
    dry_run: bool = False,
    force_auto_publish: bool = False,
) -> Dict[str, Any]:
    """Run one or more Instagram source records. Returns {status, found, added, published, skipped, log, error}."""
    if not sources:
        return {
            "status": "done", "found": 0, "added": 0, "published": 0,
            "skipped": 0, "log": [], "error": None,
        }

    items = list(sources)
    random.shuffle(items)
    first_handle = normalize_instagram(items[0]["target"]) or items[0]["target"]

    ok, err = ensure_ready(first_handle)
    if not ok:
        return {
            "status": "failed", "found": 0, "added": 0, "published": 0,
            "skipped": 0, "log": [], "error": err,
        }

    seen = load_seen()
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    budget = limit
    counts = {"found": 0, "added": 0, "published": 0, "skipped": 0}
    log: List[Dict[str, Any]] = []

    print(f"[Instagram] Checking {len(items)} account(s){' (dry run)' if dry_run else ''}")

    try:
        for idx, src in enumerate(items):
            if budget <= 0:
                print("[Instagram] Reached this run's post cap; remaining accounts wait for next time.")
                break
            if idx:
                pause(20, 60)

            handle = normalize_instagram(src["target"]) or src["target"]
            source_id = src.get("id")
            auto_pub = bool(force_auto_publish or src.get("auto_publish"))
            history = seen.get(handle, [])

            try:
                posts = new_posts(fetch_posts(handle), set(history), cutoff)
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                reason = f"couldn't read @{handle}: {str(exc)[:140]}"
                print(f"  {reason}, skipping")
                log.append({"url": f"https://www.instagram.com/{handle}/", "outcome": "skipped", "reason": reason})
                continue

            print(f"  @{handle}: {len(posts)} new post(s) among the latest {LATEST_POSTS}")
            for post in posts[:budget]:
                pause(4, 12)
                counts["found"] += 1
                link = f"https://www.instagram.com/p/{post['shortcode']}/"
                try:
                    outcome, reason = handle_post(
                        handle, post, dry_run=dry_run, auto_publish=auto_pub, source_id=source_id
                    )
                except Exception as exc:
                    # Not marked as seen, so a passing failure is tried again next run.
                    outcome, reason = "retry", f"error ({type(exc).__name__}: {str(exc)[:100]})"
                    print(f"    {link} retry next run: {reason}")

                budget -= 1
                if outcome in ("added", "published", "skipped"):
                    counts[outcome] += 1
                log.append({"url": link, "outcome": outcome, "reason": reason})

                if outcome != "retry":
                    history.append(post["shortcode"])
                    if not dry_run and source_id is not None:
                        store.mark_url_seen(link, source_id, outcome, reason)

            seen[handle] = history[-SEEN_KEPT:]
            save_seen(seen)
            if not dry_run and source_id is not None:
                store.touch_source_last_run(source_id)

        return {"status": "done", **counts, "log": log, "error": None}
    except InstagramPushback as exc:
        save_seen(seen)
        msg = str(exc)
        log.append({"url": "https://www.instagram.com/", "outcome": "blocked", "reason": msg})
        return {"status": "blocked", **counts, "log": log, "error": msg}
