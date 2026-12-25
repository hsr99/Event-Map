import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import places  # noqa: E402
from backend.geocoder import choose_area, resolve_venue_coordinates  # noqa: E402

VGP = "VGP, Shollinganallur, ECR Road, Injambakkam, Chennai"


class TestArea(unittest.TestCase):
    def test_last_neighbourhood_wins_over_roads(self):
        geo = resolve_venue_coordinates(VGP)
        self.assertEqual((geo["area"], geo["precision"]), ("Injambakkam", "area"))
        self.assertEqual(choose_area("ECR", geo), "Injambakkam")

    def test_neighbourhood_in_a_road_name_only_counts_alone(self):
        self.assertEqual(resolve_venue_coordinates("Hall, Velachery Main Road, Pallikaranai")["area"], "Pallikaranai")
        self.assertEqual(resolve_venue_coordinates("Hall, Velachery Main Road")["area"], "Velachery")

    def test_road_alone_is_rough(self):
        self.assertEqual(resolve_venue_coordinates("Sea Resort, ECR")["precision"], "road")

    def test_dotted_spelling(self):
        self.assertEqual(resolve_venue_coordinates("Hall, T. Nagar")["area"], "T Nagar")


class TestPinVenue(unittest.TestCase):
    def test_listing_site_name_stops_at_the_colon(self):
        self.assertEqual(places._venue_name("ITC Grand Chola: Chennai, No 63, Anna Salai"), "ITC Grand Chola")

    def test_saved_pin_is_used_without_a_lookup(self):
        row = {"name": "VGP, Injambakkam", "area": "Injambakkam", "lat": 12.91, "lng": 80.25}
        with mock.patch.object(places.store, "list_saved_pins", return_value=[row]), \
             mock.patch.object(places.httpx, "get") as get:
            geo = places.pin_venue(VGP)
        self.assertEqual((geo["lat"], geo["precision"]), (12.91, "saved"))
        get.assert_not_called()

    def test_lookup_rejects_roads_and_far_branches(self):
        hits = [
            {"category": "highway", "name": "VGP Road", "lat": "12.92", "lon": "80.25"},
            {"category": "tourism", "name": "VGP", "lat": "13.10", "lon": "80.20"},
            {"category": "tourism", "name": "VGP Universal Kingdom", "lat": "12.915", "lon": "80.251"},
        ]
        response = mock.Mock(json=mock.Mock(return_value=hits))
        with mock.patch.object(places.store, "list_saved_pins", return_value=[]), \
             mock.patch.object(places.store, "upsert_venues") as save, \
             mock.patch.object(places.httpx, "get", return_value=response), \
             mock.patch.object(places.time, "sleep"):
            geo = places.pin_venue(VGP)
        self.assertEqual((geo["lat"], geo["precision"]), (12.915, "lookup"))
        self.assertFalse(save.call_args.args[0][0]["is_verified"])

    def test_failed_lookup_falls_back_to_the_neighbourhood(self):
        with mock.patch.object(places.store, "list_saved_pins", return_value=[]), \
             mock.patch.object(places.httpx, "get", side_effect=OSError), \
             mock.patch.object(places.overture, "find_places", return_value=[]), \
             mock.patch.object(places.time, "sleep"):
            self.assertEqual(places.pin_venue(VGP)["precision"], "area")


if __name__ == "__main__":
    unittest.main()
