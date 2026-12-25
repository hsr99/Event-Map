"""
backend/scrapers/karnatikbuzz.py - Zero-AI Carnatic festival parser for karnatikbuzz.com.

Extracts the embedded JS `events` array and Sabha/venue/festival lookup tables from
karnatikbuzz.com, filters to upcoming Chennai concerts, and groups them by
(sabha, festival) into one clean Gathr event per Sabha festival with a structured
day-by-day `schedule` array.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from backend.classify import clean_description, normalize_schedule
from backend.scrapers import CHENNAI_TZ

IST_OFFSET = "+05:30"

# Fallback human names for well-known Chennai Sabha codes on karnatikbuzz.com
KNOWN_SABHA_NAMES: Dict[str, str] = {
    "academy": "The Music Academy",
    "spss": "Sri Parthasarathy Swami Sabha",
    "spss-samskriti": "Sri Parthasarathy Swami Sabha - Samskriti",
    "ngs": "Narada Gana Sabha",
    "kgs": "Sri Krishna Gana Sabha",
    "bk": "Bharat Kalachar",
    "bvb": "Bharatiya Vidya Bhavan",
    "kalakshetra": "Kalakshetra Foundation",
    "stbgs": "Sri Thyaga Brahma Gana Sabha",
    "mfac": "Mylapore Fine Arts Club",
    "bgs": "Brahma Gana Sabha",
    "bgsrrs": "Rasika Ranjani Sabha",
    "ifas": "Indian Fine Arts Society",
    "tamilisai": "Tamil Isai Sangam",
    "kfa": "Kartik Fine Arts",
    "charsur": "Charsur Arts Foundation",
    "madhuradhwani": "Madhuradhwani",
    "hamsadhwani": "Hamsadhwani",
    "nadasudha": "Nada Sudha",
    "carnatica-spss": "Carnatica & Sri Parthasarathy Swami Sabha",
    "csu": "Chennaiyil Sangeeth Utsav",
}

KNOWN_SABHA_WEBSITES: Dict[str, str] = {
    "academy": "https://musicacademymadras.in/",
    "kgs": "https://krishnaganasabha.com/",
    "bk": "https://www.bharatkalachar.com/",
    "stbgs": "https://www.vanimahal.com/",
    "kalakshetra": "https://www.kalakshetra.in/",
    "bvb": "https://www.bhavanschennai.org/",
    "charsur": "https://www.charsurartsfoundation.org/",
    "bgs": "https://brahmaganasabha.com/",
    "bgsrrs": "https://brahmaganasabha.com/",
    "spss": "https://parthasarathyswamisabha.com/",
    "spss-samskriti": "https://parthasarathyswamisabha.com/",
    "carnatica-spss": "https://parthasarathyswamisabha.com/",
    "ngs": "https://naradaganasabha.org/",
}

KNOWN_VENUE_CODES: Dict[str, str] = {
    "ttk": "The Music Academy, TTK Road, Royapettah",
    "ngs": "Narada Gana Sabha, TTK Road, Alwarpet",
    "ngs-main": "Narada Gana Sabha Main Hall, Alwarpet",
    "ngs-mini": "Narada Gana Sabha Mini Hall, Alwarpet",
    "kgs-hall": "Sri Krishna Gana Sabha, T Nagar",
    "bk-hall": "Bharat Kalachar, T Nagar",
    "bvb-main": "Bharatiya Vidya Bhavan, Mylapore",
    "kalakshetra-hall": "Kalakshetra Foundation, Thiruvanmiyur",
    "vani-mahal": "Vani Mahal (Sri Thyaga Brahma Gana Sabha), T Nagar",
    "mfac-auditorium": "Mylapore Fine Arts Club, Mylapore",
    "arkay": "Arkay Convention Centre, Mylapore",
    "hamsadhwani-hall": "Hamsadhwani, Indira Nagar, Adyar",
    "bgs-hall": "Rasika Ranjani Sabha, Mylapore",
}

GENRE_LABELS: Dict[str, str] = {
    "vocal": "Vocal",
    "instrumental": "Instrumental",
    "dance": "Dance",
    "lecdem": "Lec-Dem",
    "lecture": "Lec-Dem",
    "harikatha": "Harikatha",
    "namasankeerthanam": "Namasankeerthanam",
    "devotional": "Devotional",
    "drama": "Drama",
    "special": "Special",
}


def _extract_balanced_block(text: str, start_idx: int, open_ch: str, close_ch: str) -> Optional[str]:
    """Slice a balanced `{...}` or `[...]` JS block starting at `start_idx`, respecting strings."""
    if start_idx < 0 or start_idx >= len(text) or text[start_idx] != open_ch:
        return None
    depth = 0
    in_str: Optional[str] = None
    escaped = False
    for i in range(start_idx, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ('"', "'"):
            in_str = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start_idx : i + 1]
    return None


def _extract_js_string_map(html: str, var_name: str) -> Dict[str, str]:
    """Extract simple `'key': "value"` entries from `const <var_name> = { ... }`."""
    m = re.search(rf"\b(?:const|let|var)\s+{re.escape(var_name)}\s*=\s*\{{", html)
    if not m:
        return {}
    block = _extract_balanced_block(html, m.end() - 1, "{", "}")
    if not block:
        return {}
    out: Dict[str, str] = {}
    pair_re = re.compile(
        r"""(?:['"]([^'"]+)['"]|([A-Za-z0-9_-]+))\s*:\s*(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')"""
    )
    for pm in pair_re.finditer(block):
        key = (pm.group(1) or pm.group(2) or "").strip()
        val = pm.group(3) if pm.group(3) is not None else (pm.group(4) or "")
        if key:
            out[key] = val.replace(r'\"', '"').replace(r"\'", "'").strip()
    return out


