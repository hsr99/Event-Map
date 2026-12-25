"""
backend/scrapers/http.py - Polite HTTP fetcher shared by all website scrapers.

Enforces:
  * robots.txt per host (cached for the lifetime of the client; 401/403 on
    robots.txt is treated conservatively as disallowed)
  * 3 to 6 second politeness delay between requests to the same host
  * Clear User-Agent with operator contact (SCRAPER_CONTACT env var)
  * Stops a source immediately via SourceBlocked on HTTP 403 or 429
"""
from __future__ import annotations

import os
import random
import time
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

DEFAULT_CONTACT = "contact-not-set"
DEFAULT_TIMEOUT = 20.0
DEFAULT_DELAY_RANGE = (3.0, 6.0)


class RobotsDisallowed(RuntimeError):
    """Target URL is disallowed by the site's robots.txt."""


class SourceBlocked(RuntimeError):
    """Remote server returned HTTP 403 or 429; stop scraping this source."""

    def __init__(self, url: str, status_code: int):
        super().__init__(f"HTTP {status_code} from {url}")
        self.url = url
        self.status_code = status_code


def build_user_agent(contact: Optional[str] = None) -> str:
    who = (contact or os.environ.get("SCRAPER_CONTACT") or DEFAULT_CONTACT).strip()
    return f"GathrBot/1.0 (+{who})"


class PoliteClient:
    """Thin wrapper around httpx.Client with robots.txt and per-host pacing."""

    def __init__(
        self,
        *,
        contact: Optional[str] = None,
        delay_range: Tuple[float, float] = DEFAULT_DELAY_RANGE,
        timeout: float = DEFAULT_TIMEOUT,
        client: Optional[httpx.Client] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.user_agent = build_user_agent(contact)
        self.delay_range = delay_range
        self.timeout = timeout
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": self.user_agent},
        )
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._robots_cache: Dict[str, Tuple[Optional[RobotFileParser], str]] = {}
        self._last_hit: Dict[str, float] = {}

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "PoliteClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def _host_key(self, url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}".lower()

    def _pace(self, host: str) -> None:
        last = self._last_hit.get(host)
        if last is not None and self.delay_range[1] > 0:
            target_gap = random.uniform(*self.delay_range)
            elapsed = self._clock() - last
            if elapsed < target_gap:
                self._sleep(target_gap - elapsed)
        self._last_hit[host] = self._clock()

    def robots_allowed(self, url: str) -> Tuple[bool, str]:
        """Check robots.txt for `url`, caching one parser per host."""
        host = self._host_key(url)
        if host not in self._robots_cache:
            robots_url = f"{host}/robots.txt"
            try:
                resp = self._client.get(
                    robots_url,
                    timeout=min(self.timeout, 10.0),
                    headers={"User-Agent": self.user_agent},
                )
            except httpx.HTTPError as exc:
                self._robots_cache[host] = (None, f"robots.txt unreachable ({type(exc).__name__})")
            else:
                if resp.status_code in (401, 403):
                    self._robots_cache[host] = (False, f"robots.txt returned {resp.status_code}")  # type: ignore[assignment]
                elif resp.status_code >= 400:
                    self._robots_cache[host] = (None, "no robots.txt")
                else:
                    parser = RobotFileParser()
                    parser.parse(resp.text.splitlines())
                    self._robots_cache[host] = (parser, "ok")

        cached, note = self._robots_cache[host]
        if cached is False:
            return False, note
        if cached is None:
            return True, note
        ok = cached.can_fetch(self.user_agent, url)
        return ok, "allowed by robots.txt" if ok else "disallowed by robots.txt"

    def get(self, url: str, *, check_robots: bool = True) -> httpx.Response:
        if check_robots:
            allowed, reason = self.robots_allowed(url)
            if not allowed:
                raise RobotsDisallowed(reason)
        host = self._host_key(url)
        self._pace(host)
        resp = self._client.get(
            url,
            timeout=self.timeout,
            headers={"User-Agent": self.user_agent},
        )
        if resp.status_code in (403, 429):
            raise SourceBlocked(url, resp.status_code)
        resp.raise_for_status()
        return resp

    def resolve_external_redirect(self, url: str, *, max_hops: int = 5) -> Optional[str]:
        """Follow same-site redirect hops (e.g. allevents.in/manage/tickets/book.php?...)
        and stop immediately as soon as a Location header or HTML redirect points off-site,
        so we never fetch third-party ticketing servers (BookMyShow / District / etc.)."""
        from backend.contacts import normalize_link
        from backend.scrapers.jsonld import extract_html_redirect_target, same_site

        current = url
        for _ in range(max_hops):
            allowed, _ = self.robots_allowed(current)
            if not allowed:
                return None
            host = self._host_key(current)
            self._pace(host)
            try:
                resp = self._client.get(
                    current,
                    timeout=min(self.timeout, 12.0),
                    headers={"User-Agent": self.user_agent},
                    follow_redirects=False,
                )
            except httpx.HTTPError:
                return None

            if resp.status_code in (301, 302, 303, 307, 308):
                loc = (resp.headers.get("location") or "").strip()
                if not loc:
                    return None
                nxt = urljoin(current, loc)
                if not same_site(nxt, url):
                    return normalize_link(nxt)
                if nxt == current:
                    return None
                current = nxt
                continue

            if resp.status_code == 200:
                target = extract_html_redirect_target(resp.text[:250_000], current)
                if target and not same_site(target, url):
                    return target
            return None
        return None
