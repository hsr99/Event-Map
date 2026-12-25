"""
backend/main.py - FastAPI server for the Chennai Event Map.

Run from the repo root:
    uvicorn backend.main:app --reload --port 8000

Visitors read published events straight from Supabase; this API handles the
things that need secrets or validation: poster extraction, submissions (which
land in the review queue), reports, and the admin review desk (/api/admin/*,
protected by ADMIN_TOKEN).
"""
import hashlib
import hmac
import html
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

from backend import dedupe, store
from backend.classify import normalize_schedule
from backend.confidence import assess
from backend.contacts import normalize_instagram, normalize_link, normalize_phone
from backend.places import remember_venue
from backend.extractor import extract_poster_details
from backend.geocoder import choose_area, resolve_venue_coordinates
from backend.posters import MAX_POSTER_BYTES, InvalidPoster, inspect_poster
from backend.ratelimit import client_ip, enforce, limiter
from backend.scrapers import runs as scrape_runs
from backend.scrapers.web import rescrape_event

app = FastAPI(
    title="Gathr Chennai Event Map API",
    description="Poster extraction, event submissions, reports and review for the Chennai Event Map.",
    version="2.1.0",
)

# Comma-separated list of sites allowed to call this API from a browser.
DEFAULT_ORIGINS = "http://localhost:5173,http://localhost:5179,http://127.0.0.1:5173"
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)

# Rough box around greater Chennai; pins outside it are almost certainly typos.
LAT_RANGE = (12.4, 13.6)
LNG_RANGE = (79.6, 80.6)

# Poster reading uses the free vision-model quota: cap it per visitor and overall,
# so one script can't use it all up. Submissions and reports are capped per visitor.
# "Per visitor" means per IP address, and mobile networks put many people behind
# one address, so these only stop floods; the overall cap protects the quota.
READS_PER_VISITOR = (40, 15 * 60)    # 40 reads per 15 minutes
READS_OVERALL = (200, 60 * 60)       # 200 reads per hour across everyone
SUBMITS_PER_VISITOR = (40, 60 * 60)
REPORTS_PER_VISITOR = (40, 60 * 60)
SLOW_DOWN = "Too many requests from your connection. Please wait a few minutes and try again."


def reading_allowed() -> bool:
    return limiter.allow("reads:all", *READS_OVERALL)


@app.exception_handler(store.StoreNotConfigured)
async def store_not_configured(_: Request, exc: store.StoreNotConfigured):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def read_poster(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_POSTER_BYTES + 1)
    try:
        inspect_poster(data)
    except InvalidPoster as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return data


def clean_text(value: Optional[str], field: str, max_len: int, required: bool = False) -> str:
    text = (value or "").strip()
    if required and not text:
        raise HTTPException(status_code=422, detail=f"{field} is required.")
    if len(text) > max_len:
        raise HTTPException(status_code=422, detail=f"{field} must be at most {max_len} characters.")
    return text


def parse_datetime(value: Optional[str], field: str, required: bool = False) -> Optional[str]:
    text = (value or "").strip()
    if not text:
        if required:
            raise HTTPException(status_code=422, detail=f"{field} is required.")
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field} must be an ISO date-time.") from exc
    if parsed.tzinfo is None:
        text += "+05:30"  # form inputs are Chennai local time
    return text


def check_link(value: Optional[str], field: str = "Booking link") -> str:
    link = clean_text(value, field, 500)
    if not link:
        return link
    fixed = normalize_link(link)  # 'bit.ly/xyz' -> 'https://bit.ly/xyz'
    if not fixed:
        raise HTTPException(status_code=422, detail=f"{field} must be a web address, e.g. https://...")
    return fixed


def check_category(value: Optional[str]) -> Optional[str]:
    category = (value or "").strip()
    if category and category not in store.CATEGORIES:
        raise HTTPException(status_code=422, detail="Unknown category.")
    return category or None


def locate(venue: Optional[str], area: Optional[str]) -> Tuple[Optional[str], Optional[str], Dict[str, Any]]:
    """Pin a venue/area. Returns (venue, area, geo); geo is {} when there's nothing to go on."""
    if not venue and not area:
        return venue or None, area or None, {}
    geo = resolve_venue_coordinates(venue or "", area or "")
    venue = geo.get("venue") or venue or None
    return venue, choose_area(area, geo), geo