def _extract_sabha_comments(html: str) -> Dict[str, str]:
    """Pull fallback Sabha names from `sabhaChronologicalOrder` inline comments."""
    m = re.search(r"\b(?:const|let|var)\s+sabhaChronologicalOrder\s*=\s*\[", html)
    if not m:
        return {}
    block = _extract_balanced_block(html, m.end() - 1, "[", "]")
    if not block:
        return {}
    out: Dict[str, str] = {}
    for line in block.splitlines():
        lm = re.search(r"""['"]([a-z0-9_-]+)['"]\s*,?\s*//\s*(?:\d+[a-z]?\.\s*)?(.+)$""", line, re.I)
        if lm:
            out[lm.group(1).strip()] = clean_description(lm.group(2))
    return out


def _js_object_to_json(obj_text: str) -> Optional[Dict[str, Any]]:
    """Convert a single JS object literal `{date: "2026-12-24", ...}` into a Python dict."""
    # Quote unquoted JS keys outside strings
    out: List[str] = []
    i = 0
    n = len(obj_text)
    in_str: Optional[str] = None
    escaped = False
    while i < n:
        ch = obj_text[i]
        if in_str:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == in_str:
                out.append('"')
                in_str = None
            elif in_str == "'" and ch == '"':
                out.append('\\"')
            else:
                out.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            out.append('"')
            i += 1
            continue
        # Match unquoted identifier key right after { or ,
        if ch in "{,":
            out.append(ch)
            i += 1
            ws_start = i
            while i < n and obj_text[i] in " \t\r\n":
                i += 1
            key_m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*:", obj_text[i:])
            if key_m:
                out.append(obj_text[ws_start:i])
                out.append(f'"{key_m.group(1)}":')
                i += key_m.end()
            else:
                out.append(obj_text[ws_start:i])
            continue
        out.append(ch)
        i += 1

    candidate = re.sub(r",\s*}", "}", "".join(out))
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _extract_raw_events(html: str) -> List[Dict[str, Any]]:
    m = re.search(r"\b(?:const|let|var)\s+events\s*=\s*\[", html)
    if not m:
        return []
    block = _extract_balanced_block(html, m.end() - 1, "[", "]")
    if not block:
        return []

    rows: List[Dict[str, Any]] = []
    i = 1
    n = len(block) - 1
    while i < n:
        if block[i] == "{":
            obj = _extract_balanced_block(block, i, "{", "}")
            if not obj:
                break
            parsed = _js_object_to_json(obj)
            if parsed and parsed.get("date") and parsed.get("main_artist"):
                rows.append(parsed)
            i += len(obj)
        else:
            i += 1
    return rows


def _to_24h(time_str: str) -> str:
    """'02:30 PM' -> '14:30', '09:00 AM' -> '09:00'."""
    text = (time_str or "").strip()
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)$", text, re.I)
    if not m:
        return ""
    h, mins, ampm = int(m.group(1)), m.group(2), m.group(3).upper()
    if ampm == "PM" and h != 12:
        h += 12
    elif ampm == "AM" and h == 12:
        h = 0
    return f"{h:02d}:{mins}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or "season"


