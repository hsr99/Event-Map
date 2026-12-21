# Gathr (Chennai Event Map) — Repo Catch-Up & Full Architecture

> **Purpose:** This document explains everything that happened in this repository after your last commit (`e84a69a` — *"frontend: updates and restructure"* on **14 Nov 2026**) through `HEAD` (`a940acb` on **24 Nov 2026**), and maps out how every piece of the system connects today.

---

## 1. TL;DR — What Happened Since Your Last Commit?

When you left off at `e84a69a`, the repo had:
- A static React + Vite + Tailwind frontend inside `frontend/` (called **Jarvis**) reading hardcoded mock events from `frontend/src/data/events.js`.
- Standalone VLM poster-extraction experiments (`extract_poster_vlm.py`, `test/`, `test_scripts/`).

Over **27 commits** (`2026-11-19` to `2026-11-24`), `hsr99` turned that prototype into a **live, full-stack, AI-powered Chennai events platform**, rebranded to **Gathr** (`https://chennai-events-map.vercel.app`):

1. **Real Backend + Database:** Added a FastAPI server (`backend/`) deployed on **Render** (`render.yaml`) backed by **Supabase** (PostgreSQL + Storage bucket for posters, defined in `supabase_schema.sql`) with strict Row-Level Security (RLS).
2. **Interactive Map + Live Frontend:** Replaced the static layout with a **MapLibre GL** map of Chennai (`ChennaiMap.jsx`) featuring Grid, Split (list + map), and Map views, mobile-first navigation (`MobileTabBar.jsx`), and a snapshot-first + live-Supabase data loader (`EventsProvider.jsx`).
3. **Drop-a-Poster Submissions & Review Queue:** Built `/submit` (`SubmitPosterView.jsx`) where anyone can drop a poster and let the VLM auto-fill the form, and `/admin` (`AdminView.jsx`) — a hidden, password-protected review desk to fix fields, verify map pins, check duplicates, and publish/hide/delete events.
4. **Hardening & Quality Controls:** Added two-layer duplicate detection (SHA-256 + 256-bit perceptual poster fingerprint + fuzzy title/venue/day matching), in-memory IP + global quota rate limiting, organiser contact normalization (booking link, Instagram, phone), and IST-accurate date/weekend/tonight filters.
5. **SEO & Rebrand to Gathr:** Renamed **Jarvis -> Gathr**, added Google Search Console verification, dynamic `schema.org/Event` JSON-LD, Open Graph previews, dedicated search landing pages (`/events/concerts`, `/events/this-weekend`, `/events/tonight`, etc.), and a live serverless `/sitemap.xml` on **Vercel** (`frontend/api/sitemap.js`).
6. **Automated Instagram Pipeline:** Built a local Instagram watcher (`tools/watch_instagram.py`) using `gallery-dl` + Firefox cookies, a cheap Gemini caption pre-screener (`backend/caption_check.py`), caption-aware VLM poster reading, Chennai geo-bounds & date rules, watching **13 hand-shortlisted Chennai organiser accounts** sourced from a FastSocial API test (`test/fastsocial/`).

> **Note on your local `git status`:** Your working directory currently has unstaged deletions of the old root-level frontend files (`src/`, `index.html`, `public/`, `vite.config.js`, `eslint.config.js`, `rewrite_landing.js`) that were left over from before you restructured into `frontend/`, plus an untracked `test_sources.py`. Those old root files are still tracked in `HEAD`, while the active app lives entirely inside `frontend/`.

---

## 2. Whole-System Architecture Diagram

