"""
backend/confidence.py - How far an imported event can be trusted.

Pass/unclear/fail checks rather than one number, so a weak date or place can't
be averaged away. Levels: "high" (every check passes), "check" (someone should
look) and "drop" (clearly past or in another city).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from backend.geocoder import find_neighbourhood, normalize
from backend.scrapers import is_over, parse_iso

EXACT_PINS = ("venue", "saved", "lookup", "qr", "jsonld", "manual")
_OTHER_CITIES = re.compile(
    r"\b(bangalore|bengaluru|hyderabad|mumbai|delhi|pune|kolkata|coimbatore|madurai|trichy|"
    r"tiruchirappalli|salem|kochi|pondicherry|puducherry|vellore|mysuru|mysore|goa)\b"
    r"(?!\s+(?:main\s+road|high\s+road|road|highway|salai))"
)

Check = Tuple[str, str]  # (status, reason)
PASS: Check = ("pass", "")


def _chennai(venue: str, area: str, precision: str) -> Check:
    text = normalize(f"{venue}, {area}")
    city = _OTHER_CITIES.search(text)
    if city:
        # Only certain when it's the city part of the address: "Delhi Public School" isn't in Delhi.
        last = normalize(venue).split(",")[-1]
        certain = "chennai" not in text and (_OTHER_CITIES.search(last) or _OTHER_CITIES.search(normalize(area)))
        return ("fail" if certain else "unclear"), f"mentions {city.group(1).title()}"
    if precision == "city":
        return "unclear", "place not found, so we can't tell it's in Chennai"
    if precision == "road":
        return "unclear", "only a long road is named, which leaves the city"
    return PASS


def _date(event: Dict[str, Any], unread: bool, weekday: Optional[str], now: Optional[datetime]) -> Check:
    start = parse_iso(event.get("date"))
    if start is None or unread:
        return "unclear", "date not read"
    if is_over(event, now):
        return "fail", "already over"
    printed = (weekday or "").strip().lower()[:3]
    if printed in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") and printed != start.strftime("%a").lower():
        return "unclear", f"poster says {weekday.strip()}, but {start:%d %b} is a {start:%A}"
    return PASS


def _venue(venue: str) -> Check:
    name = normalize(venue.split(",")[0])
    if not name or name == "chennai":
        return "unclear", "no venue"
    hood = find_neighbourhood(name)
    if hood and normalize(hood) == name:
        return "unclear", "only a neighbourhood, no venue"
    return PASS


def _area(venue: str, area: str, precision: str) -> Check:
    if not area or area == "Chennai":
        return "unclear", "no neighbourhood"
    named = find_neighbourhood(venue)
    if named and normalize(named) != normalize(area):
        return "unclear", f"address says {named}, area says {area}"
    if precision not in EXACT_PINS:
        return "unclear", "map pin is approximate"
    return PASS


def assess(
    event: Dict[str, Any],
    *,
    precision: str,
    duplicates: Iterable[Dict[str, Any]] = (),
    needs_review: Iterable[str] = (),
    weekday: Optional[str] = None,
    notes: Iterable[str] = (),
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """{'level', 'reasons', 'notes'}. `notes` are other flags, shown alongside."""
    venue, area = event.get("venue") or "", event.get("area") or ""
    copies = [f"#{m['id']}" for m in duplicates][:3]
    checks = {
        "Chennai": _chennai(venue, area, precision),
        "Date": _date(event, "date" in set(needs_review), weekday, now),
        "Venue": _venue(venue),
        "Area": _area(venue, area, precision),
        "Duplicate": ("unclear", "looks like " + ", ".join(copies)) if copies else PASS,
    }
    statuses = [status for status, _ in checks.values()]
    level = "drop" if "fail" in statuses else "check" if "unclear" in statuses else "high"
    reasons: List[str] = [f"{name}: {reason}" for name, (status, reason) in checks.items() if status != "pass"]
    return {"level": level, "reasons": reasons, "notes": list(dict.fromkeys(notes))}
