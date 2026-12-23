"""Focused regression tests for the Global Intelligence landing page and build output."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402


class GlobalIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.cfg = engine.load_config(ROOT / "config.json")

    def test_landing_page_has_form_endpoint_and_search_metadata(self):
        rendered = engine.global_intelligence_page(self.cfg)
        self.assertIn('id="gi-request-form"', rendered)
        self.assertIn(f'data-lead-endpoint="{self.cfg["lead_api_url"]}"', rendered)
        self.assertIn('name="email"', rendered)
        self.assertIn('name="brief"', rendered)
        self.assertIn('aria-label="Target market"', rendered)
        self.assertIn('rel="canonical"', rendered)
        self.assertIn('application/ld+json', rendered)
        self.assertIn("Please do not include confidential or sensitive information", rendered)

    def test_report_pages_are_generated_and_listed_in_sitemap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(
                json.dumps(self.cfg), encoding="utf-8"
            )
            files = engine.render_site(
                root, self.cfg, [], write=False,
                now=datetime(2026, 12, 23, tzinfo=timezone.utc),
            )
        self.assertIn("intelligence/index.html", files)
        for slug in ("dubai-usa-india", "pune-business-opportunity", "global-market-outlook"):
            path = f"intelligence/reports/{slug}.html"
            self.assertIn(path, files)
            self.assertIn(f"{self.cfg['site_url']}/{path}", files["sitemap.xml"])

    def test_static_build_copies_intelligence_and_report_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            dest = Path(tmp) / "dist"
            root.mkdir()
            for name in ("index.html", "sitemap.xml", "news-sitemap.xml", "robots.txt"):
                (root / name).write_text("fixture", encoding="utf-8")
            for directory in ("en", "hi", "assets", "intelligence/reports"):
                (root / directory).mkdir(parents=True, exist_ok=True)
            (root / "en/index.html").write_text("english", encoding="utf-8")
            (root / "hi/index.html").write_text("hindi", encoding="utf-8")
            (root / "assets/global-intelligence.css").write_text("css", encoding="utf-8")
            (root / "intelligence/index.html").write_text("lab", encoding="utf-8")
            (root / "intelligence/reports/dubai-usa-india.html").write_text("report", encoding="utf-8")

            engine.build_site(root, dest)

            self.assertEqual((dest / "intelligence/index.html").read_text(encoding="utf-8"), "lab")
            self.assertEqual(
                (dest / "intelligence/reports/dubai-usa-india.html").read_text(encoding="utf-8"),
                "report",
            )
            self.assertTrue((dest / "assets/global-intelligence.css").is_file())

    def test_responsive_and_reduced_motion_styles_exist(self):
        css = (ROOT / "assets/global-intelligence.css").read_text(encoding="utf-8")
        self.assertIn("@media (max-width: 1100px)", css)
        self.assertIn("@media (max-width: 680px)", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)


if __name__ == "__main__":
    unittest.main()
