import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lead_gen_tool import (
    Lead,
    collect_site_leads,
    extract_emails,
    extract_social_links,
    guess_channel_name,
    guess_first_name,
    load_state,
    mark_website_done,
    remember_lead,
    save_state,
)


class LeadGenToolTests(unittest.TestCase):
    def test_extract_emails_filters_examples(self):
        text = "Reach us: Admin@Example.com and hello@realco.io and logo@realco.io.png"
        self.assertEqual(extract_emails(text), ["hello@realco.io"])

    def test_extract_social_links(self):
        links = [
            "https://youtube.com/@realco",
            "https://www.linkedin.com/company/realco",
            "https://realco.io/contact",
        ]
        social = extract_social_links(links)
        self.assertIn("https://youtube.com/@realco", social["youtube"])
        self.assertIn("https://www.linkedin.com/company/realco", social["linkedin"])
        self.assertEqual(set(), social["instagram"])

    def test_guess_first_name(self):
        self.assertEqual(guess_first_name("john.doe77@company.org"), "John")
        self.assertEqual(guess_first_name("_@company.org"), "Unknown")

    def test_guess_channel_name(self):
        title = "RealCo - Growth Agency"
        meta = {"og:site_name": "RealCo Official"}
        self.assertEqual(guess_channel_name(title, meta, "realco.io"), "RealCo Official")

    def test_state_persistence_and_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            state_path = Path(tmp_dir) / "state.json"
            state = load_state(state_path)

            lead = Lead(
                first_name="Sam",
                channel_name="Channel",
                email="sam@example.org",
                youtube_or_social_links="https://youtube.com/@channel",
                source_website="https://example.org",
                niche="tech",
                location="west",
                country="US",
                city="SF",
            )
            remember_lead(state, lead)
            remember_lead(state, lead)
            mark_website_done(state, "https://example.org")
            mark_website_done(state, "https://example.org")
            save_state(state_path, state)

            loaded = load_state(state_path)
            self.assertEqual(1, len(loaded["leads_by_email"]))
            self.assertEqual(["https://example.org"], loaded["processed_websites"])

    def test_max_pages_does_not_mark_website_done_when_queue_remains(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            state_path = Path(tmp_dir) / "state.json"
            state = load_state(state_path)
            html = '<html><head><title>A</title></head><body><a href="/next">n</a>mail@test.com</body></html>'

            with patch("lead_gen_tool.fetch_html", return_value=html):
                collect_site_leads(
                    website="https://example.org",
                    niche="",
                    location="",
                    country="",
                    city="",
                    max_pages=1,
                    timeout=5,
                    state=state,
                    state_path=state_path,
                )

            loaded = load_state(state_path)
            self.assertEqual([], loaded["processed_websites"])
            progress = loaded["website_progress"]["https://example.org"]
            self.assertTrue(progress["queue"], "queue should remain for resume")


if __name__ == "__main__":
    unittest.main()