```mermaid
flowchart TB
    subgraph Users["Users & Operators"]
        Visitor["Public Visitor / Event Seeker"]
        Organiser["Organiser / Submitter"]
        Admin["Admin Reviewer"]
        Operator["Local Operator Machine"]
    end

    subgraph Vercel["Vercel Hosting (frontend/)"]
        SPA["React 19 + Vite + Tailwind SPA"]
        Snapshot["Bundled Fallback Snapshot (events.js)"]
        MapUI["MapLibre GL Map (Esri Dark/Light Tiles)"]
        SitemapFn["Serverless /api/sitemap -> /sitemap.xml"]
    end

    subgraph Render["Render Free Tier (backend/)"]
        API["FastAPI Server (backend/main.py)"]
        RateLimit["In-Memory Rate Limiter (ratelimit.py)"]
        PosterCheck["Image Validator + SHA-256 + dHash (posters.py)"]
        Dedupe["2-Layer Deduplicator (dedupe.py)"]
        Geocoder["Chennai Venue/Area Geocoder (geocoder.py)"]
        Contacts["Link / Phone / IG Normalizer (contacts.py)"]
        Extractor["VLM Adapter (backend/extractor.py)"]
    end

    subgraph AI["AI Vision & Text Models (extract_poster_vlm.py + caption_check.py)"]
        CaptionLLM["Gemini 3.5 Flash-Lite (Caption Pre-Filter)"]
        Groq["1st: Groq API (qwen3.8-27b / qwen3.6-27b)"]
        Gemini["2nd: Google Gemini (gemini-3.5-flash-lite)"]
        LocalQwen["3rd: Local HF Transformers (Qwen2-VL-2B CPU)"]
        Heuristic["Fallback: Filename Heuristic"]
    end

    subgraph Supabase["Supabase (Single Source of Truth)"]
        DB_Events[("public.events (RLS: anon reads published only)")]
        DB_Venues[("public.venues (RLS: anon reads all)")]
        DB_Subs[("public.submissions (Private: service-role only)")]
        DB_Reports[("public.reports (Private: service-role only)")]
        Bucket[("Storage Bucket: posters (Public read, backend write)")]
    end

    subgraph LocalTools["Local Scripts & Supply Pipeline (tools/)"]
        IGWatch["watch_instagram.py (gallery-dl + Firefox cookies)"]
        Ingest["ingest_posters.py (Batch local posters)"]
        AdminCLI["review_events.py / export_snapshot.py / backfills"]
        IG["Instagram (13 shortlisted Chennai accounts)"]
    end

    %% Visitor flows
    Visitor --> SPA
    SPA --> Snapshot
    SPA --> MapUI
    SPA -- "Anon Key (Read-Only Published)" --> DB_Events
    SPA -- "Direct Public Image URLs" --> Bucket
    SitemapFn -- "Anon Key (Live Upcoming IDs)" --> DB_Events

    %% Submitter & Admin flows
    Organiser -- "Drop Poster (/submit)" --> SPA
    SPA -- "POST /api/extract & /api/submit" --> API
    SPA -- "POST /api/reports" --> API
    Admin -- "/admin (Bearer ADMIN_TOKEN)" --> SPA
    SPA -- "GET/PATCH/POST/DELETE /api/admin/*" --> API

    %% Backend internal pipeline
    API --> RateLimit
    API --> PosterCheck
    API --> Dedupe
    API --> Geocoder
    API --> Contacts
    API --> Extractor
    Extractor --> Groq
    Groq -. "on error/no key" .-> Gemini
    Gemini -. "on error/no key" .-> LocalQwen
    LocalQwen -. "on error" .-> Heuristic

    %% Backend to Supabase
    API -- "Service-Role Key (All Writes + Admin Reads)" --> DB_Events
    API -- "Service-Role Key" --> DB_Subs
    API -- "Service-Role Key" --> DB_Reports
    API -- "Service-Role Key" --> DB_Venues
    API -- "Upload sha256.ext" --> Bucket

    %% Local automation flows
    Operator --> IGWatch
    Operator --> Ingest
    Operator --> AdminCLI
    IGWatch -- "Fetch latest posts" --> IG
    IGWatch --> CaptionLLM
    IGWatch --> Extractor
    IGWatch --> Dedupe
    IGWatch --> Geocoder
    IGWatch -- "Service-Role Key (Direct via backend/store.py)" --> DB_Events
    IGWatch -- "Upload poster + audit JSON" --> Bucket
    IGWatch --> DB_Subs
    Ingest --> Extractor
    Ingest -- "Service-Role Key" --> DB_Events
    AdminCLI -- "Service-Role Key" --> DB_Events
```

---

## 3. Chronological Timeline: Every Commit Since `e84a69a`

Your last commit was **`e84a69a`** (`2026-11-14`, `soy0717` — *"frontend: updates and restructure"*). Here is everything committed after it, grouped into logical phases:

### Phase 1 — Real Posters, Backend Engine & Map Split View (19 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `222ed83` | *update with real posters* | Replaced mock event placeholders with real Chennai posters and event entries. |
| `a52a364` | *feat: add backend ingestion engine, Supabase schema, and smooth map split view* | Created `backend/` (FastAPI app, geocoder, extractor), `supabase_schema.sql`, `ChennaiMap.jsx` (MapLibre GL), `SubmitPosterView.jsx`, `venues.js`, and Grid / Split / Map view switching in `UnifiedEventsDirectory.jsx`. |
| `c13b548` | *Move posters into frontend and connect VLM extraction to ingestion* | Consolidated poster images into `frontend/public/posters/` and wired `backend/extractor.py` directly into `extract_poster_vlm.py`. |

