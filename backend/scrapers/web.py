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
from backend.classify import classify_event, summarize_description
from backend.contacts import normalize_instagram, normalize_link, normalize_phone
from backend.extractor import extract_poster_details
from backend.geocoder import resolve_venue_coordinates
from backend.posters import InvalidPoster, PosterInfo, inspect_poster
from backend.scrapers import in_chennai, is_over, is_too_far
from backend.scrapers.http import PoliteClient, RobotsDisallowed, SourceBlocked
from backend.scrapers.jsonld import extract_jsonld_events, extract_jsonld_links, jsonld_to_event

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
) -> Tuple[Optional[str], Optional[str], Optional[float], Optional[float], str]:
    """Use explicit JSON-LD coordinates when provided; otherwise run the Chennai geocoder."""
    geo = resolve_venue_coordinates(venue or "", area or "")
    if lat is not None and lng is not None:
        resolved_area = area or geo["area"]
        resolved_venue = venue or geo.get("venue")
        return resolved_venue, resolved_area, lat, lng, "jsonld"
    resolved_venue = geo.get("venue") or venue or None
    resolved_area = geo["area"] if geo["precision"] == "venue" else (area or geo["area"])
    return resolved_venue, resolved_area, geo["lat"], geo["lng"], geo["precision"]


_REGISTER_TEXT = re.compile(
    r"\b(register|book\s*now|book\s*tickets?|buy\s*tickets?|get\s*tickets?|apply\s*now|rsvp|official\s*website|event\s*website)\b",
    re.IGNORECASE,
)
_SHARE_HOSTS = (
    "facebook.com", "fb.com", "twitter.com", "x.com", "linkedin.com",
    "wa.me", "api.whatsapp.com", "whatsapp.com", "t.me", "telegram.me",
    "pinterest.com", "reddit.com", "mailto:", "play.google.com", "apps.apple.com",
)


def _same_site(url_a: str, url_b: str) -> bool:
    ha = urlsplit(url_a).netloc.lower().removeprefix("www.")
    hb = urlsplit(url_b).netloc.lower().removeprefix("www.")
    return bool(ha and hb and ha == hb)


def _is_share_or_social_junk(url: str) -> bool:
    low = url.lower()
    host = urlsplit(low).netloc.removeprefix("www.")
    if any(host == h or host.endswith("." + h) for h in _SHARE_HOSTS if ":" not in h):
        return True
    return any(tok in low for tok in ("/sharer", "/intent/", "share?url=", "whatsapp.com/send"))


