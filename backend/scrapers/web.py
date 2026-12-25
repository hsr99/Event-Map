"""
backend/scrapers/web.py - Polite website event scraper feeding the Supabase review pipeline.

Extraction order per event page:
  1. schema.org Event JSON-LD (free, no vision AI; category picked by keywords/tiny LLM)
  2. og:image poster + visible page text sent through the existing VLM extractor
  3. Neither -> skipped

Auto-publish only happens when:
  * the source has auto_publish=True, AND
  * the event came from structured JSON-LD, AND
  * all required fields are present, pin isn't a rough city fallback, no duplicates, no flags.
Everything else goes to 'review'.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from backend import dedupe, store
from backend.classify import classify_event, format_full_description, normalize_schedule, summarize_description
from backend.confidence import assess
from backend.contacts import normalize_instagram, normalize_link, normalize_phone
from backend.extractor import extract_poster_details
from backend.geocoder import choose_area, resolve_venue_coordinates
from backend.places import pin_venue
from backend.posters import InvalidPoster, PosterInfo, inspect_poster
from backend.qr import apply_qr
from backend.scrapers import in_chennai, is_over, is_too_far
from backend.scrapers.http import PoliteClient, RobotsDisallowed, SourceBlocked
from backend.scrapers.jsonld import (
    extract_jsonld_events,
    extract_jsonld_links,
    find_event_links as _find_event_links,
    find_same_site_ticket_redirect as _find_same_site_ticket_redirect,
    infer_prize_pool as _infer_prize_pool,
    is_form_url as _is_form_url,
    jsonld_to_event,
    same_site as _same_site,
    same_url as _same_url,
)
from backend.scrapers.chennaievent import extract_chennaievent_listings
from backend.scrapers.karnatikbuzz import KNOWN_SABHA_WEBSITES, extract_karnatikbuzz_festivals

MAX_LINKS_PER_SOURCE = 40
DEFAULT_AI_BUDGET = 30
SEEN_DAYS = 14


def _page_og_image(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    for attr, val in (("property", "og:image"), ("name", "twitter:image")):
        tag = soup.find("meta", attrs={attr: val})
        if tag and tag.get("content"):
            url = urljoin(base_url, tag["content"].strip())
            if url.startswith(("http://", "https://")):
                return url
    return None


def _visible_text(html: str, limit: int = 3000) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
    return text[:limit]


def _collect_event_links(html: str, listing_url: str, link_pattern: Optional[str]) -> List[str]:
    links: List[str] = []
    seen = set()

    def add(url: str) -> None:
        clean = url.split("#", 1)[0].strip()
        if clean.startswith(("http://", "https://")) and clean != listing_url and clean not in seen:
            seen.add(clean)
            links.append(clean)

    for url in extract_jsonld_links(html, listing_url):
        add(url)

    if link_pattern:
        try:
            rx = re.compile(link_pattern, re.IGNORECASE)
        except re.error:
            rx = None
        if rx:
            soup = BeautifulSoup(html, "html.parser")
            for a in soup.find_all("a", href=True):
                full = urljoin(listing_url, a["href"].strip())
                if rx.search(full):
                    add(full)

    return links[:MAX_LINKS_PER_SOURCE]


def _download_poster(client: PoliteClient, image_url: Optional[str]) -> Tuple[Optional[bytes], Optional[PosterInfo], str]:
    if not image_url:
        return None, None, ""
    try:
        # Poster CDN images are often on separate domains; skip robots check for CDN image fetches.
        resp = client.get(image_url, check_robots=False)
        data = resp.content
        info = inspect_poster(data)
        return data, info, ""
    except InvalidPoster as exc:
        return None, None, str(exc)
    except Exception as exc:
        return None, None, f"image download failed ({type(exc).__name__})"


def _locate_event(
    venue: Optional[str],
    area: Optional[str],
    lat: Optional[float],
    lng: Optional[float],
    save: bool = True,
) -> Tuple[Optional[str], Optional[str], Optional[float], Optional[float], str]:
    """Use explicit JSON-LD coordinates when provided; otherwise run the Chennai geocoder."""
    geo = pin_venue(venue or "", area or "", lookup=lat is None or lng is None, save=save)
    if lat is not None and lng is not None:
        resolved_area = area or geo["area"]
        resolved_venue = venue or geo.get("venue")
        return resolved_venue, resolved_area, lat, lng, "jsonld"
    resolved_venue = geo.get("venue") or venue or None
    resolved_area = choose_area(area, geo)
    return resolved_venue, resolved_area, geo["lat"], geo["lng"], geo["precision"]


_FREE_TEXT = re.compile(r"\b(free\s+entry|free\s+event|free\s+registration|entry\s*:\s*free)\b", re.IGNORECASE)
_PAID_TEXT = re.compile(r"\b(registration\s+fee|ticket\s+price|paid\s+event|₹\s*paid)\b", re.IGNORECASE)
_FEE_AMOUNT = re.compile(r"(?:registration\s+fee|entry\s+fee|ticket\s+price|fee)\D{0,20}(?:₹|rs\.?|inr)\s*([1-9]\d{1,5})", re.IGNORECASE)


def _infer_price_from_text(text: str) -> Tuple[Optional[int], Optional[bool]]:
    """Best-effort fee hint from page text when JSON-LD omits offers.price.

    Returns (price_or_none, is_free_or_none).
    """
    if not text:
        return None, None
    m = _FEE_AMOUNT.search(text)
    if m:
        return int(m.group(1)), False
    if _FREE_TEXT.search(text):
        return 0, True
    if _PAID_TEXT.search(text):
        return 0, False
    return None, None


def _resolve_event_links(
    soup: Optional[BeautifulSoup],
    page_url: str,
    node: Dict[str, Any],
    *,
    page_html: str = "",
    client: Optional[PoliteClient] = None,
    dry_run: bool = False,
) -> Tuple[Optional[str], Optional[str]]:
    """Find (booking_link, website_url), unwrapping same-site ticket redirects (e.g. AllEvents -> District/BMS)."""
    booking_link, website_url = _find_event_links(soup, page_url, node, page_html=page_html)
    if not booking_link and client is not None and not dry_run:
        redirect_url = _find_same_site_ticket_redirect(soup, page_url, node)
        if redirect_url:
            unwrapped = client.resolve_external_redirect(redirect_url)
            if unwrapped:
                booking_link = unwrapped
                if _is_form_url(booking_link) and not website_url:
                    fallback = normalize_link(page_url)
                    if fallback and not _is_form_url(fallback):
                        website_url = fallback
    if _same_url(website_url, booking_link):
        website_url = None
    return booking_link, website_url


_TRUSTED_TICKET_HOSTS = (
    "mdnd.in",
    "bookmyshow.com",
    "district.in",
    "ticketnew.com",
    "townscript.com",
    "insider.in",
    "konfhub.com",
)
_SABHA_TICKET_TEXT = re.compile(
    r"\b(book\s*tickets?|buy\s*tickets?|season\s*tickets?|season\s*pass|online\s*tickets?|tickets?|register)\b",
    re.IGNORECASE,
)
_BANNER_HINTS = ("season", "margazhi", "festival", "concert", "utsav", "mela", "banner", "poster", "slide", "hero")
_LOGO_HINTS = ("logo", "icon", "favicon", "avatar", "sprite", "whatsapp", "facebook", "twitter", "instagram", "youtube")


def _extract_sabha_banner_and_ticket(
    soup: BeautifulSoup,
    base_url: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Find an official festival poster/banner image and credible ticket link on a Sabha's website."""
    # 1. Poster: og:image / twitter:image first, then first likely festival banner <img>
    image_url = _page_og_image(soup, base_url)
    if not image_url:
        best_candidate: Optional[str] = None
        for img in soup.find_all("img", src=True):
            src = (img.get("src") or "").strip()
            if not src or src.startswith("data:") or src.lower().endswith((".svg", ".ico")):
                continue
            alt = (img.get("alt") or "").lower()
            low_src = src.lower()
            if any(bad in low_src or bad in alt for bad in _LOGO_HINTS):
                continue
            full = urljoin(base_url, src)
            if not full.startswith(("http://", "https://")):
                continue
            if any(good in low_src or good in alt for good in _BANNER_HINTS):
                image_url = full
                break
            if best_candidate is None:
                best_candidate = full
        if not image_url:
            image_url = best_candidate

    # 2. Booking link: prefer verified ticketing portals (MDnD / BookMyShow / District / etc.),
    #    else an explicit ticket/season-pass link on the Sabha's own site.
    ticket_link: Optional[str] = None
    fallback_ticket: Optional[str] = None
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full = normalize_link(urljoin(base_url, href))
        if not full:
            continue
        host = urlsplit(full.lower()).netloc.removeprefix("www.")
        if any(host == h or host.endswith("." + h) for h in _TRUSTED_TICKET_HOSTS):
            ticket_link = full
            break
        label = " ".join(filter(None, [a.get_text(" ", strip=True), a.get("title") or "", a.get("aria-label") or ""]))
        if _SABHA_TICKET_TEXT.search(label) and not _same_url(full, base_url) and fallback_ticket is None:
            fallback_ticket = full

    return image_url, ticket_link or fallback_ticket