### Phase 2 — Mobile Polish, Supabase Cutover & Cloud Hosting (19 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `0ef0e83` | *Make frontend mobile friendly and fix missing map pins* | Fixed MapLibre GL WebWorker URL under Vite (`maplibre-gl-worker.mjs?url`) so GeoJSON pins render reliably; added `MobileTabBar.jsx` and responsive breakpoints. |
| `1ff88bb` | *Move event storage to Supabase with review queue and secure submissions* | Major architecture shift: introduced `backend/store.py` + `backend/posters.py`, moved `events` + `submissions` + `venues` + `reports` + `posters` Storage bucket to Supabase with RLS, added `EventsProvider.jsx` (snapshot-first + live Supabase swap), `tools/migrate_to_supabase.py`, `tools/review_events.py`, `tools/export_snapshot.py`. |
| `fa4650d` | *Add Render config for the API* | Added `render.yaml` blueprint deploying `uvicorn backend.main:app` on Render free tier with Python 3.12.7. |
| `486615c` | *Add Vercel rewrite so direct links load the app* | Added `frontend/vercel.json` SPA rewrite so deep links (`/events/...`, `/submit`, `/admin`) work on refresh. |
| `b5126b9` | *Show compact poster grid for listings on phones* | Improved mobile listing layout to show a compact poster grid. |
| `b351d77` | *Simplify Vercel rewrite* | Cleaned up `frontend/vercel.json` rewrite rules. |

### Phase 3 — Poster-Only Submissions, Admin Desk & Deduplication (19 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `b5186f7` | *Allow poster-only submissions, add admin review page, escape map popup text* | Relaxed DB nullability on `events` while in `review` (enforcing completeness via `events_publishable` CHECK constraint only on `status = 'published'`); built the full `/admin` web review desk (`AdminView.jsx` + `/api/admin/*` endpoints); escaped HTML in MapLibre popups against XSS. |
| `eb7a0a8` | *Fix map view loop that froze the page on phones* | Fixed camera/bounds feedback loop in `ChennaiMap.jsx` that caused mobile freezes. |
| `495e758` | *Catch duplicate events by poster fingerprint and title/date match* | Built `backend/dedupe.py` (256-bit border-trimmed perceptual dHash + fuzzy title/venue/day matching), added `poster_fingerprint` column to `submissions`, and `tools/backfill_fingerprints.py`. |
| `5eb25f8` | *Cap map zoom where the tiles have data* | Capped Esri Gray Canvas tile requests at zoom 16 (allowing 1x overscaling to zoom 17) so tiles never show "Map data not yet available". |
| `657640b` | *Make This Weekend and Tonight filters use the actual upcoming dates* | Computed `tonight` (5 PM–4 AM IST) and `weekend` (Fri 6 PM–Mon 00:00 IST) strictly in Chennai time (`UTC+05:30`) regardless of visitor timezone. |
| `d882cb9` | *Fix event details crash, hide past events, real booking links, add error fallback* | Added `ErrorBoundary.jsx`, filtered out past events in `EventsProvider.jsx`, fixed `EventDrawer.jsx` crashes, validated safe `http(s)` booking links. |

### Phase 4 — Abuse Protection & Organiser Contacts (19 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `9deda19` | *Rate-limit poster reading, submissions and reports; use the real visitor IP* | Added `backend/ratelimit.py` reading proxy headers (`true-client-ip`, `cf-connecting-ip`, `x-forwarded-for`) with per-IP + global VLM quota limits. |
| `581fd2e` | *Show organiser booking link, Instagram or phone on events; loosen per-IP limits* | Added `contact_phone` & `instagram` columns to `events`, `backend/contacts.py` normalizers, VLM prompt updates, `EventDrawer` smart CTA fallback (Booking Link -> Instagram -> Phone), `tools/backfill_contacts.py`, and loosened per-IP caps for shared mobile NATs. |
| `eaa5b6e` | *Report unreadable posters in contact backfill* | Improved error reporting in `tools/backfill_contacts.py`. |

### Phase 5 — SEO, Search Landing Pages & Rebrand to Gathr (20 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `bd2834e` | *Add SEO: link previews, robots.txt, live sitemap, event structured data, page titles* | Added `frontend/src/lib/seo.js` (`usePageMeta`, `schema.org/Event` JSON-LD), `frontend/api/sitemap.js` (Vercel serverless dynamic sitemap), `robots.txt`, `og-image.jpg`, and rich meta tags in `index.html`. |
| `025e99a` | *Add Google Search Console verification file* | Added `frontend/public/google27132431160ae31f.html`. |
| `11e24a9` | *Add category and this-weekend pages for search: /events/concerts, /events/this-weekend, etc.* | Added `frontend/src/lib/landings.js` and `/events/:slug?` routing so every category and time filter has a clean, indexable URL + tailored SEO copy and appears in `/sitemap.xml`. |
| `b52c01a` | *Rename the site from Jarvis to Gathr* | Rebranded UI copy, meta tags, `og-image.jpg`, API title, and schema header from **Jarvis** to **Gathr**. |
| `5058a5b` | *Lead titles and descriptions with 'events in Chennai' and 'things to do in Chennai'* | Tuned SEO titles/descriptions to target high-intent Chennai search queries. |

