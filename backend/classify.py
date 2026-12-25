"""
backend/classify.py - Pick one of the five Gathr event categories from title & description.

Uses fast keyword rules first; only falls back to a tiny Gemini text call when
keywords don't clearly match (and if Gemini isn't configured, defaults to
'social-gatherings').
"""
import json
import os
import re
from typing import Any, Dict, List, Optional

from backend.contacts import normalize_link
from backend.store import CATEGORIES

MODEL = "gemini-3.5-flash-lite"
GROQ_TEXT_MODEL = "llama-3.1-8b-instant"

# Order matters slightly when ties happen; higher keyword hit count wins overall.
KEYWORD_RULES = {
    "college-culturals": (
        r"\b(cultural|culturals|college fest|techfest|inter[- ]?college|symposium|campus fest|"
        r"saarang|shaastra|milan|riviera|kurukshetra|pragyan|festember|instincts)\b",
    ),
    "concerts": (
        r"\b(concert|live music|gig|gigs|dj night|dj set|band|unplugged|baithak|carnatic|"
        r"sabha|kutcheri|margazhi|hip[- ]?hop|techno|electronic night|indie music|acoustic|"
        r"music festival|singer|orchestra|jazz|rock show|rap|gaana|dandiya)\b",
    ),
    "tech-events": (
        r"\b(hackathon|meetup|developer|devops|cloud|kubernetes|python|javascript|react|rust|"
        r"ai\b|llm|machine learning|data science|startup|founders|saas|open source|foss|"
        r"cybersecurity|blockchain|web3|tech summit|tech talk|coding|programming|product management)\b",
    ),
    "movies": (
        r"\b(screening|film club|film festival|short film|documentary|cinema|movie night|"
        r"retrospective|cinephile|premiere|theatre screening|filmography)\b",
    ),
    "social-gatherings": (
        r"\b(workshop|photowalk|food walk|heritage walk|supper club|open mic|stand[- ]?up|"
        r"comedy|pottery|painting|resin|art class|book club|board game|run club|running|"
        r"yoga|cycling|pop[- ]?up|flea market|thrift|bake|craft|dance class|networking|"
        r"mixer|community meet|poetry|storytelling|quiz|trivia)\b",
    ),
}

COMPILED = {
    cat: [re.compile(pat, re.IGNORECASE) for pat in patterns]
    for cat, patterns in KEYWORD_RULES.items()
}


def classify_keywords(title: str, description: str = "") -> Optional[str]:
    """Return a category id if keywords match clearly, else None."""
    text = f"{title or ''} {description or ''}".strip()
    if not text:
        return None
    scores = {}
    for cat, patterns in COMPILED.items():
        hits = sum(len(p.findall(text)) for p in patterns)
        if hits:
            scores[cat] = hits
    if not scores:
        return None
    best = max(scores.items(), key=lambda item: item[1])
    return best[0]