def extract_karnatikbuzz_festivals(
    html: str,
    page_url: str = "https://karnatikbuzz.com/",
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Parse karnatikbuzz.com HTML into grouped festival dicts ready for the Gathr scraper."""
    raw_events = _extract_raw_events(html)
    if not raw_events:
        return []

    now_ist = (now or datetime.now(CHENNAI_TZ)).astimezone(CHENNAI_TZ)
    today_ymd = now_ist.strftime("%Y-%m-%d")
    max_ymd = (now_ist + timedelta(days=120)).strftime("%Y-%m-%d")

    venue_names = {**KNOWN_VENUE_CODES, **_extract_js_string_map(html, "venueNames")}
    festival_names = _extract_js_string_map(html, "festivals")
    sabha_to_venue = _extract_js_string_map(html, "sabhaToVenue")
    sabha_names = {
        **KNOWN_SABHA_NAMES,
        **_extract_sabha_comments(html),
        **_extract_js_string_map(html, "sabhaNames"),
    }

    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for row in raw_events:
        d = str(row.get("date") or "").strip()[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
            continue
        if d < today_ymd or d > max_ymd:
            continue
        sabha_code = str(row.get("sabha") or "chennai-sabha").strip()
        fest_name = clean_description(str(row.get("festival") or festival_names.get(sabha_code) or ""))
        if not fest_name:
            sabha_label = sabha_names.get(sabha_code) or sabha_code.replace("-", " ").title()
            fest_name = f"Margazhi Music Season - {sabha_label}"
        groups[(sabha_code, fest_name)].append(row)

    festivals_out: List[Dict[str, Any]] = []
    for (sabha_code, fest_name), items in groups.items():
        sabha_label = sabha_names.get(sabha_code) or sabha_code.replace("-", " ").title()
        if sabha_label.lower() in fest_name.lower():
            title = fest_name[:200]
        else:
            title = f"{fest_name} - {sabha_label}"[:200]

        # Primary venue from most frequent venue_loc in this festival
        loc_counts = Counter(
            str(it.get("venue_loc") or sabha_to_venue.get(sabha_code) or "").strip()
            for it in items
        )
        primary_loc = loc_counts.most_common(1)[0][0] if loc_counts else ""
        loc_venue = venue_names.get(primary_loc) or ""
        if loc_venue and sabha_label.lower() not in loc_venue.lower():
            primary_venue = f"{loc_venue} ({sabha_label})"
        else:
            primary_venue = loc_venue or sabha_label

        slots_raw: List[Dict[str, Any]] = []
        genre_counts: Counter = Counter()
        free_count = 0
        paid_count = 0
        featured_artists: List[str] = []

        for it in items:
            d = str(it.get("date") or "").strip()[:10]
            t24 = _to_24h(str(it.get("time_start") or ""))
            artist = clean_description(str(it.get("main_artist") or ""))
            if not artist:
                continue
            genre_code = str(it.get("genre") or "").strip().lower()
            role = GENRE_LABELS.get(genre_code, genre_code.title() if genre_code else "")
            if role:
                genre_counts[role] += 1
            is_ticketed = bool(it.get("is_ticketed"))
            if is_ticketed:
                paid_count += 1
            else:
                free_count += 1
            if artist not in featured_artists and len(featured_artists) < 4:
                featured_artists.append(artist)

            loc_code = str(it.get("venue_loc") or "").strip()
            stage_name = venue_names.get(loc_code, "")
            # Only repeat stage on the slot if different from the festival's primary venue
            stage = stage_name if stage_name and stage_name != primary_venue else ""

            slots_raw.append({
                "date": d,
                "time": t24 or str(it.get("time_start") or "").strip(),
                "artist": artist,
                "role": role,
                "accompanists": clean_description(str(it.get("accompanists") or "")),
                "stage": stage,
                "notes": clean_description(str(it.get("details") or "")),
                "is_free": not is_ticketed,
            })

        schedule = normalize_schedule(slots_raw, max_items=120)
        if not schedule:
            continue

        first_slot = schedule[0]
        last_slot = schedule[-1]
        start_time = first_slot.get("time") if re.match(r"^\d{2}:\d{2}$", first_slot.get("time") or "") else "09:00"
        end_time = last_slot.get("time") if re.match(r"^\d{2}:\d{2}$", last_slot.get("time") or "") else "21:30"
        start_iso = f"{first_slot['date']}T{start_time}:00{IST_OFFSET}"
        end_iso = f"{last_slot['date']}T{end_time}:00{IST_OFFSET}"
        if end_iso <= start_iso:
            end_iso = f"{last_slot['date']}T21:30:00{IST_OFFSET}"

        total = len(items)
        artist_sample = ", ".join(featured_artists[:3])
        session_word = "session" if total == 1 else "sessions"
        description = (
            f"Carnatic music programme by {sabha_label} with {total} upcoming {session_word}"
            + (f", featuring {artist_sample}." if artist_sample else ".")
        )[:300]

        genre_bits = [f"{cnt} {g}" for g, cnt in genre_counts.most_common(4)]
        admission_note = (
            "All listed sessions have free entry."
            if paid_count == 0
            else (
                "All listed sessions are ticketed."
                if free_count == 0
                else f"{free_count} sessions have free entry and {paid_count} are ticketed."
            )
        )
        full_description = (
            f"Part of Chennai Music Season at {primary_venue}.\n\n"
            + (f"- Programme mix: {', '.join(genre_bits)}\n" if genre_bits else "")
            + f"- Admission: {admission_note}\n"
            + "- Open the Programme section below to filter by day or search for specific artists and accompanists."
        )

        source_url = f"{page_url.rstrip('/')}/#festival-{_slug(sabha_code)}-{_slug(fest_name)}"
        official_site = KNOWN_SABHA_WEBSITES.get(sabha_code)
        festivals_out.append({
            "source_url": source_url,
            "title": title,
            "category": "concerts",
            "venue": primary_venue,
            "area": "",
            "date": start_iso,
            "end_date": end_iso,
            "price": 0,
            "is_free": paid_count == 0,
            "description": description,
            "full_description": full_description,
            "schedule": schedule,
            "booking_link": None,
            "website_url": official_site or page_url,
            "official_site": official_site,
            "sabha": sabha_code,
            "festival": fest_name,
        })

    festivals_out.sort(key=lambda f: (f["date"], -len(f["schedule"])))
    return festivals_out
