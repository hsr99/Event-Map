import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.confidence import assess  # noqa: E402

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
GOOD = {"date": "2026-12-26T18:00:00+05:30", "venue": "VGP, Injambakkam, Chennai", "area": "Injambakkam"}


def check(precision="lookup", event=None, **extra):
    return assess({**GOOD, **(event or {})}, precision=precision, now=NOW, **extra)


class TestConfidence(unittest.TestCase):
    def test_everything_passes(self):
        self.assertEqual(check(weekday="Saturday")["level"], "high")

    def test_wrong_weekday_and_duplicate_need_a_look(self):
        self.assertEqual(check(weekday="Sunday")["level"], "check")
        self.assertEqual(check(duplicates=[{"id": 4}])["reasons"], ["Duplicate: looks like #4"])

    def test_unknown_or_approximate_place(self):
        self.assertEqual(check("city")["level"], "check")
        self.assertIn("Area: map pin is approximate", check("area")["reasons"])

    def test_area_disagreeing_with_address(self):
        self.assertEqual(check(event={"area": "Adyar"})["level"], "check")

    def test_other_city_is_dropped_only_when_certain(self):
        self.assertEqual(check("area", {"venue": "Hall, Anna Nagar, Madurai"})["level"], "drop")
        self.assertEqual(check("area", {"venue": "Delhi Public School, OMR"})["level"], "check")

    def test_past_event_is_dropped(self):
        self.assertEqual(check(event={"date": "2026-11-01T18:00:00+05:30"})["level"], "drop")


if __name__ == "__main__":
    unittest.main()