def _llm_json(prompt: str, *, temperature: float = 0.2) -> Optional[Dict[str, Any]]:
    """Run a fast text-only JSON prompt: Groq first, Gemini fallback."""
    groq_key = os.environ.get("GROQ_API_KEY", "").strip().strip('"').strip("'")
    if groq_key:
        try:
            from groq import Groq

            client = Groq(api_key=groq_key)
            resp = client.chat.completions.create(
                model=GROQ_TEXT_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
                response_format={"type": "json_object"},
                max_tokens=400,
            )
            text = (resp.choices[0].message.content or "").strip()
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip().strip('"').strip("'")
    if gemini_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=gemini_key)
            resp = client.models.generate_content(
                model=MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=temperature, response_mime_type="application/json"),
            )
            parsed = json.loads(resp.text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None


def classify_with_gemini(title: str, description: str = "") -> Optional[str]:
    prompt = (
        "Classify this Chennai event into exactly one of these categories: "
        f"{', '.join(CATEGORIES)}.\n"
        'Return ONLY JSON: {"category": "<one of the 5>"}\n\n'
        f"Title: {title[:200]}\n"
        f"Description: {(description or '')[:800]}"
    )
    data = _llm_json(prompt, temperature=0)
    if not data:
        return None
    cat = str(data.get("category") or "").strip().lower()
    return cat if cat in CATEGORIES else None


def classify_event(title: str, description: str = "", *, allow_llm: bool = True) -> str:
    """Pick the best frontend category for an event."""
    hit = classify_keywords(title, description)
    if hit:
        return hit
    if allow_llm:
        hit = classify_with_gemini(title, description)
        if hit:
            return hit
    return "social-gatherings"


def clean_description(text: str) -> str:
    """Fix glued sentences, remove em/en dashes and bullet clutter, collapse whitespace."""
    if not text:
        return ""
    out = re.sub(r"([.!?])([A-Z])", r"\1 \2", str(text))
    out = out.replace("\u2014", ", ").replace("\u2013", ", ").replace("\u2022", ",")
    out = re.sub(r"\s+,", ",", out)
    return re.sub(r"\s+", " ", out).strip()


def _trim_sentences(text: str, max_chars: int = 240) -> str:
    """Fallback when no LLM is available: keep the first 1-2 clean sentences."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s]
    chosen = []
    total = 0
    for s in sentences:
        if chosen and total + len(s) + 1 > max_chars:
            break
        chosen.append(s)
        total += len(s) + 1
        if len(chosen) == 2:
            break
    joined = " ".join(chosen).strip() or text
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 3].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def summarize_description(title: str, raw_description: str, *, allow_llm: bool = True) -> str:
    """Turn any scraped event blurb into 1-2 crisp, grammatically correct English sentences."""
    cleaned = clean_description(raw_description)
    if not cleaned:
        return ""

    if allow_llm:
        prompt = (
            "Rewrite this Chennai event description into 1 or 2 crisp, grammatically natural English sentences "
            "(under 220 characters total).\n"
            "Rules:\n"
            "- Fix grammar, casing, and awkward fragments; make every sentence complete.\n"
            "- State what the event actually is, who hosts/performs, and one concrete highlight if present.\n"
            "- Drop filler like 'proudly presents', 'exciting event', 'get ready to', 'join us', 'don't miss'.\n"
            "- Never invent facts not in the input.\n"
            "- No ALL CAPS shouting, no emojis, no em dashes or en dashes.\n"
            'Return ONLY JSON: {"summary": "..."}\n\n'
            f"Event title: {title[:200]}\n"
            f"Raw description: {cleaned[:1800]}"
        )
        data = _llm_json(prompt, temperature=0.2)
        if data:
            summary = clean_description(str(data.get("summary") or ""))
            if summary:
                return summary[:320]

    if len(cleaned) <= 180 and not re.search(r"[A-Z]{6,}", cleaned):
        return cleaned
    return _trim_sentences(cleaned, max_chars=240)


def format_full_description(
    title: str,
    raw_description: str,
    short_summary: str = "",
    *,
    max_chars: int = 4000,
) -> Optional[str]:
    """Keep cleaned extended details for 'Read more' only when materially richer than the summary."""
    if not raw_description:
        return None
    # Preserve line/paragraph breaks while cleaning each paragraph
    raw_lines = [line.strip() for line in str(raw_description).splitlines()]
    paragraphs: List[str] = []
    for line in raw_lines:
        if not line:
            continue
        cleaned_line = clean_description(line)
        if cleaned_line:
            paragraphs.append(cleaned_line)
    full = "\n\n".join(paragraphs).strip() if len(paragraphs) > 1 else clean_description(raw_description)
    if not full:
        return None
    # Don't duplicate short descriptions behind an unnecessary "Read more" toggle
    summary_norm = re.sub(r"\W+", "", (short_summary or "").lower())
    full_norm = re.sub(r"\W+", "", full.lower())
    if summary_norm and (full_norm == summary_norm or len(full) < len(short_summary or "") + 60):
        return None
    if len(full) > max_chars:
        full = full[: max_chars - 3].rsplit(" ", 1)[0].rstrip(",;:") + "..."
    return full


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_24_RE = re.compile(r"^\d{1,2}:\d{2}$")


def normalize_schedule(items: Any, *, max_items: int = 120) -> Optional[List[Dict[str, Any]]]:
    """Validate and clean a multi-artist / multi-session schedule array (e.g. Carnatic sabha lineups)."""
    if not isinstance(items, list):
        return None
    cleaned: List[Dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        artist = clean_description(str(raw.get("artist") or raw.get("title") or ""))[:160]
        if not artist:
            continue
        slot: Dict[str, Any] = {"artist": artist}

        raw_date = str(raw.get("date") or "").strip()[:10]
        if _DATE_RE.match(raw_date):
            slot["date"] = raw_date

        raw_time = str(raw.get("time") or "").strip()[:20]
        if raw_time:
            if _TIME_24_RE.match(raw_time):
                h, m = raw_time.split(":")
                if int(h) < 24 and int(m) < 60:
                    slot["time"] = f"{int(h):02d}:{m}"
            else:
                slot["time"] = clean_description(raw_time)[:20]

        for field, limit in (("role", 60), ("accompanists", 200), ("stage", 80), ("notes", 160)):
            val = clean_description(str(raw.get(field) or ""))[:limit]
            if val:
                slot[field] = val

        if raw.get("is_free") is not None:
            slot["is_free"] = bool(raw.get("is_free"))
        if raw.get("price") not in (None, ""):
            try:
                p = int(round(float(str(raw["price"]).replace(",", "").strip())))
                if p >= 0:
                    slot["price"] = p
                    if "is_free" not in slot:
                        slot["is_free"] = p == 0
            except ValueError:
                pass

        link = normalize_link(raw.get("booking_link"))
        if link:
            slot["booking_link"] = link

        cleaned.append(slot)
        if len(cleaned) >= max_items:
            break

    if not cleaned:
        return None
    cleaned.sort(key=lambda s: (s.get("date") or "9999-99-99", s.get("time") or "99:99"))
    return cleaned