def from_extraction(details: Dict[str, Any]) -> Dict[str, Any]:
    """The extracted fields we can trust: things the model actually read off the poster.

    The extractor fills gaps with guesses (today's date, a title from the
    filename); those are dropped here so they're left blank for review instead.
    """
    if details.get("backend") == "heuristic":
        return {}
    raw = details.get("raw") or {}
    out: Dict[str, Any] = {}
    if raw.get("event_name"):
        out["title"] = details["title"][:200]
    if raw.get("category"):
        out["category"] = details["category"]
    if raw.get("date"):
        out["date"], out["end_date"] = details["date"], details.get("end_date")
    for key in ("venue", "area", "description", "full_description", "prize_pool"):
        if details.get(key):
            out[key] = details[key]
    if details.get("schedule"):
        sched = normalize_schedule(details.get("schedule"))
        if sched:
            out["schedule"] = sched
    if details.get("price_known"):
        out["price"], out["is_free"] = details["price"], details["is_free"]
    for key, clean in (("booking_link", normalize_link), ("website_url", normalize_link),
                       ("contact_phone", normalize_phone), ("instagram", normalize_instagram)):
        value = clean(details.get(key))
        if value:
            out[key] = value
    if out.get("website_url") and out.get("booking_link"):
        if out["website_url"].rstrip("/").lower() == out["booking_link"].rstrip("/").lower():
            out.pop("website_url", None)
    return out


def check_phone(value: Optional[str]) -> Optional[str]:
    if not (value or "").strip():
        return None
    phone = normalize_phone(value)
    if not phone:
        raise HTTPException(status_code=422, detail="That phone number doesn't look right. Use a 10-digit number.")
    return phone


def check_instagram(value: Optional[str]) -> Optional[str]:
    if not (value or "").strip():
        return None
    handle = normalize_instagram(value)
    if not handle:
        raise HTTPException(status_code=422, detail="That Instagram handle doesn't look right, e.g. @chennaigigs.")
    return handle


def already_there(status: Optional[str]) -> str:
    if status in ("published", "review"):
        return dedupe.duplicate_message({"status": status})
    return "This poster has already been submitted."


