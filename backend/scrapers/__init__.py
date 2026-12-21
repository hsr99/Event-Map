"""Shared rules and helpers for Gathr scrapers (websites & Instagram)."""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

CHENNAI_TZ = timezone(timedelta(hours=5, minutes=30))

# Rough bounding box around Greater Chennai and suburbs
# (Mahabalipuram to Ponneri, Sriperumbudur to the coast).
CHENNAI_BOX = {"lat": (12.55, 13.45), "lng": (79.80, 80.40)}

MAX_HORIZON_DAYS = 120


def in_chennai(lat: Optional[float], lng: Optional[float]) -> bool:
    """True when coordinates are inside Greater Chennai (or unknown, left for review)."""
    if lat is None or lng is None:
        return True
    return (
        CHENNAI_BOX["lat"][0] <= lat <= CHENNAI_BOX["lat"][1]
        and CHENNAI_BOX["lng"][0] <= lng <= CHENNAI_BOX["lng"][1]
    )


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CHENNAI_TZ)
    return dt


def is_over(event: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    now = now or datetime.now(timezone.utc)
    end = parse_iso(event.get("end_date")) or parse_iso(event.get("date"))
    if end is None:
        return False
    return end + timedelta(hours=6) < now


def is_too_far(event: Dict[str, Any], now: Optional[datetime] = None, max_days: int = MAX_HORIZON_DAYS) -> bool:
    now = now or datetime.now(timezone.utc)
    start = parse_iso(event.get("date"))
    if start is None:
        return False
    return start > now + timedelta(days=max_days)