### Phase 6 — Automated Instagram Poster Watcher (21–24 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `3a5fc81` | *Add Instagram watcher that sends new event posters to the review desk* | Created `tools/watch_instagram.py` and `tools/instagram_accounts.txt` (originally via `instaloader`). |
| `7f9d8ca` | *Instagram watcher: read posts with gallery-dl (instaloader's login is broken)* | Switched fetcher from `instaloader` to `gallery-dl` using exported Firefox cookies (`data/instagram_cookies.txt`, gitignored) + polite random delays and pushback kill-switch. |
| `a31cf6a` | *Instagram watcher: caption check, caption-aware poster reading, Chennai and date rules, auto-publish switch; watch 13 shortlisted accounts* | Added `backend/caption_check.py` (cheap Gemini text screen before VLM call), passed IG captions as `context` into `extract_poster_vlm.py`, added Chennai geo-box + past-event filter + `--auto-publish` flag, and populated 13 curated Chennai accounts in `tools/instagram_accounts.txt`. |

### Phase 7 — Instagram Account Discovery Research (24 Nov 2026)
| Commit | Summary | What Changed |
|---|---|---|
| `a940acb` | *Add FastSocial test results and hand-checked shortlist under test/fastsocial* | Saved raw JSON, CSVs, Excel fact-check sheet, and notes from testing the FastSocial API (`fastsocial.co`) that produced the 13 shortlisted accounts. |

---

## 4. End-to-End Data Flows

### Flow A — Visitor Browsing & Discovery
```mermaid
sequenceDiagram
    actor Visitor
    participant SPA as React SPA (Vercel)
    participant Local as Bundled events.js
    participant Supa as Supabase Postgres (Anon Key)
    participant Tiles as Esri Tile Server
    participant Storage as Supabase Storage

    Visitor->>SPA: Opens / or /events/this-weekend
    SPA->>Local: Immediate first paint (upcoming events only, IST)
    SPA->>Supa: SELECT published events ORDER BY date ASC
    Supa-->>SPA: Live rows (RLS enforces status='published')
    SPA->>SPA: Filter upcoming (IST), apply category/time/area/budget/query
    SPA->>Tiles: Fetch Dark/Light Gray Canvas tiles (capped at zoom 16)
    SPA->>Storage: Load poster images via public URLs
    Visitor->>SPA: Clicks event card or map pin
    SPA->>SPA: Opens EventDrawer + injects schema.org Event JSON-LD + updates ?id=
```

### Flow B — Poster Submission -> AI Extraction -> Admin Review -> Publish
```mermaid
sequenceDiagram
    actor Organiser
    participant UI as /submit (SubmitPosterView)
    participant API as FastAPI (Render)
    participant VLM as VLM Cascade (Groq -> Gemini -> Qwen)
    participant Supa as Supabase (DB + Storage)
    actor Admin
    participant Desk as /admin (AdminView)

    Organiser->>UI: Drops poster image (JPG/PNG/WEBP <= 10MB)
    UI->>API: POST /api/extract (rate-limited: 40/15m IP, 200/hr global)
    API->>VLM: Extract structured JSON fields + confidence
    VLM-->>API: Raw JSON
    API->>API: Clean contacts + Geocode venue/area
    API-->>UI: Pre-filled form suggestions (nothing stored yet)

    Organiser->>UI: Reviews/edits (or leaves blank!) & clicks Submit
    UI->>API: POST /api/submit (rate-limited: 40/hr IP)
    API->>API: inspect_poster() -> SHA-256 + 256-bit dHash fingerprint
    API->>Supa: Check exact hash & lookalike blocking duplicates
    Note over API: If duplicate upcoming poster -> HTTP 409
    API->>VLM: Fill any fields left blank by submitter
    API->>API: Normalize contacts + Geocode lat/lng
    API->>Supa: Upload poster to bucket posters/{sha256}.{ext}
    API->>Supa: INSERT events (status='review') + submissions (private audit)
    API-->>UI: 201 Created ("Will appear once reviewed")

    Admin->>Desk: Signs in with ADMIN_TOKEN
    Desk->>API: GET /api/admin/events?status=review
    API->>Supa: Fetch events + submissions + compute missing fields & duplicate warnings
    API-->>Desk: Review queue items with pin precision notes
    Admin->>Desk: Fixes missing fields / adjusts map pin -> clicks Publish
    Desk->>API: PATCH /api/admin/events/{id} & POST /api/admin/events/{id}/status
    API->>Supa: Enforce events_publishable constraint -> status='published'
    Note over Supa: Immediately visible to all visitors & in /sitemap.xml
```

### Flow C — Automated Instagram Watcher (`tools/watch_instagram.py`)
```mermaid
flowchart LR
    Accounts["tools/instagram_accounts.txt (13 accounts)"] --> Shuffle["Shuffle + Random Pauses (20-60s)"]
    Shuffle --> GDL["gallery-dl + Firefox Cookies (Latest 3 posts within 30d)"]
    GDL --> Seen{"Already in data/instagram_seen.json?"}
    Seen -- Yes --> Skip1["Skip"]
    Seen -- No --> CapCheck["Step 1: backend/caption_check.py (Gemini 3.5 Flash-Lite)"]
    CapCheck -- "announces_event=no OR in_chennai=no" --> Skip2["Skip (saves VLM call)"]
    CapCheck -- "yes / unsure" --> ImgCheck["Download image -> inspect_poster() + SHA-256 check"]
    ImgCheck -- "Invalid or exact dup" --> Skip3["Skip"]
    ImgCheck -- "New image" --> VLMRead["Step 2: VLM Poster Read (poster + caption context)"]
    VLMRead --> Rules["Step 3: Rules (has date? future+6h? inside CHENNAI_BOX? not blocking dup?)"]
    Rules -- Fail --> Skip4["Skip"]
    Rules -- Pass --> Mode{"--auto-publish AND zero review flags?"}
    Mode -- Yes --> Pub["Upload to Storage + INSERT as published"]
    Mode -- No --> Rev["Upload to Storage + INSERT as review (with IG link, caption & pipeline audit JSON)"]
```

---

## 5. Database & Storage Schema (`supabase_schema.sql`)

```mermaid
erDiagram
    EVENTS ||--|| SUBMISSIONS : "1-to-1 private intake record (CASCADE)"
    EVENTS ||--o{ REPORTS : "flagged by visitors (CASCADE)"
    VENUES {
        uuid id PK
        text name UK
        text area
        text address
        float8 lat
        float8 lng
        text category
        bool is_verified
        timestamptz created_at
    }
    EVENTS {
        bigint id PK
        text title "nullable in review"
        text category "5 enum-checked slugs"
        text area
        text venue
        timestamptz date
        timestamptz end_date
        int price "default 0"
        bool is_free "default true"
        text description
        text image_url
        text booking_link
        text contact_phone "public organiser phone"
        text instagram "public organiser handle"
        float8 lat
        float8 lng
        bool is_featured
        event_status status "review | published | hidden | expired"
        timestamptz created_at
        timestamptz updated_at "auto-trigger"
    }
    SUBMISSIONS {
        uuid id PK
        bigint event_id FK_UK
        submission_source source "web_form | ingest | whatsapp_bot | instagram_share | admin"
        text submitter_contact "private"
        text poster_path "bucket object path"
        text poster_hash UK "sha256"
        text poster_fingerprint "256-bit dHash hex"
        jsonb extracted_data "raw VLM + IG audit"
        timestamptz created_at
    }
    REPORTS {
        bigint id PK
        bigint event_id FK
        text reason
        text reporter_ip_hash "salted sha256"
        text status "default pending"
        timestamptz created_at
    }
```

**Security & Integrity Highlights:**
- **Row-Level Security (RLS):** Enabled on all 4 tables.
  - Browser (`anon` key) can **only `SELECT`** rows from `events` where `status = 'published'`, and `SELECT` from `venues`.
  - `submissions` and `reports` have **zero anon policies** — visitors can never read submitter contacts, raw VLM outputs, hashes, or reporter IP hashes.
  - All writes go through FastAPI (or local `tools/`) using `SUPABASE_SERVICE_ROLE_KEY`, which bypasses RLS.
- **`events_publishable` CHECK constraint:** Allows `title`, `category`, `venue`, `area`, `date`, `lat`, `lng` to be `NULL` while `status = 'review'` (enabling poster-only submissions), but strictly forbids setting `status = 'published'` until every required field is populated.
- **Storage Bucket (`posters`):** Public read by direct URL (no bucket listing policy), 10 MB limit, restricted to `image/jpeg`, `image/png`, `image/webp`, content-addressed as `{sha256}.{ext}` with 1-year `cache-control`.

---

## 6. Deep Dive by Subsystem

### A. Frontend (`frontend/`)
- **Stack:** React 19, Vite 8, Tailwind CSS v4, Framer Motion, React Router v7, MapLibre GL v6, `@supabase/supabase-js`, Lucide icons.
- **Routes (`frontend/src/App.jsx`):**
  - `/` — `LandingView.jsx`: Editorial hero & entry point.
  - `/events` & `/events/:slug` — `UnifiedEventsDirectory.jsx`: Main directory supporting **Grid**, **Split** (wide screens >= 1024px), and **Map** views, plus SEO landing slugs defined in `frontend/src/lib/landings.js`:
    - Categories: `/events/concerts`, `/events/tech-events`, `/events/college-culturals`, `/events/movies`, `/events/social-gatherings`
    - Time windows: `/events/this-weekend`, `/events/tonight`
    - Deep-linking an event: `/events?id=<event_id>` opens `EventDrawer.jsx`.
  - `/submit` — `SubmitPosterView.jsx`: Drop a poster -> calls `POST /api/extract` to pre-fill -> submits `multipart/form-data` to `POST /api/submit`. Uses `frontend/src/data/venues.js` for venue autocomplete.
  - `/admin` — `AdminView.jsx`: Unlinked review desk authenticated via `ADMIN_TOKEN` stored in `localStorage`. Tabs for **To review**, **Live**, and **Hidden**; shows missing-field badges, pin-precision warnings (`venue` / `area` / `city` / `manual`), possible-duplicate cards, inline field editing, interactive pin verification on `ChennaiMap`, Publish / Hide / Delete actions.
- **Data Loading (`EventsProvider.jsx` + `lib/supabase.js`):**
  - Renders immediately from bundled `frontend/src/data/events.js` (filtered to upcoming events in IST) so first paint is instant even on cold start or offline, then silently swaps in live `published` events from Supabase.
- **Map (`ChennaiMap.jsx`):**
  - Uses MapLibre GL with free **Esri World Dark/Light Gray Canvas** raster tiles (no Google Maps API billing), bounded to Greater Chennai (`[80.05, 12.80]` to `[80.35, 13.25]`), zoom capped at `TILE_MAX_ZOOM = 16` / `MAP_MAX_ZOOM = 17`, category-colored pins, HTML-escaped popups, and explicit Vite worker URL binding.
- **Event Drawer CTA Priority (`EventDrawer.jsx`):**
  - Automatically picks the best safe organiser action: **1)** `booking_link` ("Register" / "Book Tickets") -> **2)** `instagram` ("Instagram") -> **3)** `contact_phone` ("Call").