def _enrich_from_sabha_site(
    client: PoliteClient,
    official_url: Optional[str],
    cache: Optional[Dict[str, Tuple[Optional[str], Optional[str]]]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Politely fetch a Sabha's official website once to discover its poster and booking link."""
    if not official_url:
        return None, None
    if cache is not None and official_url in cache:
        return cache[official_url]
    result: Tuple[Optional[str], Optional[str]] = (None, None)
    try:
        resp = client.get(official_url, check_robots=True)
        soup = BeautifulSoup(resp.text, "html.parser")
        result = _extract_sabha_banner_and_ticket(soup, str(resp.url))
    except Exception:
        result = (None, None)
    if cache is not None:
        cache[official_url] = result
    return result


def _process_structured(
    node: Dict[str, Any],
    page_url: str,
    og_image: Optional[str],
    client: PoliteClient,
    source: Dict[str, Any],
    budget: Dict[str, int],
    dry_run: bool,
    now: datetime,
    soup: Optional[BeautifulSoup] = None,
    page_html: str = "",
) -> Tuple[str, str]:
    mapped = jsonld_to_event(node, page_url)
    flags = list(mapped.get("flags") or [])

    if "cancelled" in flags:
        return "skipped", "event cancelled"
    if "online_only" in flags:
        return "skipped", "online-only event"
    if not mapped["title"]:
        return "skipped", "missing title in JSON-LD"
    if not mapped["date"]:
        return "skipped", "no start date in JSON-LD"
    if is_over(mapped, now):
        return "skipped", f"already over ({mapped['date'][:10]})"
    if is_too_far(mapped, now):
        return "skipped", f"more than 120 days out ({mapped['date'][:10]})"

    if mapped["lat"] is not None and mapped["lng"] is not None and not in_chennai(mapped["lat"], mapped["lng"]):
        return "skipped", "outside Chennai"

    venue, area, lat, lng, precision = _locate_event(
        mapped["venue"], mapped["area"], mapped["lat"], mapped["lng"], save=not dry_run
    )
    if not in_chennai(lat, lng):
        return "skipped", "outside Chennai"

    category = classify_event(mapped["title"], mapped["description"])
    description = summarize_description(mapped["title"], mapped["description"])
    full_description = format_full_description(mapped["title"], mapped["description"], description)
    schedule = None
    ext_booking, website_url = _resolve_event_links(
        soup, page_url, node, page_html=page_html, client=client, dry_run=dry_run
    )
    booking_link = ext_booking or mapped["booking_link"]
    if _same_url(website_url, booking_link):
        website_url = None
    data, poster_info, img_err = _download_poster(client, mapped.get("image") or og_image)
    if poster_info and store.find_submission_by_hash(poster_info.sha256):
        return "skipped", "exact poster already on record"

    price = mapped["price"]
    is_free = mapped["is_free"]
    price_known = mapped.get("price_known", True)
    contact_phone = None
    instagram = None
    vlm_raw = None

    # Fill missing price and prize pool from page text first (zero AI cost).
    visible = _visible_text(page_html, limit=3000) if page_html else ""
    prize_pool = _infer_prize_pool(visible) or _infer_prize_pool(mapped.get("description") or "")
    if not price_known and visible:
        inferred_price, inferred_free = _infer_price_from_text(visible)
        if inferred_free is not None:
            price = inferred_price or 0
            is_free = inferred_free
            if inferred_free or price > 0:
                price_known = True
                flags = [f for f in flags if f != "price_unknown"]

    # If JSON-LD still left gaps (unknown price or rough city pin) and we have a
    # poster + AI budget, use the VLM to read those missing details off the poster.
    needs_vlm_fill = (not price_known) or (precision in ("city", "road"))
    if needs_vlm_fill and data and poster_info and budget["remaining"] > 0 and not dry_run:
        budget["remaining"] -= 1
        details = extract_poster_details(data, filename="web-poster.jpg", context=visible)
        if details.get("backend") != "heuristic":
            vlm_raw = details.get("raw")
            if not price_known and details.get("price_known"):
                price = details["price"]
                is_free = details["isFree"]
                price_known = True
                flags = [f for f in flags if f != "price_unknown"]
            if precision in ("city", "road") and (details.get("venue") or details.get("area")):
                v2, a2, lat2, lng2, prec2 = _locate_event(
                    details.get("venue") or venue, details.get("area") or area, None, None
                )
                if prec2 not in ("city", "road") and in_chennai(lat2, lng2):
                    venue, area, lat, lng, precision = v2, a2, lat2, lng2, prec2
            if not prize_pool and details.get("prize_pool"):
                prize_pool = details["prize_pool"]
            if not full_description and details.get("full_description"):
                full_description = details["full_description"]
            if not schedule and details.get("schedule"):
                schedule = normalize_schedule(details.get("schedule"))
            vlm_site = normalize_link(details.get("website_url"))
            if vlm_site and not _is_form_url(vlm_site) and not _same_url(vlm_site, booking_link):
                if not website_url or _same_site(website_url, page_url):
                    website_url = vlm_site
            contact_phone = normalize_phone(details.get("contact_phone"))
            instagram = normalize_instagram(details.get("instagram"))

    event: Dict[str, Any] = {
        "title": mapped["title"],
        "category": category,
        "venue": venue,
        "area": area,
        "date": mapped["date"],
        "end_date": mapped["end_date"],
        "price": price,
        "is_free": is_free,
        "prize_pool": prize_pool,
        "description": description,
        "full_description": full_description,
        "schedule": schedule,
        "booking_link": booking_link,
        "website_url": website_url,
        "contact_phone": contact_phone,
        "instagram": instagram,
        "lat": lat,
        "lng": lng,
    }

    qr = apply_qr(event, data)
    if qr["pin"]:
        precision = "qr"
    review_reasons: List[str] = list(flags) + qr["flags"]
    if precision in ("city", "road"):
        review_reasons.append("rough pin")
    if img_err:
        review_reasons.append(f"poster skipped: {img_err}")

    matches = store.find_duplicates(event, poster_info.fingerprint if poster_info else None)
    block = dedupe.blocking_match(matches)
    if block:
        return "skipped", f"already on the map as #{block['id']}"
    if matches:
        review_reasons.append("possible duplicate of " + ", ".join(f"#{m['id']}" for m in matches[:3]))

    missing = store.missing_to_publish(event)
    if missing:
        review_reasons.append("missing " + ", ".join(missing))

    confidence = assess(event, precision=precision, duplicates=matches, notes=review_reasons, now=now)
    if confidence["level"] == "drop":
        return "skipped", "; ".join(confidence["reasons"])

    can_publish = (bool(source.get("auto_publish")) and not review_reasons and not missing
                   and confidence["level"] == "high")
    event["status"] = "published" if can_publish else "review"

    if dry_run:
        why = review_reasons or confidence["reasons"] or ["auto-publish off"]
        tag = "would publish" if can_publish else "would review: " + "; ".join(why)
        return ("published" if can_publish else "added"), f"[json-ld] '{event['title'][:45]}' -> {tag}"

    if data and poster_info:
        event["image_url"] = store.upload_poster(data, poster_info)

    store.create_event(
        event,
        source="web_scrape",
        source_url=page_url,
        poster=poster_info,
        extracted_data={
            "kind": "jsonld",
            "source_id": source["id"],
            "source_name": source["name"],
            "page_url": page_url,
            "organizer": mapped.get("organizer"),
            "review_reasons": review_reasons,
            "jsonld": node,
            "confidence": confidence,
            "qr": qr["codes"],
            **({"vlm_fill": vlm_raw} if vlm_raw else {}),
        },
    )
    if can_publish:
        return "published", f"published (JSON-LD): {event['title'][:60]}"
    why = "; ".join(review_reasons or confidence["reasons"] or ["auto-publish off"])
    return "added", f"review (JSON-LD, {why}): {event['title'][:60]}"


def _process_unstructured(
    html: str,
    page_url: str,
    og_image: Optional[str],
    client: PoliteClient,
    source: Dict[str, Any],
    budget: Dict[str, int],
    dry_run: bool,
    now: datetime,
    soup: Optional[BeautifulSoup] = None,
) -> Tuple[str, str, bool]:
    """Fallback for pages without JSON-LD: read og:image + page text with VLM.

    Returns (outcome, reason, should_mark_seen). Always goes to 'review'.
    """
    if not og_image:
        return "skipped", "no JSON-LD or og:image poster", True

    if budget["remaining"] <= 0:
        return "deferred", "AI read budget reached for this run", False

    data, poster_info, img_err = _download_poster(client, og_image)
    if not data or not poster_info:
        return "skipped", f"poster unusable ({img_err or 'missing'})", True
    if store.find_submission_by_hash(poster_info.sha256):
        return "skipped", "exact poster already on record", True

    context_text = _visible_text(html, limit=3000)
    budget["remaining"] -= 1
    details = extract_poster_details(data, filename="web-poster.jpg", context=context_text)
    if details.get("backend") == "heuristic":
        return "deferred", "vision models unavailable (retry next run)", False

    if "date" in (details.get("needs_review") or []):
        return "skipped", "no event date found on page or poster", True
    if is_over(details, now):
        return "skipped", f"already over ({details['date'][:10]})", True
    if is_too_far(details, now):
        return "skipped", f"more than 120 days out ({details['date'][:10]})", True

    venue, area, lat, lng, precision = _locate_event(
        details.get("venue"), details.get("area"), None, None, save=not dry_run
    )
    if not in_chennai(lat, lng):
        return "skipped", "outside Chennai", True

    ext_booking, ext_website = _resolve_event_links(
        soup, page_url, {}, page_html=html, client=client, dry_run=dry_run
    )
    booking_link = normalize_link(details.get("booking_link")) or ext_booking or normalize_link(page_url) or page_url
    website_url = normalize_link(details.get("website_url")) or ext_website
    if booking_link and _is_form_url(booking_link) and not website_url:
        fallback = normalize_link(page_url)
        if fallback and not _is_form_url(fallback):
            website_url = fallback
    if _same_url(website_url, booking_link):
        website_url = None

    prize_pool = (details.get("prize_pool") or "").strip()[:80] or _infer_prize_pool(context_text)
    description = summarize_description(details["title"], details["description"])
    full_description = (
        details.get("full_description")
        or format_full_description(details["title"], details["description"], description)
    )
    schedule = normalize_schedule(details.get("schedule"))

    event: Dict[str, Any] = {
        "title": details["title"][:200],
        "category": details["category"],
        "venue": venue or "Chennai, Tamil Nadu",
        "area": area or "Chennai",
        "date": details["date"],
        "end_date": details.get("end_date"),
        "price": details["price"],
        "is_free": details["isFree"],
        "prize_pool": prize_pool,
        "description": description,
        "full_description": full_description,
        "schedule": schedule,
        "booking_link": booking_link,
        "website_url": website_url,
        "contact_phone": normalize_phone(details.get("contact_phone")),
        "instagram": normalize_instagram(details.get("instagram")),
        "lat": lat,
        "lng": lng,
        "status": "review",  # Unstructured poster reads ALWAYS go to review
    }

    qr = apply_qr(event, data)
    if qr["pin"]:
        precision = "qr"

    matches = store.find_duplicates(event, poster_info.fingerprint)
    block = dedupe.blocking_match(matches)
    if block:
        return "skipped", f"already on the map as #{block['id']}", True

    review_reasons = ["no structured data (VLM read)"]
    if details.get("needs_review"):
        review_reasons.extend(details["needs_review"])
    review_reasons.extend(qr["flags"])
    if precision in ("city", "road"):
        review_reasons.append("rough pin")
    if matches:
        review_reasons.append("possible duplicate of " + ", ".join(f"#{m['id']}" for m in matches[:3]))

    raw = details.get("raw") if isinstance(details.get("raw"), dict) else {}
    confidence = assess(event, precision=precision, duplicates=matches,
                        needs_review=details.get("needs_review") or [], weekday=raw.get("weekday"),
                        notes=review_reasons, now=now)
    if confidence["level"] == "drop":
        return "skipped", "; ".join(confidence["reasons"]), True

    if dry_run:
        return "added", f"[vlm] '{event['title'][:45]}' -> would review ({'; '.join(review_reasons)})", False

    event["image_url"] = store.upload_poster(data, poster_info)
    store.create_event(
        event,
        source="web_scrape",
        source_url=page_url,
        poster=poster_info,
        extracted_data={
            **raw,
            "kind": "web_vlm",
            "confidence": confidence,
            "qr": qr["codes"],
            "source_id": source["id"],
            "source_name": source["name"],
            "page_url": page_url,
            "review_reasons": review_reasons,
        },
    )
    return "added", f"review (VLM read): {event['title'][:60]}", True


def run_web_source(
    source: Dict[str, Any],
    *,
    budget: Optional[Dict[str, int]] = None,
    dry_run: bool = False,
    client: Optional[PoliteClient] = None,
) -> Dict[str, Any]:
    """Scrape one website source. Returns {status, found, added, published, skipped, log, error}."""
    budget = budget if budget is not None else {"remaining": DEFAULT_AI_BUDGET}
    owns_client = client is None
    client = client or PoliteClient()
    log: List[Dict[str, Any]] = []
    counts = {"found": 0, "added": 0, "published": 0, "skipped": 0}
    now = datetime.now(timezone.utc)
    listing_url = source["target"]

    try:
        try:
            resp = client.get(listing_url, check_robots=True)
        except RobotsDisallowed as exc:
            log.append({"url": listing_url, "outcome": "blocked", "reason": str(exc)})
            return {"status": "blocked", **counts, "log": log, "error": str(exc)}
        except SourceBlocked as exc:
            log.append({"url": listing_url, "outcome": "blocked", "reason": str(exc)})
            return {"status": "blocked", **counts, "log": log, "error": str(exc)}
        except Exception as exc:
            msg = f"failed to fetch listing page: {type(exc).__name__}: {exc}"
            log.append({"url": listing_url, "outcome": "failed", "reason": msg})
            return {"status": "failed", **counts, "log": log, "error": msg}

        listing_html = resp.text
        final_listing_url = str(resp.url)

        # Dedicated zero-AI parser for KarnatikBuzz (Chennai Music Season multi-artist Sabha schedules)
        if "karnatikbuzz.com" in urlsplit(final_listing_url).netloc.lower():
            kb_festivals = extract_karnatikbuzz_festivals(listing_html, final_listing_url, now=now)
            sabha_site_cache: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
            for fest in kb_festivals:
                counts["found"] += 1
                item_url = fest["source_url"]
                existing_sub = store.find_submission_by_source_url(item_url)
                if existing_sub and existing_sub.get("event_id"):
                    # Keep existing festival's schedule & end_date fresh without duplicating
                    if not dry_run:
                        store.update_event(
                            existing_sub["event_id"],
                            {
                                "date": fest["date"],
                                "end_date": fest["end_date"],
                                "is_free": fest["is_free"],
                                "description": fest["description"],
                                "full_description": fest["full_description"],
                                "schedule": fest["schedule"],
                                **({"website_url": fest["website_url"]} if fest.get("official_site") else {}),
                            },
                        )
                    counts["skipped"] += 1
                    log.append({
                        "url": item_url,
                        "outcome": "skipped",
                        "reason": f"updated schedule ({len(fest['schedule'])} sessions) on #{existing_sub['event_id']}",
                    })
                    continue

                venue, area, lat, lng, precision = _locate_event(fest["venue"], fest["area"], None, None, save=not dry_run)
                if not in_chennai(lat, lng):
                    counts["skipped"] += 1
                    log.append({"url": item_url, "outcome": "skipped", "reason": "outside Chennai"})
                    continue

                sabha_img_url, sabha_ticket_url = (None, None)
                if not dry_run and fest.get("official_site"):
                    sabha_img_url, sabha_ticket_url = _enrich_from_sabha_site(
                        client, fest["official_site"], sabha_site_cache
                    )

                event_row: Dict[str, Any] = {
                    "title": fest["title"],
                    "category": fest["category"],
                    "venue": venue,
                    "area": area,
                    "date": fest["date"],
                    "end_date": fest["end_date"],
                    "price": 0,
                    "is_free": fest["is_free"],
                    "description": fest["description"],
                    "full_description": fest["full_description"],
                    "schedule": fest["schedule"],
                    "booking_link": sabha_ticket_url,
                    "website_url": None if _same_url(fest["website_url"], sabha_ticket_url) else fest["website_url"],
                    "lat": lat,
                    "lng": lng,
                }
                review_reasons: List[str] = []
                if precision == "city":
                    review_reasons.append("rough city-centre pin")
                missing = store.missing_to_publish(event_row)
                if missing:
                    review_reasons.append("missing " + ", ".join(missing))
                can_publish = bool(source.get("auto_publish")) and not review_reasons and not missing
                event_row["status"] = "published" if can_publish else "review"

                if dry_run:
                    outcome = "published" if can_publish else "added"
                    counts[outcome] += 1
                    log.append({
                        "url": item_url,
                        "outcome": outcome,
                        "reason": f"[karnatikbuzz] '{event_row['title'][:45]}' ({len(fest['schedule'])} sessions, {area})",
                    })
                    continue

                poster_info = None
                if sabha_img_url:
                    data, p_info, _ = _download_poster(client, sabha_img_url)
                    if data and p_info:
                        event_row["image_url"] = store.upload_poster(data, p_info)
                        if not store.find_submission_by_hash(p_info.sha256):
                            poster_info = p_info

                store.create_event(
                    event_row,
                    source="web_scrape",
                    source_url=item_url,
                    poster=poster_info,
                    extracted_data={
                        "kind": "karnatikbuzz",
                        "source_id": source["id"],
                        "source_name": source["name"],
                        "sabha": fest["sabha"],
                        "festival": fest["festival"],
                        "session_count": len(fest["schedule"]),
                    },
                )
                outcome = "published" if can_publish else "added"
                counts[outcome] += 1
                log.append({
                    "url": item_url,
                    "outcome": outcome,
                    "reason": f"{outcome} (KarnatikBuzz, {len(fest['schedule'])} sessions): {event_row['title'][:55]}",
                })
            return {"status": "done", **counts, "log": log, "error": None}

        # Dedicated zero-AI parser for chennaievent.com (year-round Chennai Carnatic calendar)
        if "chennaievent.com" in urlsplit(final_listing_url).netloc.lower():
            ce_items = extract_chennaievent_listings(listing_html, final_listing_url, now=now)
            for item in ce_items:
                counts["found"] += 1
                item_url = item["source_url"]
                if store.find_submission_by_source_url(item_url) or store.is_url_seen(item_url, SEEN_DAYS):
                    counts["skipped"] += 1
                    log.append({"url": item_url, "outcome": "skipped", "reason": "already seen"})
                    continue

                venue, area, lat, lng, precision = _locate_event(item["venue"], item["area"], None, None, save=not dry_run)
                if not in_chennai(lat, lng):
                    counts["skipped"] += 1
                    log.append({"url": item_url, "outcome": "skipped", "reason": "outside Chennai"})
                    continue

                event_row = {
                    "title": item["title"],
                    "category": item["category"],
                    "venue": venue,
                    "area": area,
                    "date": item["date"],
                    "end_date": item["end_date"],
                    "price": 0,
                    "is_free": item["is_free"],
                    "description": item["description"],
                    "full_description": item["full_description"],
                    "schedule": item["schedule"],
                    "booking_link": None,
                    "website_url": item["website_url"],
                    "lat": lat,
                    "lng": lng,
                }
                matches = store.find_duplicates(event_row, None)
                block = dedupe.blocking_match(matches)
                if block:
                    counts["skipped"] += 1
                    log.append({"url": item_url, "outcome": "skipped", "reason": f"already on the map as #{block['id']}"})
                    continue

                review_reasons = []
                if precision == "city":
                    review_reasons.append("rough city-centre pin")
                missing = store.missing_to_publish(event_row)
                if missing:
                    review_reasons.append("missing " + ", ".join(missing))
                can_publish = bool(source.get("auto_publish")) and not review_reasons and not missing
                event_row["status"] = "published" if can_publish else "review"

                if dry_run:
                    outcome = "published" if can_publish else "added"
                    counts[outcome] += 1
                    sess = f" ({len(item['schedule'])} sessions)" if item.get("schedule") else ""
                    log.append({
                        "url": item_url,
                        "outcome": outcome,
                        "reason": f"[chennaievent] '{event_row['title'][:45]}'{sess} ({area})",
                    })
                    continue

                data, poster_info, _ = _download_poster(client, item.get("image_url"))
                if data and poster_info and not store.find_submission_by_hash(poster_info.sha256):
                    event_row["image_url"] = store.upload_poster(data, poster_info)
                else:
                    poster_info = None

                store.create_event(
                    event_row,
                    source="web_scrape",
                    source_url=item_url,
                    poster=poster_info,
                    extracted_data={
                        "kind": "chennaievent",
                        "source_id": source["id"],
                        "source_name": source["name"],
                    },
                )
                store.mark_url_seen(item_url, source["id"], "published" if can_publish else "added", event_row["title"][:100])
                outcome = "published" if can_publish else "added"
                counts[outcome] += 1
                log.append({
                    "url": item_url,
                    "outcome": outcome,
                    "reason": f"{outcome} (ChennaiEvent): {event_row['title'][:60]}",
                })
            return {"status": "done", **counts, "log": log, "error": None}

        links = _collect_event_links(listing_html, final_listing_url, source.get("link_pattern"))

        # Single-page / inline JSON-LD listing fallback when no sub-links exist.
        if not links:
            inline_nodes = extract_jsonld_events(listing_html)
            if inline_nodes:
                listing_soup = BeautifulSoup(listing_html, "html.parser")
                og_img = _page_og_image(listing_soup, final_listing_url)
                for idx, node in enumerate(inline_nodes[:MAX_LINKS_PER_SOURCE]):
                    item_url = normalize_link(node.get("url")) or f"{final_listing_url}#event-{idx}"
                    counts["found"] += 1
                    if store.find_submission_by_source_url(item_url) or store.is_url_seen(item_url, SEEN_DAYS):
                        counts["skipped"] += 1
                        log.append({"url": item_url, "outcome": "skipped", "reason": "already seen"})
                        continue
                    outcome, reason = _process_structured(
                        node, item_url, og_img, client, source, budget, dry_run, now,
                        soup=listing_soup, page_html=listing_html,
                    )
                    counts[outcome] = counts.get(outcome, 0) + 1
                    log.append({"url": item_url, "outcome": outcome, "reason": reason})
                    if not dry_run:
                        store.mark_url_seen(item_url, source["id"], outcome, reason)
                return {"status": "done", **counts, "log": log, "error": None}

            log.append({"url": final_listing_url, "outcome": "skipped", "reason": "no event links or JSON-LD found"})
            return {"status": "done", **counts, "log": log, "error": None}

        for url in links:
            counts["found"] += 1
            if store.find_submission_by_source_url(url) or store.is_url_seen(url, SEEN_DAYS):
                counts["skipped"] += 1
                log.append({"url": url, "outcome": "skipped", "reason": "already seen"})
                continue

            try:
                page_resp = client.get(url, check_robots=True)
            except RobotsDisallowed as exc:
                counts["skipped"] += 1
                log.append({"url": url, "outcome": "skipped", "reason": str(exc)})
                if not dry_run:
                    store.mark_url_seen(url, source["id"], "skipped", str(exc))
                continue
            except SourceBlocked as exc:
                log.append({"url": url, "outcome": "blocked", "reason": str(exc)})
                return {"status": "blocked", **counts, "log": log, "error": str(exc)}
            except Exception as exc:
                counts["skipped"] += 1
                reason = f"fetch error ({type(exc).__name__})"
                log.append({"url": url, "outcome": "skipped", "reason": reason})
                continue

            page_html = page_resp.text
            final_url = str(page_resp.url)
            soup = BeautifulSoup(page_html, "html.parser")
            og_img = _page_og_image(soup, final_url)
            nodes = extract_jsonld_events(page_html)

            if nodes:
                outcome, reason = _process_structured(
                    nodes[0], final_url, og_img, client, source, budget, dry_run, now,
                    soup=soup, page_html=page_html,
                )
                counts[outcome] = counts.get(outcome, 0) + 1
                log.append({"url": final_url, "outcome": outcome, "reason": reason})
                if not dry_run:
                    store.mark_url_seen(final_url, source["id"], outcome, reason)
                    if final_url != url:
                        store.mark_url_seen(url, source["id"], outcome, reason)
            else:
                outcome, reason, mark_seen = _process_unstructured(
                    page_html, final_url, og_img, client, source, budget, dry_run, now, soup=soup
                )
                if outcome == "deferred":
                    counts["skipped"] += 1
                    log.append({"url": final_url, "outcome": "skipped", "reason": reason})
                    if budget["remaining"] <= 0:
                        break
                else:
                    counts[outcome] = counts.get(outcome, 0) + 1
                    log.append({"url": final_url, "outcome": outcome, "reason": reason})
                    if not dry_run and mark_seen:
                        store.mark_url_seen(final_url, source["id"], outcome, reason)
                        if final_url != url:
                            store.mark_url_seen(url, source["id"], outcome, reason)

        return {"status": "done", **counts, "log": log, "error": None}
    finally:
        if owns_client:
            client.close()


def _is_instagram_url(url: Optional[str]) -> bool:
    if not url:
        return False
    host = urlsplit(url.lower()).netloc.removeprefix("www.")
    return host == "instagram.com" or host.endswith(".instagram.com")


def rescrape_event(
    event: Dict[str, Any],
    *,
    client: Optional[PoliteClient] = None,
    dry_run: bool = False,
    use_vlm: bool = True,
) -> Tuple[Dict[str, Any], List[str]]:
    """Re-fetch an existing event's source page and/or re-read its poster to enrich details.

    Only fills missing or clearly improved fields (prize_pool, website_url, better booking_link,
    paid pricing over a false-free default, contact info, rough city-centre pin). Never wipes
    existing manually edited fields with blanks.
    """
    owns_client = client is None
    client = client or PoliteClient()
    sub = event.get("submission") or {}
    source_url = normalize_link(sub.get("source_url"))

    page_url: Optional[str] = None
    if source_url and not _is_instagram_url(source_url):
        page_url = source_url
    elif event.get("website_url") and not _is_instagram_url(event.get("website_url")):
        page_url = normalize_link(event.get("website_url"))
    elif (
        event.get("booking_link")
        and not _is_instagram_url(event.get("booking_link"))
        and not _is_form_url(event.get("booking_link"))
    ):
        page_url = normalize_link(event.get("booking_link"))

    visible = ""
    ext_booking: Optional[str] = None
    ext_website: Optional[str] = None
    page_prize: Optional[str] = None
    inferred_price: Optional[int] = None
    inferred_free: Optional[bool] = None
    mapped_node: Optional[Dict[str, Any]] = None
    final_page_url = page_url

    try:
        # 1. Re-fetch web page (if any)
        sabha_banner_url: Optional[str] = None
        if source_url and "karnatikbuzz.com" in source_url.lower():
            # Match known official Sabha website from source_url slug or website_url
            m_sabha = re.search(r"#festival-([a-z0-9-]+?)-", source_url.lower())
            sabha_site = None
            if m_sabha:
                for code, site in KNOWN_SABHA_WEBSITES.items():
                    if source_url.lower().split("#festival-", 1)[1].startswith(code + "-"):
                        sabha_site = site
                        break
            if not sabha_site and event.get("website_url") and "karnatikbuzz.com" not in (event.get("website_url") or "").lower():
                sabha_site = normalize_link(event.get("website_url"))
            if sabha_site:
                sabha_banner_url, sabha_ticket = _enrich_from_sabha_site(client, sabha_site)
                ext_website = sabha_site
                if sabha_ticket:
                    ext_booking = sabha_ticket
        elif page_url:
            try:
                resp = client.get(page_url, check_robots=True)
                page_html = resp.text
                final_page_url = str(resp.url)
                soup = BeautifulSoup(page_html, "html.parser")
                visible = _visible_text(page_html, limit=3000)
                nodes = extract_jsonld_events(page_html)
                node = nodes[0] if nodes else {}
                if node:
                    mapped_node = jsonld_to_event(node, final_page_url)
                ext_booking, ext_website = _resolve_event_links(
                    soup, final_page_url, node, page_html=page_html, client=client, dry_run=False
                )
                page_prize = _infer_prize_pool(visible) or (
                    _infer_prize_pool(mapped_node.get("description") or "") if mapped_node else None
                )
                inferred_price, inferred_free = _infer_price_from_text(visible)
            except Exception:
                # Page might be 404/blocked; still proceed to poster VLM read below.
                pass

        # If a Sabha official banner was found and the event has no poster yet, download & upload it
        if sabha_banner_url and not event.get("image_url") and not dry_run:
            b_data, b_info, _ = _download_poster(client, sabha_banner_url)
            if b_data and b_info:
                uploaded_banner = store.upload_poster(b_data, b_info)
                event = {**event, "_sabha_image_url": uploaded_banner}

        # 2. Re-read poster image with VLM (if poster exists and VLM enabled)
        vlm_details: Optional[Dict[str, Any]] = None
        image_url = normalize_link(event.get("image_url"))
        if use_vlm and image_url:
            data, poster_info, _ = _download_poster(client, image_url)
            if data and poster_info:
                details = extract_poster_details(data, filename="rescrape-poster.jpg", context=visible)
                if details.get("backend") != "heuristic":
                    vlm_details = details

        patch: Dict[str, Any] = {}
        if event.get("_sabha_image_url") and not event.get("image_url"):
            patch["image_url"] = event["_sabha_image_url"]
        raw_cur_booking = (event.get("booking_link") or "").strip()
        raw_cur_website = (event.get("website_url") or "").strip()
        cur_booking = normalize_link(raw_cur_booking)
        cur_website = normalize_link(raw_cur_website)
        effective_booking = cur_booking

        # Strip tracking params (?ref=, ?utm_=) on existing links even if no new link is found
        if cur_booking and cur_booking != raw_cur_booking:
            patch["booking_link"] = cur_booking
        if cur_website and cur_website != raw_cur_website:
            patch["website_url"] = cur_website

        # Booking link: fill if missing, or upgrade off an aggregator page URL
        vlm_booking = normalize_link(vlm_details.get("booking_link")) if vlm_details else None
        best_booking = ext_booking or vlm_booking
        if best_booking and (
            not cur_booking
            or (final_page_url and _same_site(cur_booking, final_page_url) and not _same_site(best_booking, final_page_url))
        ):
            patch["booking_link"] = best_booking
            effective_booking = best_booking

        # Official website ('Know more'): prefer non-form off-site website, else fall back
        # to the event's listing page when booking_link is a bare registration form.
        vlm_website = normalize_link(vlm_details.get("website_url")) if vlm_details else None
        if vlm_website and _is_form_url(vlm_website):
            vlm_website = None

        best_website: Optional[str] = None
        for cand in (ext_website, vlm_website):
            if cand and not _is_form_url(cand) and not _same_url(cand, effective_booking):
                # Prefer an off-site official website over the aggregator listing page
                if final_page_url and not _same_site(cand, final_page_url):
                    best_website = cand
                    break
                if best_website is None:
                    best_website = cand

        if not best_website and (
            not effective_booking or _is_form_url(effective_booking)
        ):
            fallback = normalize_link(final_page_url or source_url)
            if fallback and not _is_form_url(fallback) and not _same_url(fallback, effective_booking):
                # Allow non-Instagram pages, or direct Instagram post/reel URLs ("DM for details")
                if not _is_instagram_url(fallback) or any(seg in fallback.lower() for seg in ("/p/", "/reel/", "/reels/")):
                    best_website = fallback

        if best_website and (
            not cur_website
            or (final_page_url and _same_site(cur_website, final_page_url) and not _same_site(best_website, final_page_url))
        ):
            patch["website_url"] = best_website

        # Prize pool: prefer VLM's reading from the poster, else page text regex
        vlm_prize = (vlm_details.get("prize_pool") or "").strip()[:80] if vlm_details else ""
        best_prize = vlm_prize or page_prize
        if best_prize and not (event.get("prize_pool") or "").strip():
            patch["prize_pool"] = best_prize

        # Pricing: fix false-free defaults when poster or page clearly shows paid admission
        cur_price = event.get("price") or 0
        cur_is_free = bool(event.get("is_free"))
        if cur_is_free or cur_price == 0:
            raw_vlm = (vlm_details.get("raw") or {}) if vlm_details else {}
            if vlm_details and raw_vlm.get("ticket_price") and vlm_details.get("price_known", True):
                new_price = vlm_details["price"]
                new_free = bool(vlm_details["isFree"])
                if new_price > 0 or (cur_is_free and not new_free):
                    patch["price"] = new_price
                    patch["is_free"] = new_free
            elif inferred_free is False:
                if (inferred_price or 0) > 0:
                    patch["price"] = inferred_price
                    patch["is_free"] = False
                elif cur_is_free:
                    patch["price"] = 0
                    patch["is_free"] = False

        # Contacts: fill blanks only
        if vlm_details:
            if not event.get("contact_phone"):
                phone = normalize_phone(vlm_details.get("contact_phone"))
                if phone:
                    patch["contact_phone"] = phone
            if not event.get("instagram"):
                ig = normalize_instagram(vlm_details.get("instagram"))
                if ig:
                    patch["instagram"] = ig

        # Location: upgrade rough city-centre pin if VLM found a recognised Chennai venue/area
        is_rough_pin = event.get("location_precision") in ("city", "road") or event.get("lat") is None
        if not is_rough_pin and event.get("lat") is not None and event.get("lng") is not None:
            geo_now = resolve_venue_coordinates(event.get("venue") or "", event.get("area") or "")
            if (
                geo_now["precision"] in ("city", "road")
                and abs(geo_now["lat"] - event["lat"]) < 1e-6
                and abs(geo_now["lng"] - event["lng"]) < 1e-6
            ):
                is_rough_pin = True
        if is_rough_pin and vlm_details:
            if vlm_details.get("venue") or vlm_details.get("area"):
                v2, a2, lat2, lng2, prec2 = _locate_event(
                    vlm_details.get("venue") or event.get("venue"),
                    vlm_details.get("area") or event.get("area"),
                    None,
                    None,
                )
                if prec2 not in ("city", "road") and in_chennai(lat2, lng2):
                    patch.update(venue=v2, area=a2, lat=lat2, lng=lng2)

        # Description: fill if empty, or polish if previously truncated/shouting
        cur_desc = (event.get("description") or "").strip()
        raw_desc = (mapped_node.get("description") if mapped_node else None) or (
            vlm_details.get("description") if vlm_details else None
        )
        effective_desc = cur_desc
        if not cur_desc and raw_desc:
            effective_desc = summarize_description(event.get("title") or "", raw_desc)
            patch["description"] = effective_desc
        elif cur_desc and (cur_desc.endswith("...") or len(cur_desc) > 260 or re.search(r"[A-Z]{8,}", cur_desc)):
            polished = summarize_description(event.get("title") or "", raw_desc or cur_desc)
            if polished and polished != cur_desc:
                effective_desc = polished
                patch["description"] = polished

        # Extended details ('Read more'): fill if empty
        if not (event.get("full_description") or "").strip():
            ext_full = (vlm_details.get("full_description") if vlm_details else None) or (
                format_full_description(event.get("title") or "", mapped_node.get("description") or "", effective_desc)
                if mapped_node
                else None
            )
            if ext_full:
                patch["full_description"] = ext_full

        # Multi-artist schedule: fill if empty and VLM found one
        if not event.get("schedule") and vlm_details and vlm_details.get("schedule"):
            sched = normalize_schedule(vlm_details.get("schedule"))
            if sched:
                patch["schedule"] = sched

        # Drop no-op fields
        patch = {k: v for k, v in patch.items() if event.get(k) != v}
        if not patch or dry_run:
            return event, sorted(patch.keys())

        updated = store.update_event(event["id"], patch)
        return (updated or {**event, **patch}), sorted(patch.keys())
    finally:
        if owns_client:
            client.close()
