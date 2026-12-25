import csv
import gzip
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import overture, places  # noqa: E402

ROWS = [
    ("Hard Rock Fitness", 13.06, 80.24),
    ("Mirabilis Lounge", 12.92, 80.25),
    ("Sir Mutha Venkatasubba Rao Concert Hall", 13.07, 80.24),
    ("Decathlon - Nolambur", 13.07, 80.17),
    ("V7 Hotel", 13.03, 80.15),
    ("V7 Hotel", 13.08, 80.21),
]


class TestOverture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "places.csv.gz"
        with gzip.open(path, "wt", encoding="utf-8", newline="") as out:
            csv.writer(out).writerows(ROWS)
        patch = mock.patch.object(overture, "PLACES_FILE", path)
        patch.start()
        self.addCleanup(patch.stop)
        overture._index.cache_clear()
        self.addCleanup(overture._index.cache_clear)

    def names(self, query):
        return [name for name, _, _ in overture.find_places(query)]

    def test_spelling_slips_are_forgiven(self):
        self.assertEqual(self.names("Sir Muta Venkatasubba Rao Concert Hall"), [ROWS[2][0]])
        self.assertEqual(self.names("Decathlon Nolambur"), [ROWS[3][0]])

    def test_a_different_word_is_a_different_place(self):
        for query in ("Hard Rock Cafe", "Mirabilis", "Music Academy"):
            self.assertEqual(self.names(query), [], query)

    def test_two_branches_are_not_guessed(self):
        self.assertIsNone(places._search_overture("V7 Hotel", ""))
        self.assertIsNotNone(places._search_overture("Decathlon Nolambur", ""))


if __name__ == "__main__":
    unittest.main()
