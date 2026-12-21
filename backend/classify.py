"""
backend/classify.py - Pick one of the five Gathr event categories from title & description.

Uses fast keyword rules first; only falls back to a tiny Gemini text call when
keywords don't clearly match (and if Gemini isn't configured, defaults to
'social-gatherings').
"""
import json
import os
import re
from typing import Optional

from backend.store import CATEGORIES

MODEL = "gemini-3.5-flash-lite"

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


def classify_with_gemini(title: str, description: str = "") -> Optional[str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip().strip('"').strip("'")
    if not api_key:
        return None
    prompt = (
        "Classify this Chennai event into exactly one of these categories: "
        f"{', '.join(CATEGORIES)}.\n"
        'Return ONLY JSON: {"category": "<one of the 5>"}\n\n'
        f"Title: {title[:200]}\n"
        f"Description: {(description or '')[:800]}"
    )
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json"),
        )
        cat = str((json.loads(resp.text) or {}).get("category") or "").strip().lower()
        return cat if cat in CATEGORIES else None
    except Exception:
        return None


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
    """Turn a cluttered scraped event blurb into a crisp 1-2 sentence summary."""
    cleaned = clean_description(raw_description)
    if not cleaned:
        return ""
    if len(cleaned) <= 180 and not re.search(r"[A-Z]{6,}", cleaned):
        return cleaned

    if allow_llm:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip().strip('"').strip("'")
        if api_key:
            prompt = (
                "Rewrite this Chennai event description into 1 or 2 crisp, factual English sentences "
                "(under 220 characters total).\n"
                "Rules:\n"
                "- State what the event actually is, who hosts it or who it is for, and one concrete highlight.\n"
                "- Drop filler like 'proudly presents', 'exciting event', 'get ready to', 'join us'.\n"
                "- No ALL CAPS shouting, no emojis, no em dashes or en dashes.\n"
                'Return ONLY JSON: {"summary": "..."}\n\n'
                f"Event title: {title[:200]}\n"
                f"Raw description: {cleaned[:1500]}"
            )
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=api_key)
                resp = client.models.generate_content(
                    model=MODEL,
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.2, response_mime_type="application/json"),
                )
                summary = str((json.loads(resp.text) or {}).get("summary") or "").strip()
                summary = clean_description(summary)
                if summary:
                    return summary[:320]
            except Exception:
                pass

    return _trim_sentences(cleaned, max_chars=240)