- **SEO & Sitemap (`lib/seo.js`, `api/sitemap.js`, `vercel.json`, `public/robots.txt`):**
  - Dynamically updates `<title>`, `<meta description>`, Open Graph / Twitter tags, `<link rel="canonical">`, and injects `schema.org/Event` JSON-LD when an event drawer is open.
  - `vercel.json` rewrites `/sitemap.xml` to the Vercel serverless function `frontend/api/sitemap.js`, which queries Supabase live (cached 1 hour at CDN edge) and lists all static pages, active category pages, and upcoming `/events?id=...` URLs.

### B. Backend API (`backend/`)

| Method & Path | Auth | Rate Limit | Purpose |
|---|---|---|---|
| `GET /api/health` | Public | None | Render health check + reports whether Supabase is configured. |
| `GET /api/events` | Public | None | List `published` events (filterable by `category`, `area`, `is_free`, `q`). |
| `GET /api/events/{id}` | Public | None | Fetch one `published` event by ID. |
| `GET /api/venues` | Public | None | List verified Chennai venues from Supabase. |
| `POST /api/extract` | Public | 40 / 15m per IP + 200 / hr global | Validate poster -> run VLM cascade -> normalize contacts & geocode -> return form suggestions (stores nothing). |
| `POST /api/submit` | Public | 40 / hr per IP | Accept poster + optional form fields -> dedupe -> VLM-fill any blank fields -> geocode -> upload poster -> create `events` (`review`) + `submissions`. |
| `POST /api/reports` | Public | 40 / hr per IP | Flag an event; stores salted SHA-256 hash of visitor IP. |
| `GET /api/admin/session` | `Bearer ADMIN_TOKEN` | None | Verify admin token before loading `/admin` UI. |
| `GET /api/admin/events?status=...` | `Bearer ADMIN_TOKEN` | None | List events (`review` / `published` / `hidden` / `expired`) with private `submissions`, `missing` fields, `location_precision`, and `duplicates`. |
| `PATCH /api/admin/events/{id}` | `Bearer ADMIN_TOKEN` | None | Update event fields; auto re-geocodes if `venue`/`area` changed without explicit `lat`/`lng`; blocks clearing required fields on `published` events. |
| `POST /api/admin/events/{id}/status` | `Bearer ADMIN_TOKEN` | None | Transition status; blocks `published` if required fields are missing. |
| `DELETE /api/admin/events/{id}` | `Bearer ADMIN_TOKEN` | None | Delete event (cascades submission & reports) and remove poster from Storage bucket. |

