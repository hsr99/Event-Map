"""Unit tests for backend/classify.py (keyword rules, no LLM calls)."""
import unittest

from backend.classify import classify_event, classify_keywords, clean_description, summarize_description


class TestClassify(unittest.TestCase):
    def test_concerts(self):
        self.assertEqual(classify_keywords("Indie Live Music & DJ Night"), "concerts")
        self.assertEqual(classify_keywords("Margazhi Carnatic Kutcheri"), "concerts")

    def test_tech_events(self):
        self.assertEqual(classify_keywords("Chennai Python & AI Developer Meetup"), "tech-events")
        self.assertEqual(classify_keywords("FOSS United Hackathon"), "tech-events")

    def test_college_culturals(self):
        self.assertEqual(classify_keywords("Saarang Inter-College Cultural Fest"), "college-culturals")
        self.assertEqual(classify_keywords("Annual Department Symposium"), "college-culturals")

    def test_movies(self):
        self.assertEqual(classify_keywords("Indie Short Film Screening & Discussion"), "movies")

    def test_social_gatherings(self):
        self.assertEqual(classify_keywords("Sunday Pottery Workshop in Adyar"), "social-gatherings")
        self.assertEqual(classify_keywords("Koyambedu Heritage Photowalk"), "social-gatherings")

    def test_fallback_without_llm(self):
        self.assertIsNone(classify_keywords("Mystery Gathering"))
        self.assertEqual(classify_event("Mystery Gathering", allow_llm=False), "social-gatherings")

    def test_clean_and_trim_description(self):
        messy = (
            "PROMPTX 2026 \u2013 THINK \u2022 PROMPT!The Department of CSE presents PROMPTX 2026."
            "Participants explore prompt engineering and compete for cash prizes."
            "Join us and experience the future of AI-powered innovation today!"
        )
        cleaned = clean_description(messy)
        self.assertNotIn("\u2013", cleaned)
        self.assertNotIn("\u2014", cleaned)
        self.assertIn("! The Department", cleaned)
        self.assertIn(". Participants", cleaned)

        trimmed = summarize_description("PROMPTX 2026", messy, allow_llm=False)
        self.assertLessEqual(len(trimmed), 240)
        self.assertNotIn("Join us", trimmed)


if __name__ == "__main__":
    unittest.main()