def _find_external_booking_link(soup: Optional[BeautifulSoup], page_url: str, node: Dict[str, Any]) -> Optional[str]:
    """Prefer the organiser's direct registration/website link over an aggregator page URL."""
    # 1. Check JSON-LD offers.url if it points off-site
    offers = node.get("offers")
    offer_list = offers if isinstance(offers, list) else ([offers] if isinstance(offers, dict) else [])
    for offer in offer_list:
        if not isinstance(offer, dict):
            continue
        candidate = normalize_link(offer.get("url"))
        if candidate and not _same_site(candidate, page_url) and not _is_share_or_social_junk(candidate):
            return candidate

    if soup is None:
        return None

    # 2. Scan page anchors whose text/aria-label says Register / Book / Official Website
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        label = " ".join(
            filter(None, [a.get_text(" ", strip=True), a.get("aria-label") or "", a.get("title") or ""])
        )
        if not _REGISTER_TEXT.search(label):
            continue
        candidate = normalize_link(urljoin(page_url, href))
        if candidate and not _same_site(candidate, page_url) and not _is_share_or_social_junk(candidate):
            return candidate

    return None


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
        mapped["venue"], mapped["area"], mapped["lat"], mapped["lng"]
    )
    if not in_chennai(lat, lng):
        return "skipped", "outside Chennai"

    category = classify_event(mapped["title"], mapped["description"])
    description = summarize_description(mapped["title"], mapped["description"])
    booking_link = _find_external_booking_link(soup, page_url, node) or mapped["booking_link"]
    data, poster_info, img_err = _download_poster(client, mapped.get("image") or og_image)
    if poster_info and store.find_submission_by_hash(poster_info.sha256):
        return "skipped", "exact poster already on record"

    price = mapped["price"]
    is_free = mapped["is_free"]
    price_known = mapped.get("price_known", True)
    contact_phone = None
    instagram = None
    vlm_raw = None

    # Fill missing price from page text first (zero AI cost).
    visible = _visible_text(page_html, limit=3000) if page_html else ""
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
    needs_vlm_fill = (not price_known) or (precision == "city")
    if needs_vlm_fill and data and poster_info and budget["remaining"] > 0 and not dry_run:
        budget["remaining"] -= 1
        details = extract_poster_details(data, filename="web-poster.jpg", context=visible)
        if details.get("backend") != "heuristic":
            vlm_raw = details.get("raw")
            raw_dict = vlm_raw if isinstance(vlm_raw, dict) else {}
            if not price_known and raw_dict.get("ticket_price"):
                price = details["price"]
                is_free = details["isFree"]
                price_known = True
                flags = [f for f in flags if f != "price_unknown"]
            if precision == "city" and (details.get("venue") or details.get("area")):
                v2, a2, lat2, lng2, prec2 = _locate_event(
                    details.get("venue") or venue, details.get("area") or area, None, None
                )
                if prec2 != "city" and in_chennai(lat2, lng2):
                    venue, area, lat, lng, precision = v2, a2, lat2, lng2, prec2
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
        "description": description,
        "booking_link": booking_link,
        "contact_phone": contact_phone,
        "instagram": instagram,
        "lat": lat,
        "lng": lng,
    }

    review_reasons: List[str] = list(flags)
    if precision == "city":
        review_reasons.append("rough city-centre pin")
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

    can_publish = bool(source.get("auto_publish")) and not review_reasons and not missing
    event["status"] = "published" if can_publish else "review"

    if dry_run:
        tag = "would publish" if can_publish else "would review: " + "; ".join(review_reasons or ["auto-publish off"])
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
            **({"vlm_fill": vlm_raw} if vlm_raw else {}),
        },
    )
    if can_publish:
        return "published", f"published (JSON-LD): {event['title'][:60]}"
    why = "; ".join(review_reasons) if review_reasons else "auto-publish off"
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

    venue, area, lat, lng, precision = _locate_event(details.get("venue"), details.get("area"), None, None)
    if not in_chennai(lat, lng):
        return "skipped", "outside Chennai", True

    event: Dict[str, Any] = {
        "title": details["title"][:200],
        "category": details["category"],
        "venue": venue or "Chennai, Tamil Nadu",
        "area": area or "Chennai",
        "date": details["date"],
        "end_date": details.get("end_date"),
        "price": details["price"],
        "is_free": details["isFree"],
        "description": details["description"],
        "booking_link": (
            normalize_link(details.get("booking_link"))
            or _find_external_booking_link(soup, page_url, {})
            or page_url
        ),
        "contact_phone": normalize_phone(details.get("contact_phone")),
        "instagram": normalize_instagram(details.get("instagram")),
        "lat": lat,
        "lng": lng,
        "status": "review",  # Unstructured poster reads ALWAYS go to review
    }

    matches = store.find_duplicates(event, poster_info.fingerprint)
    block = dedupe.blocking_match(matches)
    if block:
        return "skipped", f"already on the map as #{block['id']}", True

    review_reasons = ["no structured data (VLM read)"]
    if details.get("needs_review"):
        review_reasons.extend(details["needs_review"])
    if precision == "city":
        review_reasons.append("rough city-centre pin")
    if matches:
        review_reasons.append("possible duplicate of " + ", ".join(f"#{m['id']}" for m in matches[:3]))

    if dry_run:
        return "added", f"[vlm] '{event['title'][:45]}' -> would review ({'; '.join(review_reasons)})", False

    event["image_url"] = store.upload_poster(data, poster_info)
    raw = details.get("raw") if isinstance(details.get("raw"), dict) else {}
    store.create_event(
        event,
        source="web_scrape",
        source_url=page_url,
        poster=poster_info,
        extracted_data={
            **raw,
            "kind": "web_vlm",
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