def describe_missing(fields) -> str:
    """['venue', 'area', 'date', 'lat', 'lng'] -> 'date, venue and map pin'."""
    names = []
    for f in ("title", "date", "venue", "area", "category", "lat", "lng"):
        if f not in fields:
            continue
        if f == "area" and "venue" in fields:
            continue  # implied by the venue
        name = "map pin" if f in ("lat", "lng") else f
        if name not in names:
            names.append(name)
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# --------------------------------------------------------------------------- #
# Root index (clickable endpoint directory)
# --------------------------------------------------------------------------- #
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def api_index():
    """Clickable list of all API endpoints; direct-navigates GET routes and opens others in /docs."""
    method_colors = {
        "GET": "#2dd4bf",
        "POST": "#eab308",
        "PATCH": "#38bdf8",
        "PUT": "#38bdf8",
        "DELETE": "#f43f5e",
    }

    public_rows, admin_rows = [], []
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        methods = sorted(m for m in (route.methods or set()) if m not in ("HEAD", "OPTIONS"))
        doc = (route.description or route.summary or "").strip().splitlines()
        desc = doc[0] if doc else ""
        is_admin = route.path.startswith("/api/admin")
        for method in methods:
            can_open_directly = method == "GET" and "{" not in route.path and not is_admin
            href = route.path if can_open_directly else f"/docs#/default/{route.unique_id}"
            hint = "Open" if can_open_directly else "Try in /docs"
            color = method_colors.get(method, "#a1a1aa")
            row_html = (
                f'<a class="row" href="{html.escape(href)}">'
                f'<span class="method" style="color:{color};border-color:{color}44">{html.escape(method)}</span>'
                f'<span class="path">{html.escape(route.path)}</span>'
                f'<span class="desc">{html.escape(desc)}</span>'
                f'<span class="hint">{hint} &rarr;</span>'
                f"</a>"
            )
            (admin_rows if is_admin else public_rows).append(row_html)

    docs_rows = [
        '<a class="row" href="/docs"><span class="method" style="color:#2dd4bf;border-color:#2dd4bf44">GET</span>'
        '<span class="path">/docs</span><span class="desc">Interactive Swagger UI</span><span class="hint">Open &rarr;</span></a>',
        '<a class="row" href="/redoc"><span class="method" style="color:#2dd4bf;border-color:#2dd4bf44">GET</span>'
        '<span class="path">/redoc</span><span class="desc">ReDoc API reference</span><span class="hint">Open &rarr;</span></a>',
        '<a class="row" href="/openapi.json"><span class="method" style="color:#2dd4bf;border-color:#2dd4bf44">GET</span>'
        '<span class="path">/openapi.json</span><span class="desc">OpenAPI schema (JSON)</span><span class="hint">Open &rarr;</span></a>',
    ]

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link rel="icon" href="data:," />
  <title>{html.escape(app.title)}</title>
  <style>
    body {{ margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; background: #0b0d10; color: #eceae4; }}
    main {{ max-width: 860px; margin: 0 auto; padding: 48px 20px 72px; }}
    h1 {{ margin: 0 0 6px; font-size: 26px; letter-spacing: -0.02em; }}
    .sub {{ margin: 0 0 32px; color: #9ca3af; font-size: 14px; }}
    h2 {{ margin: 28px 0 10px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.14em; color: #9ca3af; }}
    .list {{ display: flex; flex-direction: column; border: 1px solid #22262e; border-radius: 10px; overflow: hidden; }}
    .row {{ display: grid; grid-template-columns: 74px minmax(180px, auto) 1fr auto; gap: 14px; align-items: center;
            padding: 12px 16px; text-decoration: none; color: inherit; background: #12151b; border-bottom: 1px solid #1d2129; }}
    .row:last-child {{ border-bottom: none; }}
    .row:hover {{ background: #181c24; }}
    .method {{ font-family: ui-monospace, SFMono-Regular, monospace; font-size: 11px; font-weight: 700;
               text-align: center; padding: 3px 6px; border: 1px solid; border-radius: 5px; }}
    .path {{ font-family: ui-monospace, SFMono-Regular, monospace; font-size: 14px; color: #f8fafc; }}
    .desc {{ font-size: 13px; color: #9ca3af; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .hint {{ font-size: 12px; color: #6b7280; white-space: nowrap; }}
    .row:hover .hint {{ color: #2dd4bf; }}
    @media (max-width: 640px) {{
      .row {{ grid-template-columns: 64px 1fr auto; }}
      .desc {{ display: none; }}
    }}
  </style>
</head>
<body>
  <main>
    <h1>{html.escape(app.title)}</h1>
    <p class="sub">v{html.escape(app.version)} &middot; Click any endpoint to open it or jump to its interactive form in Swagger UI.</p>
    <h2>Public Endpoints</h2>
    <div class="list">{"".join(public_rows)}</div>
    <h2>Admin Endpoints (Bearer ADMIN_TOKEN)</h2>
    <div class="list">{"".join(admin_rows)}</div>
    <h2>Documentation</h2>
    <div class="list">{"".join(docs_rows)}</div>
  </main>
</body>
</html>"""


# --------------------------------------------------------------------------- #
# Public routes
# --------------------------------------------------------------------------- #
@app.get("/api/health")
def health_check():
    return {"status": "ok", "storage_configured": store.is_configured()}


@app.get("/api/events")
def list_events(
    category: Optional[str] = Query(None, description="Category filter (concerts, tech-events, ...)"),
    area: Optional[str] = Query(None, description="Chennai area filter"),
    is_free: Optional[bool] = Query(None, description="Only free (true) or ticketed (false) events"),
    q: Optional[str] = Query(None, max_length=100, description="Search title, venue, area, description"),
):
    """Published events, soonest first."""
    return store.list_events(category=category, area=area, is_free=is_free, query=q)


@app.get("/api/events/{event_id}")
def get_event(event_id: int):
    event = store.get_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    return event


@app.post("/api/extract")
async def extract_poster(request: Request, poster: UploadFile = File(...)):
    """Read a poster with the vision models and return suggested form values. Stores nothing.

    Fields the model couldn't read come back blank and are listed in `needs_review`.
    """
    enforce(request, "read", *READS_PER_VISITOR, SLOW_DOWN)
    data = await read_poster(poster)
    if not reading_allowed():
        raise HTTPException(status_code=503, detail="Poster reading is busy right now. Fill in the details by hand, or try again later.")
    details = await run_in_threadpool(extract_poster_details, data, poster.filename or "")
    found = from_extraction(details)

    venue, area, geo = locate(found.get("venue"), found.get("area"))
    result = {
        "title": found.get("title", ""),
        "category": found.get("category", ""),
        "date": found.get("date", ""),
        "end_date": found.get("end_date"),
        "venue": venue or "",
        "area": area or "",
        "description": found.get("description", ""),
        "full_description": found.get("full_description") or "",
        "schedule": found.get("schedule") or [],
        "booking_link": found.get("booking_link", ""),
        "website_url": found.get("website_url", ""),
        "prize_pool": found.get("prize_pool", ""),
        "contact_phone": found.get("contact_phone", ""),
        "instagram": found.get("instagram", ""),
        "needs_review": details.get("needs_review", []),
        "backend": details.get("backend"),
        "lat": geo.get("lat"),
        "lng": geo.get("lng"),
        "location_precision": geo.get("precision"),
    }
    if "price" in found:
        result.update(price=found["price"], is_free=found["is_free"], isFree=found["is_free"])
    return result


@app.post("/api/submit", status_code=201)
async def submit_event(
    request: Request,
    poster: Optional[UploadFile] = File(None),
    title: Optional[str] = Form(""),
    category: Optional[str] = Form(""),
    venue: Optional[str] = Form(""),
    area: Optional[str] = Form(""),
    date: Optional[str] = Form(""),
    end_date: Optional[str] = Form(""),
    price: Optional[str] = Form(""),
    is_free: Optional[str] = Form(""),
    description: Optional[str] = Form(""),
    booking_link: Optional[str] = Form(""),
    website_url: Optional[str] = Form(""),
    prize_pool: Optional[str] = Form(""),
    contact_phone: Optional[str] = Form(""),
    instagram: Optional[str] = Form(""),
    contact: Optional[str] = Form(""),
):
    """Submit an event. A poster on its own is enough: blank fields are read from it.

    Everything is saved as 'review' and appears on the site once approved.
    """
    enforce(request, "submit", *SUBMITS_PER_VISITOR, SLOW_DOWN)
    price_text = (price or "").strip()
    price_value: Optional[int] = None
    if price_text:
        try:
            price_value = int(float(price_text))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Price must be a number.") from exc
        if price_value < 0:
            raise HTTPException(status_code=422, detail="Price can't be negative.")
    free = (is_free or "").strip().lower() in ("true", "1", "on", "yes")

    event: Dict[str, Any] = {
        "title": clean_text(title, "Title", 200) or None,
        "category": check_category(category),
        "venue": clean_text(venue, "Venue", 200) or None,
        "area": clean_text(area, "Area", 100) or None,
        "date": parse_datetime(date, "Date"),
        "end_date": parse_datetime(end_date, "End date"),
        "description": clean_text(description, "Description", 2000),
        "booking_link": check_link(booking_link),
        "website_url": check_link(website_url, "Official website") or None,
        "prize_pool": clean_text(prize_pool, "Prize pool", 80) or None,
        "contact_phone": check_phone(contact_phone),
        "instagram": check_instagram(instagram),
        "status": "review",
    }
    contact_text = clean_text(contact, "Contact", 200)

    data = poster_info = None
    candidates = None
    if poster and poster.filename:
        data = await read_poster(poster)
        poster_info = inspect_poster(data)
        existing = store.find_submission_by_hash(poster_info.sha256)
        if existing:
            raise HTTPException(status_code=409, detail=already_there(existing.get("status")))
        # A resized or re-saved copy of a poster we already have: stop before reading it again.
        candidates = store.dedupe_candidates()
        early = dedupe.blocking_match(dedupe.find_matches(event, poster_info.fingerprint, candidates))
        if early:
            raise HTTPException(status_code=409, detail=dedupe.duplicate_message(early))
    elif not (event["title"] and event["date"] and event["venue"]):
        raise HTTPException(status_code=422, detail="Add a poster, or fill in the event title, date and venue.")

    # Read whatever the submitter left blank off the poster.
    extracted_raw = None
    found: Dict[str, Any] = {}
    gaps = [k for k in ("title", "category", "venue", "area", "date") if not event[k]]
    # If reading is over its overall cap, save anyway: the gaps get filled in review.
    if poster_info and (gaps or (price_value is None and not free)) and reading_allowed():
        details = await run_in_threadpool(extract_poster_details, data, poster.filename or "")
        extracted_raw = details.get("raw")
        found = from_extraction(details)
        for key in ("title", "category", "venue", "area", "date", "end_date", "description",
                    "full_description", "schedule", "booking_link", "website_url", "prize_pool",
                    "contact_phone", "instagram"):
            if not event.get(key) and found.get(key):
                event[key] = found[key]

    if free:
        event["price"], event["is_free"] = 0, True
    elif price_value is not None:
        event["price"], event["is_free"] = price_value, price_value == 0
    elif "price" in found:
        event["price"], event["is_free"] = found["price"], found["is_free"]
    else:
        event["price"], event["is_free"] = 0, False  # unknown, not free

    event["venue"], event["area"], geo = locate(event["venue"], event["area"])
    event["lat"], event["lng"] = geo.get("lat"), geo.get("lng")

    # Same poster for the same day, now that we know the date. Lookalikes with a
    # different poster or date still go through; they're flagged on the review page.
    if poster_info:
        match = dedupe.blocking_match(dedupe.find_matches(event, poster_info.fingerprint, candidates or []))
        if match:
            raise HTTPException(status_code=409, detail=dedupe.duplicate_message(match))
        event["image_url"] = store.upload_poster(data, poster_info)

    matches = dedupe.find_matches(event, poster_info.fingerprint if poster_info else None,
                                  candidates if candidates is not None else store.dedupe_candidates())
    extracted_raw = {
        **(extracted_raw if isinstance(extracted_raw, dict) else {}),
        "confidence": assess(event, precision=geo.get("precision") or "city", duplicates=matches,
                             weekday=(extracted_raw or {}).get("weekday")),
    }

    try:
        created = store.create_event(
            event,
            source="web_form",
            poster=poster_info,
            extracted_data=extracted_raw,
            submitter_contact=contact_text,
        )
    except store.DuplicatePoster as exc:
        raise HTTPException(status_code=409, detail=already_there(None)) from exc

    missing = [f for f in store.missing_to_publish(event) if f not in ("lat", "lng")]
    message = "Thanks! Your event will appear on the map once it's reviewed."
    if missing:
        message += f" We couldn't read the {describe_missing(missing)} from the poster, so we'll fill that in during review."
    return {"id": created["id"], "status": created["status"], "missing": missing, "message": message}


@app.get("/api/venues")
def list_venues():
    """Verified Chennai venues, for autocomplete."""
    return store.list_venues()


@app.post("/api/reports", status_code=201)
def report_event(request: Request, event_id: int = Form(...), reason: str = Form(...)):
    """Flag an event as spam or inaccurate."""
    enforce(request, "report", *REPORTS_PER_VISITOR, SLOW_DOWN)
    if not store.get_event(event_id):
        raise HTTPException(status_code=404, detail="Event not found")
    ip = client_ip(request)
    salt = os.environ.get("REPORT_IP_SALT", "jarvis")
    ip_hash = hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest() if ip else ""
    report_id = store.insert_report(event_id, clean_text(reason, "Reason", 1000, required=True), ip_hash)
    return {"status": "ok", "report_id": report_id, "message": "Report received"}


# --------------------------------------------------------------------------- #
# Admin review desk (Authorization: Bearer <ADMIN_TOKEN>)
# --------------------------------------------------------------------------- #
MIN_ADMIN_TOKEN = 16
ADMIN_FAILS_PER_IP = (5, 15 * 60)  # lock an IP for 15 minutes after 5 wrong passwords


def require_admin(request: Request, authorization: Optional[str] = Header(None)) -> None:
    expected = os.environ.get("ADMIN_TOKEN", "")
    if len(expected) < MIN_ADMIN_TOKEN:
        raise HTTPException(
            status_code=503,
            detail=f"Admin access isn't set up. Set ADMIN_TOKEN ({MIN_ADMIN_TOKEN}+ characters) on the server.",
        )
    key = f"admin_fail:{client_ip(request)}"
    if not limiter.peek_allowed(key, *ADMIN_FAILS_PER_IP):
        raise HTTPException(
            status_code=429,
            detail="Too many wrong admin password attempts. Please wait 15 minutes and try again.",
        )
    given = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), expected.encode()):
        limiter.allow(key, *ADMIN_FAILS_PER_IP)
        raise HTTPException(status_code=401, detail="Wrong admin password.")


def with_location_note(event: Dict[str, Any]) -> Dict[str, Any]:
    """How sure the pin is: 'venue' (exact), 'area', 'city' (centre of Chennai), 'manual' or None."""
    if event.get("lat") is None or event.get("lng") is None:
        event["location_precision"] = None
        return event
    if not event.get("venue") and not event.get("area"):
        event["location_precision"] = "manual"
        return event
    geo = resolve_venue_coordinates(event.get("venue") or "", event.get("area") or "")
    same_pin = abs(geo["lat"] - event["lat"]) < 1e-6 and abs(geo["lng"] - event["lng"]) < 1e-6
    event["location_precision"] = geo["precision"] if same_pin else "manual"
    return event


class EventEdit(BaseModel):
    title: Optional[str] = None
    category: Optional[str] = None
    venue: Optional[str] = None
    area: Optional[str] = None
    date: Optional[str] = None
    end_date: Optional[str] = None
    price: Optional[int] = None
    is_free: Optional[bool] = None
    description: Optional[str] = None
    full_description: Optional[str] = None
    schedule: Optional[List[Dict[str, Any]]] = None
    booking_link: Optional[str] = None
    website_url: Optional[str] = None
    prize_pool: Optional[str] = None
    contact_phone: Optional[str] = None
    instagram: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    is_featured: Optional[bool] = None


class StatusChange(BaseModel):
    status: str


def admin_event_or_404(event_id: int) -> Dict[str, Any]:
    event = store.get_admin_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    return event


@app.get("/api/admin/session", dependencies=[Depends(require_admin)])
def admin_session():
    """Lets the review page check a password before showing anything."""
    return {"ok": True}


@app.get("/api/admin/events", dependencies=[Depends(require_admin)])
def admin_list_events(status: str = Query("review")):
    if status not in store.STATUSES:
        raise HTTPException(status_code=422, detail="Unknown status.")
    return [with_location_note(e) for e in store.list_admin_events(status)]


@app.patch("/api/admin/events/{event_id}", dependencies=[Depends(require_admin)])
def admin_edit_event(event_id: int, edit: EventEdit):
    current = admin_event_or_404(event_id)
    given = edit.model_dump(exclude_unset=True)
    fields: Dict[str, Any] = {}

    if "title" in given:
        fields["title"] = clean_text(given["title"], "Title", 200) or None
    if "category" in given:
        fields["category"] = check_category(given["category"])
    if "venue" in given:
        fields["venue"] = clean_text(given["venue"], "Venue", 200) or None
    if "area" in given:
        fields["area"] = clean_text(given["area"], "Area", 100) or None
    if "date" in given:
        fields["date"] = parse_datetime(given["date"], "Date")
    if "end_date" in given:
        fields["end_date"] = parse_datetime(given["end_date"], "End date")
    if "description" in given:
        fields["description"] = clean_text(given["description"], "Description", 2000)
    if "full_description" in given:
        fields["full_description"] = clean_text(given["full_description"], "Full details", 6000) or None
    if "schedule" in given:
        fields["schedule"] = normalize_schedule(given["schedule"]) if given["schedule"] else None
    if "booking_link" in given:
        fields["booking_link"] = check_link(given["booking_link"])
    if "website_url" in given:
        fields["website_url"] = check_link(given["website_url"], "Official website") or None
    if "prize_pool" in given:
        fields["prize_pool"] = clean_text(given["prize_pool"], "Prize pool", 80) or None
    if "contact_phone" in given:
        fields["contact_phone"] = check_phone(given["contact_phone"])
    if "instagram" in given:
        fields["instagram"] = check_instagram(given["instagram"])
    if "is_featured" in given:
        fields["is_featured"] = bool(given["is_featured"])
    if "price" in given or "is_free" in given:
        price = given.get("price", current.get("price")) or 0
        if price < 0:
            raise HTTPException(status_code=422, detail="Price can't be negative.")
        free = bool(given["is_free"]) if "is_free" in given else (price == 0)
        fields["price"], fields["is_free"] = (0, True) if free else (price, False)

    if "lat" in given or "lng" in given:
        lat, lng = given.get("lat"), given.get("lng")
        if lat is None or lng is None:
            fields["lat"] = fields["lng"] = None
        elif not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LNG_RANGE[0] <= lng <= LNG_RANGE[1]):
            raise HTTPException(status_code=422, detail="That pin is outside Chennai.")
        else:
            fields["lat"], fields["lng"] = lat, lng
            moved = (lat, lng) != (current.get("lat"), current.get("lng"))
            if moved:  # remember a corrected pin, so this venue is right next time
                remember_venue(fields.get("venue", current.get("venue")),
                               fields.get("area", current.get("area")), lat, lng, verified=True)
    elif "venue" in fields or "area" in fields:
        # Place changed and no pin given: re-pin from the new venue/area.
        venue = fields.get("venue", current.get("venue"))
        area = fields.get("area", current.get("area"))
        venue, area, geo = locate(venue, area)
        fields.update(venue=venue, area=area, lat=geo.get("lat"), lng=geo.get("lng"))

    if current["status"] == "published":
        merged = {**current, **fields}
        missing = store.missing_to_publish(merged)
        if missing:
            raise HTTPException(status_code=422, detail=f"A live event needs a {describe_missing(missing)}. Hide it first to clear these.")

    return with_location_note(store.update_event(event_id, fields))


@app.post("/api/admin/events/{event_id}/status", dependencies=[Depends(require_admin)])
def admin_set_status(event_id: int, change: StatusChange):
    if change.status not in store.STATUSES:
        raise HTTPException(status_code=422, detail="Unknown status.")
    event = admin_event_or_404(event_id)
    if change.status == "published":
        missing = store.missing_to_publish(event)
        if missing:
            raise HTTPException(status_code=422, detail=f"Fill in the {describe_missing(missing)} before publishing.")
    store.set_status(event_id, change.status)
    return with_location_note(admin_event_or_404(event_id))


@app.post("/api/admin/events/{event_id}/poster", dependencies=[Depends(require_admin)])
async def admin_upload_event_poster(event_id: int, poster: UploadFile = File(...)):
    """Upload or replace the poster image for an existing event."""
    admin_event_or_404(event_id)
    data = await read_poster(poster)
    poster_info = inspect_poster(data)
    updated = await run_in_threadpool(store.attach_event_poster, event_id, data, poster_info)
    return with_location_note(updated)


@app.post("/api/admin/events/{event_id}/rescrape", dependencies=[Depends(require_admin)])
async def admin_rescrape_event(event_id: int):
    """Re-fetch an event's source page and/or re-read its poster to fill missing details."""
    current = with_location_note(admin_event_or_404(event_id))
    updated, changed = await run_in_threadpool(rescrape_event, current)
    return {"event": with_location_note(updated), "updated_fields": changed}


@app.delete("/api/admin/events/{event_id}", dependencies=[Depends(require_admin)])
def admin_delete_event(event_id: int):
    if not store.delete_event(event_id):
        raise HTTPException(status_code=404, detail="Event not found")
    return {"ok": True}


# --------------------------------------------------------------------------- #
# Admin scraping controls (Sources, Runs, Scrape now, Local helper status)
# --------------------------------------------------------------------------- #
class SourceCreate(BaseModel):
    kind: str
    name: str
    target: str
    link_pattern: Optional[str] = None
    enabled: bool = False
    auto_publish: bool = False
    notes: Optional[str] = None


class SourceEdit(BaseModel):
    name: Optional[str] = None
    target: Optional[str] = None
    link_pattern: Optional[str] = None
    enabled: Optional[bool] = None
    auto_publish: Optional[bool] = None
    notes: Optional[str] = None


class RunTrigger(BaseModel):
    kind: str


def _clean_source_target(kind: str, raw: str) -> str:
    if kind == "web":
        url = normalize_link(raw)
        if not url:
            raise HTTPException(status_code=422, detail="Website target must be a valid http(s) URL.")
        return url
    if kind == "instagram":
        handle = normalize_instagram(raw)
        if not handle:
            raise HTTPException(status_code=422, detail="Instagram target must be a valid @handle or profile URL.")
        return handle.lower()
    raise HTTPException(status_code=422, detail="Source kind must be 'web' or 'instagram'.")


def _clean_link_pattern(pattern: Optional[str]) -> Optional[str]:
    text = (pattern or "").strip()
    if not text:
        return None
    if len(text) > 300:
        raise HTTPException(status_code=422, detail="Link pattern must be at most 300 characters.")
    try:
        re.compile(text)
    except re.error as exc:
        raise HTTPException(status_code=422, detail=f"Invalid link pattern regex: {exc}") from exc
    return text


def _cooldown_payload() -> Optional[Dict[str, Any]]:
    cd = scrape_runs.instagram_cooldown_left()
    if not cd:
        return None
    left, reason = cd
    return {
        "seconds": int(left.total_seconds()),
        "label": scrape_runs.format_duration(left),
        "reason": reason,
    }


def _github_dispatch_config() -> Tuple[str, str]:
    token = os.environ.get("GITHUB_DISPATCH_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if not token or not repo:
        raise HTTPException(
            status_code=503,
            detail="Website 'Scrape now' isn't set up yet (set GITHUB_DISPATCH_TOKEN and GITHUB_REPO on Render).",
        )
    return token, repo


def _dispatch_web_workflow(run_id: int, token: str, repo: str) -> None:
    url = f"https://api.github.com/repos/{repo}/actions/workflows/scrape-web.yml/dispatches"
    try:
        resp = httpx.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"ref": "main", "inputs": {"run_id": str(run_id)}},
            timeout=15,
        )
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        scrape_runs.finish(run_id, status="cancelled", error=f"GitHub dispatch failed: {exc}")
        raise HTTPException(status_code=502, detail=f"Couldn't start GitHub Actions workflow: {exc}") from exc


def _trigger_scrape(kind: str, source_id: Optional[int] = None) -> Dict[str, Any]:
    if kind not in store.SCRAPE_KINDS:
        raise HTTPException(status_code=422, detail="Kind must be 'web' or 'instagram'.")

    if kind == "web":
        token, repo = _github_dispatch_config()
        run_row = scrape_runs.enqueue("web", source_id=source_id, trigger="manual")
        _dispatch_web_workflow(run_row["id"], token, repo)
        return {"run": run_row, "message": "Started on GitHub Actions. Check the Runs tab in a moment."}

    # Instagram: enforce cooldown and queue for the local helper on your computer.
    cd = scrape_runs.instagram_cooldown_left()
    if cd:
        left, reason = cd
        raise HTTPException(
            status_code=429,
            detail=f"{reason} Wait {scrape_runs.format_duration(left)} before starting another Instagram scrape.",
        )
    run_row = scrape_runs.enqueue("instagram", source_id=source_id, trigger="manual")
    agent = scrape_runs.agent_status()
    msg = (
        "Queued for your local helper (starts within 1 minute)."
        if agent["online"]
        else "Queued. Your local helper looks offline right now; it will run once your computer is on."
    )
    return {"run": run_row, "message": msg, "agent": agent}


@app.get("/api/admin/sources", dependencies=[Depends(require_admin)])
def admin_list_sources():
    with ThreadPoolExecutor(max_workers=5) as pool:
        sources_fut = pool.submit(store.list_scrape_sources)
        latest_fut = pool.submit(store.latest_runs_by_source)
        ig_rows_fut = pool.submit(
            lambda: store.client().table("events").select("instagram").not_.is_("instagram", "null").limit(1000).execute().data
        )
        agent_fut = pool.submit(scrape_runs.agent_status)
        cd_fut = pool.submit(_cooldown_payload)

        sources = sources_fut.result()
        latest = latest_fut.result()
        ig_rows = ig_rows_fut.result()
        agent = agent_fut.result()
        cooldown = cd_fut.result()

    watched = {(s.get("target") or "").lower() for s in sources if s.get("kind") == "instagram"}
    counts: Dict[str, int] = {}
    for row in ig_rows:
        handle = (row.get("instagram") or "").strip().lstrip("@").lower()
        if handle and handle not in watched:
            counts[handle] = counts.get(handle, 0) + 1
    suggested = [
        {"handle": h, "event_count": c}
        for h, c in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:15]
    ]

    for src in sources:
        src["last_run"] = latest.get(src["id"])
    return {
        "sources": sources,
        "suggested_instagram": suggested,
        "agent": agent,
        "instagram_cooldown": cooldown,
    }


@app.post("/api/admin/sources", status_code=201, dependencies=[Depends(require_admin)])
def admin_create_source(body: SourceCreate):
    kind = (body.kind or "").strip().lower()
    target = _clean_source_target(kind, body.target)
    name = clean_text(body.name, "Name", 120) or (f"@{target}" if kind == "instagram" else target)
    link_pattern = _clean_link_pattern(body.link_pattern) if kind == "web" else None
    notes = clean_text(body.notes, "Notes", 500) or None
    try:
        return store.create_scrape_source(
            kind=kind,
            name=name,
            target=target,
            link_pattern=link_pattern,
            enabled=body.enabled,
            auto_publish=body.auto_publish,
            notes=notes,
        )
    except Exception as exc:
        if "duplicate" in str(exc).lower() or "23505" in str(exc):
            raise HTTPException(status_code=409, detail="That source is already in your list.") from exc
        raise


@app.patch("/api/admin/sources/{source_id}", dependencies=[Depends(require_admin)])
def admin_update_source(source_id: int, edit: SourceEdit):
    current = store.get_scrape_source(source_id)
    if not current:
        raise HTTPException(status_code=404, detail="Source not found.")
    given = edit.model_dump(exclude_unset=True)
    fields: Dict[str, Any] = {}
    if "name" in given:
        fields["name"] = clean_text(given["name"], "Name", 120, required=True)
    if "target" in given:
        fields["target"] = _clean_source_target(current["kind"], given["target"] or "")
    if "link_pattern" in given:
        fields["link_pattern"] = _clean_link_pattern(given["link_pattern"])
    if "enabled" in given:
        fields["enabled"] = bool(given["enabled"])
    if "auto_publish" in given:
        fields["auto_publish"] = bool(given["auto_publish"])
    if "notes" in given:
        fields["notes"] = clean_text(given["notes"], "Notes", 500) or None
    updated = store.update_scrape_source(source_id, fields)
    latest = store.latest_runs_by_source()
    if updated:
        updated["last_run"] = latest.get(source_id)
    return updated


@app.delete("/api/admin/sources/{source_id}", dependencies=[Depends(require_admin)])
def admin_delete_source(source_id: int):
    if not store.delete_scrape_source(source_id):
        raise HTTPException(status_code=404, detail="Source not found.")
    return {"ok": True}


@app.post("/api/admin/sources/{source_id}/run", status_code=202, dependencies=[Depends(require_admin)])
def admin_run_source(source_id: int):
    source = store.get_scrape_source(source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found.")
    return _trigger_scrape(source["kind"], source_id=source_id)


@app.post("/api/admin/runs", status_code=202, dependencies=[Depends(require_admin)])
def admin_run_all(body: RunTrigger):
    kind = (body.kind or "").strip().lower()
    return _trigger_scrape(kind, source_id=None)


@app.get("/api/admin/runs", dependencies=[Depends(require_admin)])
def admin_list_runs(limit: int = Query(50, ge=1, le=200), kind: Optional[str] = Query(None)):
    if kind and kind not in store.SCRAPE_KINDS:
        raise HTTPException(status_code=422, detail="Unknown kind.")
    return store.list_scrape_runs(limit=limit, kind=kind)


@app.get("/api/admin/agent", dependencies=[Depends(require_admin)])
def admin_agent_status():
    return {
        **scrape_runs.agent_status(),
        "instagram_cooldown": _cooldown_payload(),
    }
