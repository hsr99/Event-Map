import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.scrapers import instagram, runs  # noqa: E402
from tools import watch_instagram  # noqa: E402


class TestFailedPostRetry(unittest.TestCase):
    def test_post_that_errors_is_not_marked_seen(self):
        post = {"shortcode": "abc", "date": datetime.now(timezone.utc), "image_url": "x", "pinned": False}
        saved = {}
        with mock.patch.object(instagram, "ensure_ready", return_value=(True, "")), \
             mock.patch.object(instagram, "load_seen", return_value={}), \
             mock.patch.object(instagram, "save_seen", side_effect=saved.update), \
             mock.patch.object(instagram, "fetch_posts", return_value=[post]), \
             mock.patch.object(instagram, "handle_post", side_effect=OSError("download failed")), \
             mock.patch.object(instagram, "pause"), \
             mock.patch.object(instagram.store, "mark_url_seen") as mark, \
             mock.patch.object(instagram.store, "touch_source_last_run"):
            res = instagram.run_instagram_sources([{"id": 1, "target": "someone"}])

        self.assertEqual(res["log"][0]["outcome"], "retry")
        self.assertEqual(saved["someone"], [])
        mark.assert_not_called()


class TestManualRunCooldown(unittest.TestCase):
    def _main(self, cooldown, result=None, error=None):
        with mock.patch.object(sys, "argv", ["watch_instagram.py"]), \
             mock.patch.object(watch_instagram.store, "list_scrape_sources", return_value=[{"id": 1}]), \
             mock.patch.object(watch_instagram.store, "create_scrape_run", return_value={"id": 7}) as create, \
             mock.patch.object(watch_instagram.runs, "instagram_cooldown_left", return_value=cooldown), \
             mock.patch.object(watch_instagram.runs, "finish") as finish, \
             mock.patch.object(watch_instagram, "run_instagram_sources",
                               return_value=result, side_effect=error) as scrape:
            try:
                code = watch_instagram.main()
            except KeyboardInterrupt:
                code = "interrupted"
        return code, create, finish, scrape

    def test_cooldown_stops_the_run(self):
        code, create, _, scrape = self._main((timedelta(hours=1), "Cooldown."))
        self.assertEqual(code, 3)
        create.assert_not_called()
        scrape.assert_not_called()

    def test_run_is_recorded(self):
        result = {"status": "done", "found": 1, "added": 1, "published": 0,
                  "skipped": 0, "log": [], "error": None}
        _, _, finish, _ = self._main(None, result=result)
        self.assertEqual(finish.call_args.kwargs["status"], "done")

    def test_interrupted_run_is_closed(self):
        code, _, finish, _ = self._main(None, error=KeyboardInterrupt())
        self.assertEqual(code, "interrupted")
        self.assertEqual(finish.call_args.kwargs["status"], "failed")

    def test_dead_running_row_stops_blocking(self):
        now = datetime.now(timezone.utc)

        class Store:
            def __init__(self, age):
                self.row = {"status": "running", "started_at": (now - age).isoformat()}

            def list_scrape_runs(self, limit=20, kind=None):
                return [self.row]

        self.assertIsNotNone(runs.instagram_cooldown_left(now=now, store_mod=Store(timedelta(hours=1))))
        self.assertIsNone(runs.instagram_cooldown_left(now=now, store_mod=Store(timedelta(hours=5))))


if __name__ == "__main__":
    unittest.main()
