import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.extractor import vlm_to_event  # noqa: E402
from backend.geocoder import resolve_venue_coordinates  # noqa: E402


class TestPrice(unittest.TestCase):
    def test_missing_or_vague_price_is_not_free(self):
        for text in (None, "", "DM to register"):
            ev = vlm_to_event({"ticket_price": text})
            self.assertFalse(ev["is_free"], text)
            self.assertIn("price", ev["needs_review"], text)

    def test_free_for_some_is_not_free(self):
        ev = vlm_to_event({"ticket_price": "Rs.500, free for women"})
        self.assertFalse(ev["is_free"])
        self.assertIn("price", ev["needs_review"])

    def test_stated_price(self):
        for text, price, free in (("Free", 0, True), ("Rs.0", 0, True), ("Rs.299", 299, False)):
            ev = vlm_to_event({"ticket_price": text})
            self.assertEqual((ev["price"], ev["is_free"]), (price, free), text)
            self.assertNotIn("price", ev["needs_review"], text)


class TestLocation(unittest.TestCase):
    def test_short_area_name_inside_a_word_does_not_match(self):
        self.assertEqual(resolve_venue_coordinates("Secretariat")["precision"], "city")

    def test_whole_word_matches(self):
        self.assertEqual(resolve_venue_coordinates("Beach resort, ECR, Chennai")["area"], "ECR")
        self.assertEqual(resolve_venue_coordinates("Tidel Park, OMR")["precision"], "venue")


if __name__ == "__main__":
    unittest.main()