**Supporting Backend Modules:**
- `backend/posters.py`: Validates uploaded bytes via Pillow (ignores untrusted client filenames/MIME types), enforces 10 MB cap & JPG/PNG/WEBP only, computes `sha256` and perceptual `fingerprint`.
- `backend/dedupe.py`:
  - **Visual:** 16x16 (256-bit) difference hash (`dHash`) after border-trimming screenshot bars/letterboxing. Distance `<= 12` bits = identical re-encoded file (hard block on upcoming events); `<= 48` bits = same poster design (blocks only if same day + similar title `>= 0.6`, otherwise flags in `/admin` so recurring series/festivals aren't falsely rejected).
  - **Text/Date:** Unicode-aware (preserves Tamil script) word overlap + `SequenceMatcher` similarity on `title` & `venue` on the same IST calendar day -> surfaces **Possible duplicate** warnings in `/admin`.
- `backend/geocoder.py`: 3-step lookup: `KNOWN_VENUES` (15 curated Chennai venues -> `precision="venue"`) -> `CHENNAI_LOCALITIES` (17 neighbourhoods -> `precision="area"`) -> `DEFAULT_CHENNAI` (`13.04, 80.25` -> `precision="city"`).
- `backend/contacts.py`: Normalizes Indian phone numbers to `+91XXXXXXXXXX`, Instagram URLs/`@handles` to bare handles, and bare domains (`bit.ly/xyz`) to `https://...`.
- `backend/ratelimit.py`: Thread-safe sliding-window in-memory limiter extracting real visitor IPs behind Render/Cloudflare proxies.
- `backend/caption_check.py`: Cheap text-only `gemini-3.5-flash-lite` pre-filter for Instagram captions returning `{announces_event, in_chennai, reason}` (`yes` / `no` / `unsure`). Only a definitive `"no"` skips the post.

### C. Vision-LLM Extraction Cascade (`extract_poster_vlm.py` + `backend/extractor.py`)
1. **Primary — Groq API:** `qwen/qwen3.8-27b` (fallback to `qwen/qwen3.6-27b`) via OpenAI-compatible client.
2. **Backup — Google Gemini:** `gemini-3.5-flash-lite` with `response_mime_type="application/json"` and 3x retry on HTTP 503.
3. **Last Resort — Local CPU Hugging Face Transformers:** `Qwen/Qwen2-VL-2B-Instruct`.
4. **Backend Safeguard:** If all vision models fail, `backend/extractor.py` returns a filename-based `heuristic` stub flagged `extraction_failed` (never auto-trusted by `/api/submit` or `watch_instagram.py`).
- **Caption-Aware Reading:** Accepts an optional `context` string (used by `watch_instagram.py` to pass the Instagram caption alongside the poster image so missing years, addresses, or booking links get filled while still trusting the poster if they disagree).
- **Schema Mapping:** Maps 10 VLM categories into the 5 frontend categories (`concerts`, `tech-events`, `college-culturals`, `movies`, `social-gatherings`), parses prices (taking the lowest tier or `Free` -> `0`), constructs IST ISO-8601 start/end datetimes (handling past-midnight end times), and flags fields below `0.55` confidence in `needs_review`.

### D. CLI & Operator Tools (`tools/`) & Experiments (`test/`)
| Path | Purpose |
|---|---|
| `tools/watch_instagram.py` | Local Instagram watcher using `gallery-dl` + Firefox cookies. Checks the 13 handles in `tools/instagram_accounts.txt`, remembers seen shortcodes in `data/instagram_seen.json`, stops immediately on Instagram pushback (`429`, `checkpoint`, etc.). Supports `--dry-run`, `--limit`, `--auto-publish`. |
| `tools/ingest_posters.py` | Batch-ingests any new poster files placed in `frontend/public/posters/` through the VLM -> geocode -> dedupe -> Supabase pipeline. |
| `tools/review_events.py` | Terminal alternative to `/admin`: list review queue, `approve <ids>`, or `hide <ids>`. |
| `tools/export_snapshot.py` | Exports live `published` events from Supabase back into `frontend/src/data/events.js` and `frontend/public/events.json` so the offline/first-paint fallback stays fresh. |
| `tools/migrate_to_supabase.py` | One-time idempotent migration that upserts the 14 verified venues and uploads initial posters/events into Supabase. |
| `tools/backfill_fingerprints.py` | Computes `poster_fingerprint` for older submissions saved before `dedupe.py` existed. |
| `tools/backfill_contacts.py` | Re-reads posters for existing events missing booking link / phone / Instagram to fill those columns. |
| `test/test_*.py` & `test/results/` | Individual VLM benchmark scripts & outputs for Groq, Gemini, and local Qwen. |
| `test/fastsocial/` | One-off FastSocial API test (23 Nov 2026) + Excel fact-check sheet that produced the 13 shortlisted Instagram accounts. |
| `test_scripts/` & `extract_poster.py` | Earlier baseline OCR (`pytesseract`) and crawler (`httpx` / `Crawl4AI`) research scripts. |

---

## 7. Repository Map & Configuration

```text
jarvis/
├── ARCHITECTURE.md            # This document
├── README.md                  # Setup, VLM cascade, and day-to-day commands
├── ABOUT_THIS_PROJECT.md      # Original product strategy, roadmap, compliance & validation notes
├── .env.example               # Shared root .env template (read by BOTH backend and Vite frontend)
├── supabase_schema.sql        # Idempotent Postgres tables, enums, constraints, RLS & Storage bucket
├── render.yaml                # Render web-service blueprint for FastAPI backend
├── extract_poster_vlm.py      # Shared 3-tier VLM extractor (Groq -> Gemini -> local Qwen)
├── backend/                   # FastAPI app & ingestion/moderation logic
│   ├── main.py                # HTTP routes (public + /api/admin/*)
│   ├── store.py               # Supabase Postgres + Storage client (service-role key)
│   ├── extractor.py           # VLM -> frontend/DB schema adapter
│   ├── caption_check.py       # Gemini text pre-filter for Instagram captions
│   ├── dedupe.py              # 256-bit dHash visual + title/venue/day fuzzy duplicate detection
│   ├── geocoder.py            # Chennai venue & locality coordinate resolver
│   ├── contacts.py            # Phone, Instagram handle & booking URL normalizers
│   ├── posters.py             # Image byte validation, SHA-256 & fingerprint generation
│   ├── ratelimit.py           # Sliding-window IP & global quota rate limiter
│   └── requirements.txt       # Backend + tools Python dependencies
├── frontend/                  # Active React + Vite + Tailwind app (deployed on Vercel)
│   ├── vercel.json            # SPA fallback + /sitemap.xml -> /api/sitemap rewrite
│   ├── vite.config.js         # Sets envDir: '..' so Vite reads root .env
│   ├── api/sitemap.js         # Vercel serverless live sitemap from Supabase
│   ├── public/                # Static assets, robots.txt, og-image.jpg, Search Console HTML, posters/
│   └── src/
│       ├── App.jsx            # Router (/, /events/:slug?, /submit, /admin) + theme + ErrorBoundary
│       ├── data/              # EventsProvider.jsx (snapshot + live), events.js, venues.js
│       ├── lib/               # supabase.js, api.js, seo.js, landings.js, format.js
│       ├── components/        # ChennaiMap.jsx, UnifiedEventsDirectory.jsx, EventDrawer.jsx, MobileTabBar.jsx, ...
│       └── views/             # LandingView.jsx, SubmitPosterView.jsx, AdminView.jsx
├── tools/                     # Local operator CLI scripts & Instagram watcher
├── test/                      # VLM benchmarks & FastSocial Instagram research (test/fastsocial/)
├── data/                      # Local runtime state (gitignored: instagram_seen.json, instagram_cookies.txt)
└── [legacy root frontend]*    # Old src/, index.html, public/, vite.config.js (pre-frontend/ restructure)
```

### Shared Root `.env` Variables
Both `backend/` (`python-dotenv`) and `frontend/` (`vite.config.js` sets `envDir: '..'`) read a single `.env` at the repo root:

| Variable | Used By | Scope | Purpose |
|---|---|---|---|
| `VITE_SUPABASE_URL` | Frontend (and Backend fallback) | Public | Supabase project URL |
| `VITE_SUPABASE_ANON_KEY` | Frontend + `api/sitemap.js` | Public | Read-only anon key (limited by RLS to published events & venues) |
| `VITE_API_URL` | Frontend | Public | FastAPI base URL (`http://localhost:8000` locally, Render URL in prod) |
| `SUPABASE_URL` | Backend (Render) | Server | Optional explicit URL (falls back to `VITE_SUPABASE_URL`) |
| `SUPABASE_SERVICE_ROLE_KEY` | Backend + `tools/` | **Secret** | Full DB & Storage access (bypasses RLS) — never prefix with `VITE_` |
| `ADMIN_TOKEN` | Backend | **Secret** | 16+ char password protecting `/api/admin/*` and `/admin` |
| `ALLOWED_ORIGINS` | Backend | Server | Comma-separated CORS origins (Vercel domain + localhost) |
| `GROQ_API_KEY` | Backend + `tools/` | **Secret** | Primary VLM extractor (`qwen/qwen3.8-27b`) |
| `GEMINI_API_KEY` | Backend + `tools/` | **Secret** | Backup VLM extractor + Instagram caption pre-filter (`gemini-3.5-flash-lite`) |
| `REPORT_IP_SALT` | Backend (Render auto-generates) | **Secret** | Salt for hashing reporter IPs in `public.reports` |

---

## 8. Day-to-Day Commands

```bash
# 1. Run backend API locally (from repo root)
pip install -r backend/requirements.txt
uvicorn backend.main:app --reload --port 8000

# 2. Run frontend locally
cd frontend && npm install && npm run dev

# 3. Ingest new posters dropped into frontend/public/posters/
python tools/ingest_posters.py --dry-run
python tools/ingest_posters.py

# 4. Run the local Instagram watcher (requires Firefox spare-account login + gallery-dl)
python tools/watch_instagram.py --dry-run
python tools/watch_instagram.py
python tools/watch_instagram.py --auto-publish   # confident events skip /admin review

# 5. Review queue (either via /admin in browser, or terminal)
python tools/review_events.py
python tools/review_events.py approve 12 15
python tools/review_events.py hide 13

# 6. Refresh the bundled offline/first-paint snapshot from Supabase
python tools/export_snapshot.py
```
