"""
backend/qr.py - Read QR codes on a poster and decide what each link is good for.

A working web link becomes the booking link. A Google Maps code gives the map
pin. Payment and WhatsApp codes never replace a link; they're flagged for review.
Posters come from strangers, so links are only opened on public addresses.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from io import BytesIO
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from PIL import Image

from backend.contacts import normalize_link

MAX_REDIRECTS = 5
_COORDS = (
    re.compile(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)"),  # the place itself
    re.compile(r"[?&](?:q|query|ll|destination)=(?:loc:)?(-?\d+\.\d+)\s*,\s*\+?(-?\d+\.\d+)"),
    re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)"),  # where the map was looking
)


def decode_qr(data: bytes) -> List[str]:
    """The text of every QR code in the image; [] if there are none."""
    try:
        import zxingcpp

        with Image.open(BytesIO(data)) as img:
            found = zxingcpp.read_barcodes(img.convert("RGB"), formats=zxingcpp.BarcodeFormat.QRCode)
    except Exception as exc:  # an unreadable code must never stop a scrape
        print(f"[qr] Couldn't read the image: {type(exc).__name__}: {exc}")
        return []
    return list(dict.fromkeys(r.text.strip() for r in found if r.text.strip()))


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _is_maps(url: str) -> bool:
    host, path = _host(url), urlsplit(url).path
    return (
        host in ("maps.app.goo.gl", "g.page")
        or host.startswith("maps.google.")
        or (host == "goo.gl" and path.startswith("/maps"))
        or (re.fullmatch(r"google\.[a-z.]+", host) is not None and path.startswith("/maps"))
    )


def classify(text: str) -> Tuple[str, Optional[str]]:
    """(kind, link): kind is upi, whatsapp, instagram, maps, web or other."""
    low = text.lower()
    if low.startswith("upi:"):
        return "upi", None
    link = normalize_link(text)
    if not link:
        return "other", None
    host = _host(link)
    if low.startswith("whatsapp:") or host in ("wa.me", "whatsapp.com", "api.whatsapp.com", "chat.whatsapp.com"):
        return "whatsapp", link
    if host == "instagram.com":
        return "instagram", link
    return ("maps" if _is_maps(link) else "web"), link


def _is_public(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        if parts.port not in (None, 80, 443):
            return False
        addresses = socket.getaddrinfo(parts.hostname, None)
        return all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in addresses)
    except (OSError, ValueError):
        return False


def open_link(url: str) -> Tuple[bool, str]:
    """(loads, final_url). Redirects are followed one at a time so each is checked."""
    try:
        with httpx.Client(timeout=10, headers={"User-Agent": "Mozilla/5.0"}) as client:
            for _ in range(MAX_REDIRECTS + 1):
                if not _is_public(url):
                    return False, url
                with client.stream("GET", url) as resp:  # headers only; the body isn't needed
                    if resp.is_redirect and resp.headers.get("location"):
                        url = urljoin(url, resp.headers["location"])
                        continue
                    return resp.status_code < 400, url
    except (httpx.HTTPError, ValueError):
        pass
    return False, url


def maps_coords(url: str) -> Optional[Tuple[float, float]]:
    text = unquote(url)
    for pattern in _COORDS:
        found = pattern.search(text)
        if found:
            return float(found.group(1)), float(found.group(2))
    return None


def read_poster_qr(data: bytes, opener: Callable[[str], Tuple[bool, str]] = open_link) -> Dict[str, Any]:
    """{'booking_link', 'pin': (lat, lng), 'flags': [...], 'codes': [...]} from a poster."""
    result: Dict[str, Any] = {"booking_link": None, "pin": None, "flags": [], "codes": []}
    web_links: List[str] = []
    for text in decode_qr(data):
        kind, link = classify(text)
        result["codes"].append({"kind": kind, "text": text[:500]})
        if kind == "upi":
            result["flags"].append("QR is a payment code")
        elif kind == "whatsapp":
            result["flags"].append("QR opens WhatsApp")
        elif kind == "maps":
            pin = maps_coords(link) or maps_coords(opener(link)[1])
            result["pin"] = result["pin"] or pin
        elif kind == "web":
            loads, final = opener(link)
            if not loads:
                result["flags"].append("QR link didn't load")
            elif _is_maps(final):  # a short link that turns out to be a map
                result["pin"] = result["pin"] or maps_coords(final)
            else:
                web_links.append(link)
    if len(set(web_links)) == 1:
        result["booking_link"] = web_links[0]
    elif web_links:
        result["flags"].append("QR codes point to different links")
    result["flags"] = list(dict.fromkeys(result["flags"]))
    return result


def apply_qr(event: Dict[str, Any], data: Optional[bytes]) -> Dict[str, Any]:
    """Update `event` from the poster's QR codes; returns what was found."""
    if not data:
        return {"booking_link": None, "pin": None, "flags": [], "codes": []}
    found = read_poster_qr(data)
    if found["booking_link"]:
        event["booking_link"] = found["booking_link"][:500]
    if found["pin"]:
        from backend.scrapers import in_chennai

        if in_chennai(*found["pin"]):
            event["lat"], event["lng"] = found["pin"]
        else:
            found["flags"].append("QR map pin is outside Chennai")
    return found
