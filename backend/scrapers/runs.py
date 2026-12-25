"""
backend/scrapers/runs.py - Shared job queue, cooldown, and due-source logic.

All functions accept an optional `store_mod` argument so unit tests can pass a
fake in-memory store without touching Supabase.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend import store as default_store

WEB_INTERVAL = timedelta(hours=6)
INSTAGRAM_COOLDOWN = timedelta(hours=4)
INSTAGRAM_BLOCK_COOLDOWN = timedelta(hours=24)
AGENT_ONLINE_WINDOW = timedelta(minutes=2)
STALE_RUN_AFTER = timedelta(hours=2)  # a run still "running" after this died without finishing
AGENT_NAME = "instagram_local"


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def enqueue(
    kind: str,
    *,
    source_id: Optional[int] = None,
    trigger: str = "manual",
    store_mod=default_store,
) -> Dict[str, Any]:
    return store_mod.create_scrape_run(
        kind=kind,
        source_id=source_id,
        trigger=trigger,
        status="queued",
    )


def claim_next(kind: str, *, store_mod=default_store) -> Optional[Dict[str, Any]]:
    """Claim the oldest queued run for `kind` and transition it to 'running'."""
    runs = store_mod.list_scrape_runs(limit=50, kind=kind)
    queued = [r for r in runs if r.get("status") == "queued"]
    if not queued:
        return None
    # list_scrape_runs returns newest first; claim oldest first.
    queued.sort(key=lambda r: r.get("queued_at") or "")
    target = queued[0]
    now = datetime.now(timezone.utc).isoformat()
    return store_mod.update_scrape_run(target["id"], {"status": "running", "started_at": now})


def mark_running(run_id: int, *, store_mod=default_store) -> Optional[Dict[str, Any]]:
    now = datetime.now(timezone.utc).isoformat()
    return store_mod.update_scrape_run(run_id, {"status": "running", "started_at": now})


def finish(
    run_id: int,
    *,
    status: str,
    found: int = 0,
    added: int = 0,
    published: int = 0,
    skipped: int = 0,
    log: Optional[List[Dict[str, Any]]] = None,
    error: Optional[str] = None,
    store_mod=default_store,
) -> Optional[Dict[str, Any]]:
    return store_mod.update_scrape_run(
        run_id,
        {
            "status": status,
            "found": found,
            "added": added,
            "published": published,
            "skipped": skipped,
            "log": (log or [])[:300],
            "error": (error or "")[:1000] or None,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def instagram_cooldown_left(
    *,
    now: Optional[datetime] = None,
    store_mod=default_store,
) -> Optional[Tuple[timedelta, str]]:
    """Return (remaining_timedelta, reason) if Instagram runs must wait, else None.

    Enforces:
      * 24 hours after a 'blocked' run (Instagram pushback)
      * 4 hours after the last started/queued/running Instagram run
    """
    now = now or datetime.now(timezone.utc)
    runs = store_mod.list_scrape_runs(limit=20, kind="instagram")

    for r in runs:
        if r.get("status") == "cancelled":
            continue
        started = _parse_ts(r.get("started_at"))
        stale = r.get("status") == "running" and started and now - started > STALE_RUN_AFTER
        if r.get("status") in ("queued", "running") and not stale:
            return timedelta(minutes=1), "An Instagram scrape is already queued or running."
        ref = _parse_ts(r.get("finished_at") or r.get("started_at") or r.get("queued_at"))
        if not ref:
            continue
        if r.get("status") == "blocked":
            left = (ref + INSTAGRAM_BLOCK_COOLDOWN) - now
            if left > timedelta(0):
                return left, "Instagram pushed back recently (24h safety pause)."
        else:
            start_ref = _parse_ts(r.get("started_at") or r.get("queued_at")) or ref
            left = (start_ref + INSTAGRAM_COOLDOWN) - now
            if left > timedelta(0):
                return left, "Instagram 4-hour safety cooldown."
        break
    return None


def format_duration(delta: timedelta) -> str:
    total_mins = max(1, int(delta.total_seconds() // 60))
    hours, mins = divmod(total_mins, 60)
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"


def due_web_sources(
    *,
    now: Optional[datetime] = None,
    interval: timedelta = WEB_INTERVAL,
    store_mod=default_store,
) -> List[Dict[str, Any]]:
    """Enabled website sources whose last_run_at is empty or older than `interval`."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - interval
    due = []
    for src in store_mod.list_scrape_sources(kind="web", enabled_only=True):
        last = _parse_ts(src.get("last_run_at"))
        if last is None or last <= cutoff:
            due.append(src)
    return due


def agent_status(
    name: str = AGENT_NAME,
    *,
    now: Optional[datetime] = None,
    store_mod=default_store,
) -> Dict[str, Any]:
    """Return {'online': bool, 'last_seen': iso_or_none} for the local helper."""
    now = now or datetime.now(timezone.utc)
    row = store_mod.get_agent(name)
    if not row:
        return {"online": False, "last_seen": None}
    ts = _parse_ts(row.get("last_seen"))
    online = bool(ts and (now - ts) <= AGENT_ONLINE_WINDOW)
    return {"online": online, "last_seen": row.get("last_seen")}
