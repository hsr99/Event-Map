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
from backend.confidence import assess
from backend.contacts import normalize_instagram, normalize_link, normalize_phone
from backend.extractor import extract_poster_details
from backend.geocoder import choose_area
from backend.places import pin_venue
from backend.posters import InvalidPoster, PosterInfo, inspect_poster
from backend.qr import apply_qr
from backend.scrapers import in_chennai, is_over, is_too_far
from backend.scrapers.http import PoliteClient, RobotsDisallowed, SourceBlocked
from backend.scrapers.jsonld import (
    extract_jsonld_events,
    extract_jsonld_links,
    find_event_links as _find_event_links,
    infer_prize_pool as _infer_prize_pool,
    is_form_url as _is_form_url,
    jsonld_to_event,
    same_site as _same_site,
    same_url as _same_url,
)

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
    ext_booking, website_url = _find_event_links(soup, page_url, node)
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
            raw_dict = vlm_raw if isinstance(vlm_raw, dict) else {}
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

    ext_booking, ext_website = _find_event_links(soup, page_url, {})
    booking_link = normalize_link(details.get("booking_link")) or ext_booking or page_url
    website_url = normalize_link(details.get("website_url")) or ext_website
    if booking_link and _is_form_url(booking_link) and not website_url:
        fallback = normalize_link(page_url)
        if fallback and not _is_form_url(fallback):
            website_url = fallback
    if _same_url(website_url, booking_link):
        website_url = None

    prize_pool = (details.get("prize_pool") or "").strip()[:80] or _infer_prize_pool(context_text)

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
        "description": details["description"],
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
        if page_url:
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
                ext_booking, ext_website = _find_event_links(soup, final_page_url, node)
                page_prize = _infer_prize_pool(visible) or (
                    _infer_prize_pool(mapped_node.get("description") or "") if mapped_node else None
                )
                inferred_price, inferred_free = _infer_price_from_text(visible)
            except Exception:
                # Page might be 404/blocked; still proceed to poster VLM read below.
                pass

        # 2. Re-read poster image with VLM (if poster exists)
        vlm_details: Optional[Dict[str, Any]] = None
        image_url = normalize_link(event.get("image_url"))
        if image_url:
            data, poster_info, _ = _download_poster(client, image_url)
            if data and poster_info:
                details = extract_poster_details(data, filename="rescrape-poster.jpg", context=visible)
                if details.get("backend") != "heuristic":
                    vlm_details = details

        patch: Dict[str, Any] = {}
        cur_booking = normalize_link(event.get("booking_link"))
        cur_website = normalize_link(event.get("website_url"))
        effective_booking = cur_booking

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

        # Description: fill if empty
        if not (event.get("description") or "").strip():
            raw_desc = (vlm_details.get("description") if vlm_details else None) or (
                mapped_node.get("description") if mapped_node else None
            )
            if raw_desc:
                patch["description"] = summarize_description(event.get("title") or "", raw_desc)

        # Drop no-op fields
        patch = {k: v for k, v in patch.items() if event.get(k) != v}
        if not patch or dry_run:
            return event, sorted(patch.keys())

        updated = store.update_event(event["id"], patch)
        return (updated or {**event, **patch}), sorted(patch.keys())
    finally:
        if owns_client:
            client.close()
