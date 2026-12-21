"""
backend/scrapers/jsonld.py - Extract schema.org Event data and links from HTML pages.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.contacts import normalize_link
from backend.scrapers import CHENNAI_TZ

IST_OFFSET = "+05:30"


def _first(value: Any) -> Any:
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _clean_text(value: Any, limit: int = 2000) -> str:
    if not value:
        return ""
    if isinstance(value, list):
        value = " ".join(str(v) for v in value if v)
    text = BeautifulSoup(str(value), "html.parser").get_text(" ")
    # Fix missing spaces where sites concatenate paragraphs without whitespace (e.g. "INNOVATE!The")
    text = re.sub(r"([.!?])([A-Z])", r"\1 \2", text)
    # Remove em/en dashes and noisy bullet dividers
    text = text.replace("\u2014", " - ").replace("\u2013", " - ").replace("\u2022", ",")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_ist_iso(value: Any) -> Optional[str]:
    """Convert an ISO date or datetime string into an ISO-8601 IST string."""
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    # Date-only: YYYY-MM-DD -> default 18:00 IST
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            d = date.fromisoformat(text)
            return f"{d.isoformat()}T18:00:00{IST_OFFSET}"
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CHENNAI_TZ)
    return dt.astimezone(CHENNAI_TZ).replace(microsecond=0).isoformat()


def _parse_offer(offer: Any) -> Tuple[int, Optional[str], bool]:
    """Return (lowest_price_int, currency_code_or_none, price_was_explicit)."""
    offers = offer if isinstance(offer, list) else ([offer] if isinstance(offer, dict) else [])
    if not offers:
        return 0, None, False
    prices: List[int] = []
    currency: Optional[str] = None
    for item in offers:
        if not isinstance(item, dict):
            continue
        cur = item.get("priceCurrency")
        if cur and not currency:
            currency = str(cur).strip().upper()
        raw_price = item.get("price")
        if raw_price is None:
            raw_price = item.get("lowPrice")
        if raw_price is None or str(raw_price).strip() == "":
            continue
        if "free" in str(raw_price).lower():
            prices.append(0)
            continue
        try:
            val = int(round(float(str(raw_price).replace(",", "").strip())))
            if val >= 0:
                prices.append(val)
        except ValueError:
            continue
    if not prices:
        return 0, currency, False
    return min(prices), currency, True


def _first_image(value: Any, base_url: str = "") -> Optional[str]:
    item = _first(value)
    if isinstance(item, dict):
        item = item.get("url") or item.get("contentUrl")
    if isinstance(item, str) and item.strip():
        return urljoin(base_url, item.strip()) if base_url else item.strip()
    return None


def _organizer_name(value: Any) -> str:
    item = _first(value)
    if isinstance(item, dict):
        return _clean_text(item.get("name"), 120)
    if isinstance(item, str):
        return _clean_text(item, 120)
    return ""


def _iter_jsonld_blocks(html: str):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        raw = tag.string or tag.get_text() or ""
        if not raw.strip():
            continue
        try:
            yield json.loads(raw)
        except json.JSONDecodeError:
            continue


def _is_event_type(kind: Any) -> bool:
    kinds = kind if isinstance(kind, list) else [kind]
    return any(isinstance(k, str) and k.endswith("Event") for k in kinds)


def extract_jsonld_events(html: str) -> List[Dict[str, Any]]:
    """Pull all schema.org Event (and subtype like MusicEvent) objects from HTML."""
    events: List[Dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            if _is_event_type(node.get("@type")):
                events.append(node)
            for value in node.values():
                if isinstance(value, (list, dict)):
                    walk(value)

    for block in _iter_jsonld_blocks(html):
        walk(block)
    return events


def extract_jsonld_links(html: str, base_url: str) -> List[str]:
    """Collect event URLs referenced in JSON-LD Event nodes or ItemList entries."""
    links: List[str] = []
    seen = set()

    def add(url: Any) -> None:
        if not isinstance(url, str) or not url.strip():
            return
        full = urljoin(base_url, url.strip())
        if full.startswith(("http://", "https://")) and full not in seen:
            seen.add(full)
            links.append(full)

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if _is_event_type(kind):
                add(node.get("url"))
            if "ItemList" in kinds:
                for elem in node.get("itemListElement") or []:
                    if isinstance(elem, str):
                        add(elem)
                    elif isinstance(elem, dict):
                        add(elem.get("url"))
                        item = elem.get("item")
                        if isinstance(item, dict):
                            add(item.get("url"))
                        elif isinstance(item, str):
                            add(item)
            for value in node.values():
                if isinstance(value, (list, dict)):
                    walk(value)

    for block in _iter_jsonld_blocks(html):
        walk(block)
    return links


def jsonld_to_event(node: Dict[str, Any], page_url: str) -> Dict[str, Any]:
    """Map one schema.org Event JSON-LD node onto our event fields + flags."""
    flags: List[str] = []

    status = str(node.get("eventStatus") or "")
    if "EventCancelled" in status:
        flags.append("cancelled")
    elif "EventPostponed" in status:
        flags.append("postponed")

    mode = str(node.get("eventAttendanceMode") or "")
    if "OnlineEventAttendanceMode" in mode and "Mixed" not in mode:
        flags.append("online_only")

    loc = _first(node.get("location"))
    if isinstance(loc, str):
        loc = {"name": loc}
    elif not isinstance(loc, dict):
        loc = {}

    if str(loc.get("@type") or "") == "VirtualLocation":
        flags.append("online_only")

    raw_addr = loc.get("address")
    addr = raw_addr if isinstance(raw_addr, dict) else {"streetAddress": raw_addr}
    geo = loc.get("geo") if isinstance(loc.get("geo"), dict) else {}

    venue_parts = [
        _clean_text(loc.get("name"), 140),
        _clean_text(addr.get("streetAddress"), 160),
    ]
    venue = ", ".join(p for p in dict.fromkeys(venue_parts) if p)[:200]
    area = _clean_text(addr.get("addressLocality"), 100)

    price, currency, price_known = _parse_offer(node.get("offers"))
    if not price_known:
        flags.append("price_unknown")
    elif price > 0 and currency and currency != "INR":
        flags.append("non_inr_price")

    title = _clean_text(node.get("name"), 200)
    date_iso = to_ist_iso(node.get("startDate"))
    end_iso = to_ist_iso(node.get("endDate"))
    booking = normalize_link(node.get("url") or page_url) or page_url

    return {
        "title": title,
        "date": date_iso,
        "end_date": end_iso,
        "venue": venue,
        "area": area,
        "lat": _to_float(geo.get("latitude")),
        "lng": _to_float(geo.get("longitude")),
        "price": price,
        "is_free": price == 0 if price_known else False,
        "price_known": price_known,
        "description": _clean_text(node.get("description"), 2000),
        "booking_link": booking,
        "image": _first_image(node.get("image"), base_url=page_url),
        "organizer": _organizer_name(node.get("organizer")),
        "flags": flags,
    }
