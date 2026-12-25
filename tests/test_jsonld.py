"""Unit tests for backend/scrapers/jsonld.py and web extraction helpers (offline, no network or DB)."""
from datetime import datetime, timezone
import unittest

from bs4 import BeautifulSoup

from backend.contacts import normalize_link
from backend.geocoder import resolve_venue_coordinates
from backend.scrapers import in_chennai
from backend.scrapers.jsonld import (
    extract_html_redirect_target,
    extract_jsonld_events,
    extract_jsonld_links,
    find_event_links as _find_event_links,
    find_same_site_ticket_redirect,
    infer_prize_pool as _infer_prize_pool,
    is_form_url as _is_form_url,
    jsonld_to_event,
)
from backend.scrapers.chennaievent import extract_chennaievent_listings
from backend.scrapers.karnatikbuzz import extract_karnatikbuzz_festivals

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

    def test_strip_tracking_params(self):
        self.assertEqual(
            normalize_link("https://www.district.in/events/standup-chennai?ref=allevents&utm_source=allevents&utm_medium=web"),
            "https://www.district.in/events/standup-chennai",
        )
        self.assertEqual(
            normalize_link("https://in.bookmyshow.com/events/gig/ET004123?id=42&ref=ae&fbclid=xyz"),
            "https://in.bookmyshow.com/events/gig/ET004123?id=42",
        )

    def test_allevents_inline_and_redirect_param_unwrapping(self):
        # 1. Inline JSON ticket_url (e.g. AllEvents script state)
        page_html = (
            '<script>window.__EVENT__ = {"ticket_url": "https:\\/\\/www.district.in\\/events\\/jazz-night?ref=allevents&utm_source=ae"};</script>'
        )
        soup = BeautifulSoup(page_html, "html.parser")
        booking, website = _find_event_links(soup, "https://allevents.in/chennai/jazz-night/80001", {}, page_html=page_html)
        self.assertEqual(booking, "https://www.district.in/events/jazz-night")
        self.assertIsNone(website)

        # 2. Embedded ?url= param inside an aggregator redirect link
        html_param = (
            '<a href="https://allevents.in/manage/tickets/book.php?event_id=80001'
            '&url=https%3A%2F%2Fin.bookmyshow.com%2Fevents%2Fshow%2FET001%3Fref%3Dallevents">Find Tickets</a>'
        )
        soup2 = BeautifulSoup(html_param, "html.parser")
        booking2, _ = _find_event_links(soup2, "https://allevents.in/chennai/show/80001", {})
        self.assertEqual(booking2, "https://in.bookmyshow.com/events/show/ET001")

        # 3. Same-site go.php button (data-ehref) and book.php redirect detected for HTTP hop resolution
        html_btn = '<button class="eps-ticket-button" href="" data-ehref="https://allevents.in/go.php?event_id=3900031141255529&data=abc&ref=exit-page">Tickets</button>'
        soup_btn = BeautifulSoup(html_btn, "html.parser")
        self.assertEqual(
            find_same_site_ticket_redirect(soup_btn, "https://allevents.in/chennai/evolve-2027/3900031141255529", {}),
            "https://allevents.in/go.php?event_id=3900031141255529&data=abc&ref=exit-page",
        )
        html_hop = '<a href="/manage/tickets/book.php?event_id=80001">Find Tickets</a>'
        soup3 = BeautifulSoup(html_hop, "html.parser")
        self.assertEqual(
            find_same_site_ticket_redirect(soup3, "https://allevents.in/chennai/show/80001", {}),
            "https://allevents.in/manage/tickets/book.php?event_id=80001",
        )

        # 4. HTML meta-refresh / JS redirect / AllEvents go.php data-source extraction
        refresh_html = '<meta http-equiv="refresh" content="0;url=https://www.district.in/events/rock?utm_source=allevents">'
        self.assertEqual(
            extract_html_redirect_target(refresh_html, "https://allevents.in/manage/tickets/book.php?event_id=80001"),
            "https://www.district.in/events/rock",
        )
        gophp_html = (
            '<script>let redirecting_url = new URL("https:\\/\\/in.bookmyshow.com\\/events\\/nck-s-euphoria-2027\\/et1497bhx7?utm_source=allevents").hostname;'
            'window.location.href="https:\\/\\/www.stay22.com\\/allez\\/roam?aid=allevents";</script>'
        )
        self.assertEqual(
            extract_html_redirect_target(gophp_html, "https://allevents.in/go.php?event_id=3900031298847358"),
            "https://in.bookmyshow.com/events/nck-s-euphoria-2027/et1497bhx7",
        )

    def test_karnatikbuzz_festival_grouping_and_sabha_geocoding(self):
        sample_html = """
        <script>
        const venueNames = {
            'ngs-main': "Narada Gana Sabha Main Hall, Alwarpet",
            'ttk': "The Music Academy, TTK Road, Royapettah"
        };
        const festivals = {
            'academy': "100th Annual Conference & Concerts"
        };
        const sabhaToVenue = {'academy': 'ttk', 'ngs': 'ngs-main'};
        const events = [
            {date: "2026-12-20",day: "Sunday",time_start: "04:00 PM",time_end: "",sabha: "academy",genre: "vocal",main_artist: "Past Artist",accompanists: "",is_ticketed: false,venue_loc: "ttk",festival: "",details: ""},
            {date: "2026-12-24",day: "Thursday",time_start: "04:30 PM",time_end: "",sabha: "academy",genre: "vocal",main_artist: "Ranjani & Gayatri",accompanists: "L. Ramakrishnan (Violin)",is_ticketed: true,venue_loc: "ttk",festival: "",details: "Evening concert"},
            {date: "2026-12-25",day: "Friday",time_start: "09:00 AM",time_end: "",sabha: "academy",genre: "lecdem",main_artist: "Dr. R. Hemalatha",accompanists: "",is_ticketed: false,venue_loc: "ttk",festival: "",details: "Lec-dem on ragas"}
        ];
        </script>
        """
        ref = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        fests = extract_karnatikbuzz_festivals(sample_html, "https://karnatikbuzz.com/", now=ref)
        self.assertEqual(len(fests), 1)
        f = fests[0]
        self.assertIn("100th Annual Conference & Concerts", f["title"])
        self.assertIn("The Music Academy", f["title"])
        self.assertEqual(len(f["schedule"]), 2)  # past concert skipped
        self.assertEqual(f["schedule"][0]["artist"], "Ranjani & Gayatri")
        self.assertEqual(f["schedule"][0]["time"], "16:30")
        self.assertFalse(f["schedule"][0]["is_free"])
        self.assertTrue(f["schedule"][1]["is_free"])
        self.assertFalse(f["is_free"])  # festival has ticketed slots
        geo = resolve_venue_coordinates(f["venue"], f["area"])
        self.assertEqual(geo["precision"], "venue")
        self.assertEqual(geo["area"], "Royapettah")

    def test_chennaievent_card_parsing_and_venue_grouping(self):
        sample_html = """
        <div class="card event-card" data-hour="7">
          <a href="https://www.chennaievent.com/event-view.php?event_id=AAA"><img src="https://www.chennaievent.com/photo_folder/a.jpg"/></a>
          <div class="card-body">
            <p><b>Chennai A. Srikanth Bhagavathar</b></p>
            <p>Namasankeerthanam</p>
            <p>Sastra University - Chennai Campus</p>
            <p>@ 7:00 AM</p>
            <div><span><b>Vadapalani</b></span><span>Free</span></div>
          </div>
        </div>
        <div class="card event-card" data-hour="18">
          <a href="https://www.chennaievent.com/event-view.php?event_id=BBB"><img src="https://www.chennaievent.com/photo_folder/b.jpg"/></a>
          <div class="card-body">
            <p><b>T. M. Krishna</b></p>
            <p>Vocal</p>
            <p>Sastra University - Chennai Campus</p>
            <p>@ 6:30 PM</p>
            <div><span><b>Vadapalani</b></span><span>Ticketed</span></div>
          </div>
        </div>
        """
        ref = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        items = extract_chennaievent_listings(sample_html, "https://www.chennaievent.com/", now=ref)
        self.assertEqual(len(items), 1)
        ev = items[0]
        self.assertIn("Sastra University", ev["title"])
        self.assertEqual(len(ev["schedule"]), 2)
        self.assertEqual(ev["schedule"][0]["time"], "07:00")
        self.assertEqual(ev["schedule"][1]["time"], "18:30")
        self.assertFalse(ev["is_free"])
        self.assertTrue(ev["schedule"][0]["is_free"])
        self.assertFalse(ev["schedule"][1]["is_free"])


if __name__ == "__main__":
    unittest.main()
