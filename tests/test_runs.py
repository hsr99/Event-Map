"""Unit tests for backend/scrapers/runs.py (cooldowns, queue, due sources) with a fake store."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.scrapers import runs


class FakeStore:
    def __init__(self, *, sources=None, scrape_runs=None, agents=None):
        self.sources = list(sources or [])
        self.scrape_runs = list(scrape_runs or [])
        self.agents = dict(agents or {})
        self._next_id = 100

    def list_scrape_sources(self, kind=None, enabled_only=False):
        out = self.sources
        if kind:
            out = [s for s in out if s["kind"] == kind]
        if enabled_only:
            out = [s for s in out if s.get("enabled")]
        return out

    def create_scrape_run(self, *, kind, source_id=None, trigger="manual", status="queued"):
        self._next_id += 1
        row = {
            "id": self._next_id,
            "kind": kind,
            "source_id": source_id,
            "trigger": trigger,
            "status": status,
            "queued_at": datetime.now(timezone.utc).isoformat(),
        }
        self.scrape_runs.insert(0, row)
        return row

    def list_scrape_runs(self, limit=50, kind=None):
        out = self.scrape_runs
        if kind:
            out = [r for r in out if r["kind"] == kind]
        return out[:limit]

    def update_scrape_run(self, run_id, fields):
        for r in self.scrape_runs:
            if r["id"] == run_id:
                r.update(fields)
                return r
        return None

    def get_agent(self, name):
        return self.agents.get(name)


class TestRuns(unittest.TestCase):
    def test_instagram_4h_cooldown(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        fs = FakeStore(
            scrape_runs=[
                {
                    "id": 1,
                    "kind": "instagram",
                    "status": "done",
                    "started_at": (now - timedelta(hours=1, minutes=30)).isoformat(),
                    "finished_at": (now - timedelta(hours=1, minutes=20)).isoformat(),
                }
            ]
        )
        cd = runs.instagram_cooldown_left(now=now, store_mod=fs)
        self.assertIsNotNone(cd)
        left, _ = cd
        self.assertEqual(runs.format_duration(left), "2h 30m")

        # After 4h, cooldown is gone.
        self.assertIsNone(runs.instagram_cooldown_left(now=now + timedelta(hours=3), store_mod=fs))

    def test_instagram_24h_block_cooldown(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        fs = FakeStore(
            scrape_runs=[
                {
                    "id": 2,
                    "kind": "instagram",
                    "status": "blocked",
                    "finished_at": (now - timedelta(hours=10)).isoformat(),
                }
            ]
        )
        cd = runs.instagram_cooldown_left(now=now, store_mod=fs)
        self.assertIsNotNone(cd)
        left, reason = cd
        self.assertIn("24h", reason)
        self.assertEqual(runs.format_duration(left), "14h")

    def test_due_web_sources(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        fs = FakeStore(
            sources=[
                {"id": 1, "kind": "web", "enabled": True, "last_run_at": None},
                {"id": 2, "kind": "web", "enabled": True, "last_run_at": (now - timedelta(hours=7)).isoformat()},
                {"id": 3, "kind": "web", "enabled": True, "last_run_at": (now - timedelta(hours=2)).isoformat()},
                {"id": 4, "kind": "web", "enabled": False, "last_run_at": None},
            ]
        )
        due_ids = [s["id"] for s in runs.due_web_sources(now=now, store_mod=fs)]
        self.assertEqual(due_ids, [1, 2])

    def test_claim_oldest_queued(self):
        fs = FakeStore(
            scrape_runs=[
                {"id": 20, "kind": "instagram", "status": "queued", "queued_at": "2026-12-16T11:00:00+00:00"},
                {"id": 10, "kind": "instagram", "status": "queued", "queued_at": "2026-12-16T10:00:00+00:00"},
            ]
        )
        claimed = runs.claim_next("instagram", store_mod=fs)
        self.assertEqual(claimed["id"], 10)
        self.assertEqual(claimed["status"], "running")

    def test_agent_online_window(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        fs = FakeStore(
            agents={
                "instagram_local": {"name": "instagram_local", "last_seen": (now - timedelta(seconds=45)).isoformat()}
            }
        )
        self.assertTrue(runs.agent_status(now=now, store_mod=fs)["online"])
        self.assertFalse(runs.agent_status(now=now + timedelta(minutes=5), store_mod=fs)["online"])


if __name__ == "__main__":
    unittest.main()
