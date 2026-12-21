"""Unit tests for backend/scrapers/http.py using an httpx MockTransport."""
import unittest

import httpx

from backend.scrapers.http import PoliteClient, RobotsDisallowed, SourceBlocked


class TestPoliteClient(unittest.TestCase):
    def _make_client(self, handler, delay_range=(3.0, 3.0)):
        sleeps = []
        now = [100.0]

        def fake_sleep(sec):
            sleeps.append(sec)
            now[0] += sec

        def fake_clock():
            return now[0]

        transport = httpx.MockTransport(handler)
        raw_client = httpx.Client(transport=transport)
        pc = PoliteClient(
            contact="test@example.com",
            delay_range=delay_range,
            client=raw_client,
            sleep_fn=fake_sleep,
            clock_fn=fake_clock,
        )
        return pc, sleeps

    def test_robots_allow_and_disallow(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nDisallow: /private/\nAllow: /events/\n")
            return httpx.Response(200, text="<html>ok</html>")

        pc, _ = self._make_client(handler, delay_range=(0.0, 0.0))
        resp = pc.get("https://events.test/events/1")
        self.assertEqual(resp.status_code, 200)
        with self.assertRaises(RobotsDisallowed):
            pc.get("https://events.test/private/secret")

    def test_per_host_delay_enforced(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/robots.txt":
                return httpx.Response(404, text="")
            return httpx.Response(200, text="ok")

        pc, sleeps = self._make_client(handler, delay_range=(4.0, 4.0))
        pc.get("https://events.test/a")
        pc.get("https://events.test/b")
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 4.0)

    def test_429_raises_source_blocked(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/robots.txt":
                return httpx.Response(404, text="")
            return httpx.Response(429, text="Too Many Requests")

        pc, _ = self._make_client(handler, delay_range=(0.0, 0.0))
        with self.assertRaises(SourceBlocked) as ctx:
            pc.get("https://events.test/page")
        self.assertEqual(ctx.exception.status_code, 429)


if __name__ == "__main__":
    unittest.main()
