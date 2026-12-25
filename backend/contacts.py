"""
backend/contacts.py - Clean up organiser contact details read off posters or typed in.

Each function returns a tidy value, or None when the input isn't usable.
"""
import re
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

_INSTAGRAM_HANDLE = re.compile(r"^[A-Za-z0-9._]{1,30}$")
_DOMAIN_LIKE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", re.IGNORECASE)
_TRACKING_PARAMS = frozenset({
    "ref", "ref_src", "ref_url", "referrer", "referral",
    "fbclid", "gclid", "gbraid", "wbraid", "dclid", "msclkid",
    "igshid", "igsh", "mc_cid", "mc_eid", "_ga", "_gl",
    "aff", "affiliate", "aff_id", "click_id", "clickid",
    "trk", "tracking_id", "share_source", "ae_ref", "ae_src",
    "utm", "si",
})


def normalize_phone(value: Optional[str]) -> Optional[str]:
    """Indian mobile or landline -> '+91XXXXXXXXXX'. Other countries keep their '+' code."""
    text = (value or "").strip()
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    if text.startswith("+") and not digits.startswith("91"):
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if digits.startswith("0091"):
        digits = digits[4:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]  # 044 2345 6789 / 098765 43210
    if len(digits) != 10 or digits[0] == "0":
        return None
    return f"+91{digits}"


def normalize_instagram(value: Optional[str]) -> Optional[str]:
    """'@chennai.gigs', 'instagram.com/chennai.gigs/' or 'chennai.gigs' -> 'chennai.gigs'."""
    text = (value or "").strip()
    if not text:
        return None
    if "instagram.com" in text.lower():
        url = text if "://" in text else f"https://{text}"
        parts = [p for p in urlparse(url).path.split("/") if p]
        if not parts or parts[0] in ("p", "reel", "reels", "stories", "explore"):
            return None
        text = parts[0]
    text = text.lstrip("@").strip().rstrip("/")
    if not _INSTAGRAM_HANDLE.match(text) or text.startswith(".") or text.endswith("."):
        return None
    return text


def strip_tracking_params(url: str) -> str:
    """Remove ?ref=, ?utm_*=, ?fbclid=, etc. while preserving functional query params."""
    parts = urlsplit(url)
    if not parts.query:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    new_query = urlencode(kept, doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def normalize_link(value: Optional[str]) -> Optional[str]:
    """Booking links printed on posters often lack 'https://' (e.g. 'bit.ly/xyz')."""
    text = (value or "").strip()
    if not text:
        return None
    if "://" not in text and _DOMAIN_LIKE.match(text):
        text = f"https://{text}"
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return strip_tracking_params(text)
