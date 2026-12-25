"""
backend/scrapers/chennaievent.py - Zero-AI Carnatic calendar parser for chennaievent.com.

Parses `.card.event-card` blocks from chennaievent.com (year-round Chennai classical
music, dance, and discourse calendar). Groups multiple concerts at the same venue on
the same date into one clean venue event with a `schedule[]` Programme array, while
keeping single concerts at a venue as crisp standalone listings.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.classify import clean_description, normalize_schedule
from backend.contacts import normalize_link
from backend.scrapers import CHENNAI_TZ

IST_OFFSET = "+05:30"


def _to_24h(text: str) -> str:
    m = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)", text or "", re.I)
    if not m:
        return ""
    h, mins, ampm = int(m.group(1)), m.group(2), m.group(3).upper()
    if ampm == "PM" and h != 12:
        h += 12
    elif ampm == "AM" and h == 12:
        h = 0
    return f"{h:02d}:{mins}"


def _detect_page_date(soup: BeautifulSoup, now: datetime) -> str:
    """Detect the active listing date on chennaievent.com, falling back to today in IST."""
    for inp in soup.find_all("input"):
        val = (inp.get("value") or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", val):
            return val
    # Look for a date string like "23 Dec 2026" or "23-12-2026" in headings
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "span", "div"], limit=80):
        txt = tag.get_text(" ", strip=True)
        if len(txt) > 60:
            continue
        m = re.search(r"\b(\d{1,2})[-/\s]+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[-/\s]+(20\d{2})\b", txt, re.I)
        if m:
            try:
                dt = datetime.strptime(f"{m.group(1)} {m.group(2)[:3]} {m.group(3)}", "%d %b %Y")
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                pass
    return now.astimezone(CHENNAI_TZ).strftime("%Y-%m-%d")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or "venue"


def extract_chennaievent_listings(
    html: str,
    page_url: str = "https://www.chennaievent.com/",
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Parse chennaievent.com homepage cards into Gathr event dicts."""
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div.card.event-card")
    if not cards:
        return []

    now_ist = (now or datetime.now(CHENNAI_TZ)).astimezone(CHENNAI_TZ)
    page_date = _detect_page_date(soup, now_ist)

    parsed_cards: List[Dict[str, Any]] = []
    for card in cards:
        a = card.find("a", href=True)
        detail_url = normalize_link(urljoin(page_url, a["href"].strip())) if a else None
        img = card.find("img", src=True)
        image_url = urljoin(page_url, img["src"].strip()) if img and img.get("src") else None

        body = card.select_one("div.card-body") or card
        ps = [clean_description(p.get_text(" ", strip=True)) for p in body.find_all("p")]
        ps = [p for p in ps if p]
        if len(ps) < 3:
            continue

        artist = ps[0][:160]
        role = ps[1][:60]
        venue = ps[2][:180]
        time_text = next((p for p in ps[3:] if "@" in p or re.search(r"\d:\d{2}", p)), "")
        time_24 = _to_24h(time_text)
        if not time_24 and card.get("data-hour") and str(card["data-hour"]).isdigit():
            h = int(card["data-hour"])
            if 0 <= h < 24:
                time_24 = f"{h:02d}:00"

        spans = [clean_description(sp.get_text(" ", strip=True)) for sp in body.find_all("span")]
        spans = [s for s in spans if s]
        area = spans[0][:80] if spans else ""
        price_badge = spans[-1].lower() if len(spans) >= 2 else ""
        is_free = "free" in price_badge or not any(k in price_badge for k in ("ticket", "paid", "rs", "₹"))

        parsed_cards.append({
            "date": page_date,
            "time": time_24 or "18:00",
            "artist": artist,
            "role": role,
            "venue": venue,
            "area": area,
            "is_free": is_free,
            "detail_url": detail_url,
            "image_url": image_url,
        })

    # Group by (date, venue_lower) so multi-concert Sabha days become 1 clean schedule card
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for item in parsed_cards:
        groups[(item["date"], item["venue"].lower())].append(item)

    events_out: List[Dict[str, Any]] = []
    for (ymd, _), items in groups.items():
        items.sort(key=lambda x: x["time"])
        first = items[0]
        last = items[-1]
        venue = first["venue"]
        area = first["area"]
        start_iso = f"{ymd}T{first['time']}:00{IST_OFFSET}"
        end_iso = f"{ymd}T{last['time']}:00{IST_OFFSET}" if len(items) > 1 and last["time"] > first["time"] else None
        all_free = all(it["is_free"] for it in items)

        if len(items) == 1:
            it = items[0]
            title = f"{it['artist']} ({it['role']})" if it["role"] else it["artist"]
            description = f"{it['role'] or 'Classical'} performance by {it['artist']} at {venue}."
            events_out.append({
                "source_url": it["detail_url"] or f"{page_url.rstrip('/')}/#ce-{ymd}-{_slug(it['artist'])}",
                "title": title[:200],
                "category": "concerts",
                "venue": venue,
                "area": area,
                "date": start_iso,
                "end_date": None,
                "price": 0,
                "is_free": it["is_free"],
                "description": description[:300],
                "full_description": None,
                "schedule": None,
                "booking_link": None,
                "website_url": it["detail_url"] or page_url,
                "image_url": it["image_url"],
            })
        else:
            schedule = normalize_schedule([
                {
                    "date": ymd,
                    "time": it["time"],
                    "artist": it["artist"],
                    "role": it["role"],
                    "is_free": it["is_free"],
                    "booking_link": it["detail_url"],
                }
                for it in items
            ])
            artists_preview = ", ".join(it["artist"] for it in items[:3])
            title = f"Carnatic Concerts at {venue}"[:200]
            description = (
                f"{len(items)} classical performances at {venue}, featuring {artists_preview}."
            )[:300]
            events_out.append({
                "source_url": f"{page_url.rstrip('/')}/#ce-{ymd}-{_slug(venue)}",
                "title": title,
                "category": "concerts",
                "venue": venue,
                "area": area,
                "date": start_iso,
                "end_date": end_iso,
                "price": 0,
                "is_free": all_free,
                "description": description,
                "full_description": None,
                "schedule": schedule,
                "booking_link": None,
                "website_url": first["detail_url"] or page_url,
                "image_url": first["image_url"],
            })

    return events_out
