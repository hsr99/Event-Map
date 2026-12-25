"""One post and one page all the way through each scraper, with no network or database."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import places, store  # noqa: E402
from backend.scrapers import instagram, web  # noqa: E402

SOON = (datetime.now(timezone.utc) + timedelta(days=10)).strftime("%Y-%m-%d")


def image():
    img = Image.new("RGB", (600, 600), "white")
    draw = ImageDraw.Draw(img)
    for i in range(0, 600, 40):
        draw.rectangle([i, i, i + 20, 600], fill=(i % 255, 40, 90))
    out = BytesIO()
    img.save(out, format="JPEG")
    return out.getvalue()


def details(**extra):
    return {"title": "Pottery Workshop", "category": "social-gatherings", "date": f"{SOON}T18:00:00+05:30",
            "end_date": None, "venue": "Clay Room, Adyar", "area": "Adyar", "price": 500, "is_free": False,
            "isFree": False, "price_known": True, "description": "", "booking_link": "", "contact_phone": "",
            "instagram": "", "website_url": "", "prize_pool": "", "needs_review": [], "backend": "test",
            "raw": {}, **extra}


class Pipeline(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(store, "create_event"),
            mock.patch.object(store, "upload_poster", return_value="https://x/p.jpg"),
            mock.patch.object(store, "find_submission_by_source_url", return_value=None),
            mock.patch.object(store, "find_submission_by_hash", return_value=None),
            mock.patch.object(store, "find_duplicates", return_value=[]),
            mock.patch.object(places.store, "list_saved_pins", return_value=[
                {"name": "Clay Room, Adyar", "area": "Adyar", "lat": 13.006, "lng": 80.257}]),
        ]
        mocks = [p.start() for p in patches]
        self.addCleanup(mock.patch.stopall)
        self.create = mocks[0]

    def saved(self):
        event = self.create.call_args.args[0]
        return event, self.create.call_args.kwargs["extracted_data"]["confidence"]

    def test_instagram_post(self):
        post = {"shortcode": "abc", "date": datetime.now(timezone.utc), "image_url": "https://x/i.jpg",
                "caption": "Workshop", "format": "image"}
        response = mock.Mock(content=image())
        with mock.patch.object(instagram.httpx, "get", return_value=response), \
             mock.patch.object(instagram, "check_caption",
                               return_value={"announces_event": "yes", "in_chennai": "yes", "reason": ""}), \
             mock.patch.object(instagram, "extract_poster_details", return_value=details()):
            outcome, _ = instagram.handle_post("clayroom", post, auto_publish=True)
        event, confidence = self.saved()
        self.assertEqual((outcome, event["status"], confidence["level"]), ("published", "published", "high"))

    def test_web_page_read_by_the_model(self):
        client = mock.Mock()
        client.get.return_value = mock.Mock(content=image())
        with mock.patch.object(web, "extract_poster_details", return_value=details()):
            outcome, _, _ = web._process_unstructured(
                "<p>Workshop</p>", "https://x/e", "https://x/i.jpg", client, {"id": 1, "name": "x"},
                {"remaining": 5}, False, datetime.now(timezone.utc))
        event, confidence = self.saved()
        self.assertEqual((outcome, event["status"], confidence["level"]), ("added", "review", "high"))

    def test_web_structured_data(self):
        node = {"@type": "Event", "name": "Pottery Workshop", "startDate": f"{SOON}T18:00:00+05:30",
                "offers": {"price": "500", "priceCurrency": "INR"},
                "location": {"name": "Clay Room", "address": {"addressLocality": "Adyar"}}}
        client = mock.Mock()
        client.get.return_value = mock.Mock(content=image())
        outcome, _ = web._process_structured(
            node, "https://x/e2", "https://x/i.jpg", client, {"id": 1, "name": "x", "auto_publish": True},
            {"remaining": 0}, False, datetime.now(timezone.utc))
        event, confidence = self.saved()
        self.assertEqual((outcome, event["status"], confidence["level"]), ("published", "published", "high"))


if __name__ == "__main__":
    unittest.main()
