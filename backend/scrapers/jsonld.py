"""
backend/scrapers/jsonld.py - Extract schema.org Event data and links from HTML pages.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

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


_BOOKING_TEXT = re.compile(
    r"\b(register|book\s*now|book\s*tickets?|buy\s*tickets?|get\s*tickets?|apply\s*now|rsvp|registration\s*link)\b",
    re.IGNORECASE,
)
_WEBSITE_TEXT = re.compile(
    r"\b(official\s*website|event\s*website|visit\s*website|college\s*website|website|know\s*more|more\s*info|event\s*page)\b",
    re.IGNORECASE,
)
_FORM_HOST_HINTS = (
    "forms.gle",
    "forms.office.com",
    "typeform.com",
    "jotform.com",
    "tally.so",
    "surveymonkey.com",
    "fillout.com",
    "airtable.com",
)
_SHARE_HOSTS = (
    "facebook.com", "fb.com", "twitter.com", "x.com", "linkedin.com",
    "wa.me", "api.whatsapp.com", "whatsapp.com", "t.me", "telegram.me",
    "pinterest.com", "reddit.com", "mailto:", "play.google.com", "apps.apple.com",
)

_PRIZE_AFTER = re.compile(
    r"(?:total\s+)?(?:cash\s+)?(?:pri[zc]e\s*pool|pri[zc]es?\s*(?:worth|up\s*to|money)?|cash\s*pri[zc]e)"
    r"[^0-9₹a-zA-Z]{0,16}(?:of\s+|worth\s+|up\s*to\s+)?(?:₹|rs\.?|inr)\s*([1-9][\d,]*(?:\.\d+)?\s*(?:k|l|lakh|lakhs|cr)?)\b",
    re.IGNORECASE,
)
_PRIZE_BEFORE = re.compile(
    r"(?:₹|rs\.?|inr)\s*([1-9][\d,]*(?:\.\d+)?\s*(?:k|l|lakh|lakhs)?)\s*(?:worth\s+)?(?:cash\s+)?(?:pri[zc]e\s*pool|cash\s*pri[zc]e|in\s+pri[zc]es)",
    re.IGNORECASE,
)
_PRIZE_RUPEE_WORD = re.compile(
    r"\b([1-9][\d,]{2,6})\s*rupees?\s+(?:total\s+)?(?:cash\s+)?pri[zc]e\s*pool\b",
    re.IGNORECASE,
)


def same_site(url_a: str, url_b: str) -> bool:
    ha = urlsplit(url_a).netloc.lower().removeprefix("www.")
    hb = urlsplit(url_b).netloc.lower().removeprefix("www.")
    return bool(ha and hb and ha == hb)


def same_url(url_a: Optional[str], url_b: Optional[str]) -> bool:
    if not url_a or not url_b:
        return False
    return url_a.strip().rstrip("/").lower() == url_b.strip().rstrip("/").lower()


def is_form_url(url: Optional[str]) -> bool:
    if not url:
        return False
    low = url.lower()
    parts = urlsplit(low)
    host = parts.netloc.removeprefix("www.")
    if host == "docs.google.com" and "/forms" in parts.path:
        return True
    if host.startswith("forms.zoho."):
        return True
    return any(host == h or host.endswith("." + h) for h in _FORM_HOST_HINTS)


def _is_share_or_social_junk(url: str) -> bool:
    low = url.lower()
    host = urlsplit(low).netloc.removeprefix("www.")
    if any(host == h or host.endswith("." + h) for h in _SHARE_HOSTS if ":" not in h):
        return True
    return any(tok in low for tok in ("/sharer", "/intent/", "share?url=", "whatsapp.com/send"))


def find_event_links(
    soup: Optional[BeautifulSoup],
    page_url: str,
    node: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str]]:
    """Return (booking_link, website_url) preferring direct organiser links over an aggregator URL.

    When booking_link points to a bare registration form (e.g. forms.gle) and no separate
    official website is linked on the page, website_url falls back to page_url so visitors
    still have a 'Know more' destination with full event details.
    """
    booking_link: Optional[str] = None
    website_url: Optional[str] = None

    # 1. Check JSON-LD offers.url if it points off-site
    offers = node.get("offers")
    offer_list = offers if isinstance(offers, list) else ([offers] if isinstance(offers, dict) else [])
    for offer in offer_list:
        if not isinstance(offer, dict):
            continue
        candidate = normalize_link(offer.get("url"))
        if candidate and not same_site(candidate, page_url) and not _is_share_or_social_junk(candidate):
            booking_link = candidate
            break

    # 2. Scan page anchors for registration vs official website links
    if soup is not None:
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            label = " ".join(
                filter(None, [a.get_text(" ", strip=True), a.get("aria-label") or "", a.get("title") or ""])
            )
            if not label:
                continue
            is_booking = bool(_BOOKING_TEXT.search(label))
            is_website = bool(_WEBSITE_TEXT.search(label))
            if not is_booking and not is_website:
                continue
            candidate = normalize_link(urljoin(page_url, href))
            if not candidate or same_site(candidate, page_url) or _is_share_or_social_junk(candidate):
                continue
            if is_booking and not booking_link:
                booking_link = candidate
            if is_website and not website_url and not is_form_url(candidate):
                website_url = candidate
            if booking_link and website_url:
                break

    # If the page only exposed an official website link, use it as the primary booking link.
    if not booking_link and website_url:
        booking_link, website_url = website_url, None

    # If booking goes straight to a bare form and we didn't find a standalone official site,
    # keep the event's source page as 'Know more'.
    if booking_link and is_form_url(booking_link) and not website_url:
        fallback = normalize_link(page_url)
        if fallback and not is_form_url(fallback):
            website_url = fallback

    if same_url(website_url, booking_link):
        website_url = None

    return booking_link, website_url


def _format_rupee_token(raw: str) -> str:
    tok = re.sub(r"\s+", "", raw.strip())
    low = tok.lower()
    if low.endswith(("k", "l", "lakh", "lakhs", "cr")):
        return f"₹{tok}"
    digits = tok.replace(",", "")
    if digits.isdigit():
        return f"₹{int(digits):,}"
    return f"₹{tok}"


def infer_prize_pool(text: str) -> Optional[str]:
    """Best-effort prize pool extraction from page text (zero AI cost)."""
    if not text:
        return None
    for rx in (_PRIZE_AFTER, _PRIZE_BEFORE, _PRIZE_RUPEE_WORD):
        m = rx.search(text)
        if m:
            return _format_rupee_token(m.group(1))[:80]
    return None
