"""
backend/places.py - Put a venue on the map as exactly as we can.

Order: a venue on the built-in list -> a venue we've saved before -> an
OpenStreetMap lookup -> the local Overture Maps file (lookups are saved, so each
place is searched once) -> the neighbourhood centre.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, Optional

import httpx

from backend import overture, store
from backend.geocoder import find_neighbourhood, normalize, resolve_venue_coordinates, road_name
from backend.scrapers import in_chennai
from backend.scrapers.http import build_user_agent

SEARCH_URL = "https://nominatim.openstreetmap.org/search"
MAX_KM_FROM_AREA = 4.0  # further than this from the named neighbourhood is another branch
SAME_SPOT_KM = 0.5
_GENERIC = {"the", "hall", "auditorium", "chennai", "cafe", "studio", "club", "centre", "center", "and", "of"}
_last_request = 0.0


def _venue_name(venue: Optional[str]) -> Optional[str]:
    """The place's own name (first part of the address), if it is a real name."""
    # Listing sites write "ITC Grand Chola: Chennai, ..."; the name stops at the colon.
    name = (venue or "").split(",")[0].split(":")[0].strip()
    if len(name) < 3 or road_name(name) or normalize(name) == "chennai":
        return None
    hood = find_neighbourhood(name)
    return None if hood and normalize(hood) == normalize(name) else name


def _words(name: str) -> set:
    """The words that identify a place, ignoring punctuation and filler."""
    return set(re.findall(r"\w+", normalize(name))) - _GENERIC


def _km(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    x = (b_lng - a_lng) * math.cos(math.radians((a_lat + b_lat) / 2))
    return 111.2 * math.hypot(x, b_lat - a_lat)


def _saved_pin(venue: str, area: str) -> Optional[Dict[str, Any]]:
    wanted, hood = normalize(_venue_name(venue) or ""), find_neighbourhood(f"{venue}, {area}")
    if not wanted:
        return None
    for row in store.list_saved_pins():
        if normalize(_venue_name(row["name"]) or "") != wanted:
            continue
        if hood and find_neighbourhood(row.get("area") or "") not in (None, hood):
            continue  # same name, another branch
        return row
    return None


def _search(venue: str, area: str) -> Optional[Dict[str, Any]]:
    global _last_request
    name = _venue_name(venue)
    words = _words(name or "")
    if not words:
        return None
    hood = find_neighbourhood(f"{venue}, {area}")
    time.sleep(max(0.0, 1.1 - (time.monotonic() - _last_request)))  # their limit: 1 a second
    _last_request = time.monotonic()
    response = httpx.get(
        SEARCH_URL,
        params={"q": ", ".join(p for p in (name, hood, "Chennai") if p), "format": "jsonv2",
                "limit": 5, "viewbox": "79.8,13.45,80.4,12.55", "bounded": 1},
        headers={"User-Agent": build_user_agent()},
        timeout=10,
    )
    response.raise_for_status()
    near = resolve_venue_coordinates("", hood) if hood else None
    for hit in response.json():
        if hit.get("category") in ("highway", "boundary", "place"):
            continue  # a road or neighbourhood, not the venue
        if not words <= set(re.findall(r"\w+", normalize(hit.get("name") or ""))):
            continue
        lat, lng = float(hit["lat"]), float(hit["lon"])
        if not in_chennai(lat, lng) or (near and _km(near["lat"], near["lng"], lat, lng) > MAX_KM_FROM_AREA):
            continue
        return {"lat": lat, "lng": lng, "area": hood or find_neighbourhood(hit.get("display_name") or "")}
    return None


def _search_overture(venue: str, area: str) -> Optional[Dict[str, Any]]:
    name = _venue_name(venue)
    if not name:
        return None
    hood = find_neighbourhood(f"{venue}, {area}")
    near = resolve_venue_coordinates("", hood) if hood else None
    spots = [(lat, lng) for _, lat, lng in overture.find_places(name)
             if in_chennai(lat, lng) and not (near and _km(near["lat"], near["lng"], lat, lng) > MAX_KM_FROM_AREA)]
    # Two branches in different places: we can't tell which, so don't guess.
    if not spots or any(_km(*spots[0], *other) > SAME_SPOT_KM for other in spots[1:]):
        return None
    return {"lat": spots[0][0], "lng": spots[0][1], "area": hood}


def remember_venue(venue: Optional[str], area: Optional[str], lat: float, lng: float,
                   *, verified: bool = False) -> None:
    name, area = _venue_name(venue), (area or "").strip()
    if not name or not area:
        return
    try:
        store.upsert_venues([{"name": f"{name}, {area}"[:200], "area": area, "address": venue,
                              "lat": lat, "lng": lng, "is_verified": verified}])
    except Exception as exc:  # remembering is a bonus; never fail the caller
        print(f"[places] Couldn't save venue {name}: {type(exc).__name__}")


def pin_venue(venue: str, area: str = "", *, lookup: bool = True, save: bool = True) -> Dict[str, Any]:
    """Like resolve_venue_coordinates, but precision can also be "saved" or "lookup"."""
    geo = resolve_venue_coordinates(venue, area)
    if geo["precision"] == "venue" or not lookup or not _venue_name(venue):
        return geo
    try:
        row = _saved_pin(venue, area or "")
        if row:
            return {**geo, "lat": row["lat"], "lng": row["lng"], "area": row.get("area") or geo["area"],
                    "precision": "saved"}
    except Exception as exc:
        print(f"[places] Saved venues unavailable: {type(exc).__name__}")
    hit = None
    for search in (_search, _search_overture):
        try:
            hit = search(venue, area or "")
        except Exception as exc:
            print(f"[places] Map lookup failed: {type(exc).__name__}")
        if hit:
            break
    if not hit:
        return geo
    found = {**geo, "lat": hit["lat"], "lng": hit["lng"], "area": hit["area"] or geo["area"],
             "precision": "lookup"}
    if save:
        remember_venue(venue, found["area"], hit["lat"], hit["lng"])
    return found
