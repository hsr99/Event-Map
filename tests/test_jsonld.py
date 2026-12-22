"""Unit tests for backend/scrapers/jsonld.py and web extraction helpers (offline, no network or DB)."""
import unittest

from bs4 import BeautifulSoup

from backend.scrapers import in_chennai
from backend.scrapers.jsonld import (
    extract_jsonld_events,
    extract_jsonld_links,
    find_event_links as _find_event_links,
    infer_prize_pool as _infer_prize_pool,
    is_form_url as _is_form_url,
    jsonld_to_event,
)

LUMA_HTML = """<!doctype html>
<html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Event",
  "name": "Chennai Indie Synth Night",
  "startDate": "2026-12-20T13:30:00Z",
  "endDate": "2026-12-20T16:30:00Z",
  "eventStatus": "https://schema.org/EventScheduled",
  "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
  "url": "https://lu.ma/chennai-synth",
  "image": ["https://images.lumacdn.com/poster.jpg"],
  "description": "<p>Live analog synths in Adyar.</p>",
  "location": {
    "@type": "Place",
    "name": "The Backyard",
    "address": {
      "@type": "PostalAddress",
      "streetAddress": "3rd Main Rd, Gandhi Nagar",
      "addressLocality": "Adyar"
    },
    "geo": {
      "@type": "GeoCoordinates",
      "latitude": 13.0078,
      "longitude": 80.2552
    }
  },
  "offers": {
    "@type": "Offer",
    "price": "299",
    "priceCurrency": "USD"
  },
  "organizer": {"@type": "Organization", "name": "Madras Sound Club"}
}
</script>
</head><body></body></html>
"""

ITEMLIST_HTML = """<!doctype html>
<html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "ItemList",
  "itemListElement": [
    {"@type": "ListItem", "position": 1, "url": "/events/open-mic"},
    {"@type": "ListItem", "position": 2, "item": {"@type": "Event", "url": "https://example.com/events/pottery"}}
  ]
}
</script>
</head></html>
"""


class TestJsonLd(unittest.TestCase):
    def test_luma_event_mapping_and_ist_conversion(self):
        nodes = extract_jsonld_events(LUMA_HTML)
        self.assertEqual(len(nodes), 1)
        ev = jsonld_to_event(nodes[0], "https://lu.ma/chennai-synth")

        self.assertEqual(ev["title"], "Chennai Indie Synth Night")
        # 13:30 UTC == 19:00 IST
        self.assertEqual(ev["date"], "2026-12-20T19:00:00+05:30")
        self.assertEqual(ev["end_date"], "2026-12-20T22:00:00+05:30")
        self.assertEqual(ev["venue"], "The Backyard, 3rd Main Rd, Gandhi Nagar")
        self.assertEqual(ev["area"], "Adyar")
        self.assertAlmostEqual(ev["lat"], 13.0078)
        self.assertAlmostEqual(ev["lng"], 80.2552)
        self.assertTrue(in_chennai(ev["lat"], ev["lng"]))
        self.assertEqual(ev["price"], 299)
        self.assertFalse(ev["is_free"])
        self.assertIn("non_inr_price", ev["flags"])
        self.assertEqual(ev["description"], "Live analog synths in Adyar.")
        self.assertEqual(ev["image"], "https://images.lumacdn.com/poster.jpg")
        self.assertEqual(ev["organizer"], "Madras Sound Club")

    def test_itemlist_link_extraction(self):
        links = extract_jsonld_links(ITEMLIST_HTML, "https://example.com/chennai")
        self.assertEqual(
            links,
            ["https://example.com/events/open-mic", "https://example.com/events/pottery"],
        )

    def test_outside_chennai_coords(self):
        self.assertFalse(in_chennai(12.9716, 77.5946))  # Bengaluru

    def test_online_and_cancelled_flags(self):
        node = {
            "@type": "Event",
            "name": "Remote Webinar",
            "startDate": "2026-12-25",
            "eventStatus": "https://schema.org/EventCancelled",
            "eventAttendanceMode": "https://schema.org/OnlineEventAttendanceMode",
            "location": {"@type": "VirtualLocation"},
        }
        ev = jsonld_to_event(node, "https://example.com/webinar")
        self.assertIn("cancelled", ev["flags"])
        self.assertIn("online_only", ev["flags"])
        self.assertEqual(ev["date"], "2026-12-25T18:00:00+05:30")


class TestWebHelpers(unittest.TestCase):
    def test_prize_pool_inference(self):
        self.assertEqual(_infer_prize_pool("Total prize pool ₹15000 for winners"), "₹15,000")
        self.assertEqual(_infer_prize_pool("Total Price Pool Rs. 25,000"), "₹25,000")
        self.assertEqual(_infer_prize_pool("Win cash prize of INR 5000 + certificates"), "₹5,000")
        self.assertEqual(_infer_prize_pool("Prizes worth ₹50k"), "₹50k")
        self.assertEqual(_infer_prize_pool("a sprintathon with a 15000 rupee prize pool."), "₹15,000")
        self.assertIsNone(_infer_prize_pool("Registration fee ₹250 per participant"))

    def test_find_event_links_separates_form_and_official_site(self):
        html = """
        <a href="https://forms.gle/abc123">Register Now</a>
        <a href="https://monolith.sbctems.tech/">Official Website</a>
        """
        soup = BeautifulSoup(html, "html.parser")
        booking, website = _find_event_links(soup, "https://www.knowafest.com/event/monolith", {})
        self.assertEqual(booking, "https://forms.gle/abc123")
        self.assertEqual(website, "https://monolith.sbctems.tech/")
        self.assertTrue(_is_form_url(booking))
        self.assertFalse(_is_form_url(website))

    def test_find_event_links_falls_back_to_page_url_when_form_only(self):
        html = '<a href="https://docs.google.com/forms/d/e/1FAIpQL/viewform">Register</a>'
        soup = BeautifulSoup(html, "html.parser")
        booking, website = _find_event_links(soup, "https://www.knowafest.com/event/red-zone-ctf-2026", {})
        self.assertEqual(booking, "https://docs.google.com/forms/d/e/1FAIpQL/viewform")
        self.assertEqual(website, "https://www.knowafest.com/event/red-zone-ctf-2026")

    def test_find_event_links_deduplicates_when_only_website_present(self):
        html = '<a href="https://monolith.sbctems.tech/">Official Website</a>'
        soup = BeautifulSoup(html, "html.parser")
        booking, website = _find_event_links(soup, "https://www.knowafest.com/event/monolith", {})
        self.assertEqual(booking, "https://monolith.sbctems.tech/")
        self.assertIsNone(website)


if __name__ == "__main__":
    unittest.main()
