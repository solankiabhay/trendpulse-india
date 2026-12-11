import json
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import coverage_freshness_audit as audit


class CoverageFreshnessAuditTests(unittest.TestCase):
    def test_language_category_and_freshness_are_split(self):
        now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
        posts = [
            {"id": "en-a", "lang": "en", "category": "technology",
             "published_at": "2026-12-11T10:00:00+00:00", "title": "English latest"},
            {"id": "hi-b", "lang": "hi", "category": "india",
             "published_at": "2026-12-04T10:00:00+00:00", "title": "Hindi latest"},
        ]
        result = audit.freshness_summary(posts, now)
        self.assertEqual(result["by_language"]["en"], 1)
        self.assertEqual(result["by_language"]["hi"], 1)
        self.assertEqual(result["by_language"]["en_freshness"]["1d"], 1)
        self.assertNotIn("7d", result["by_language"]["hi_freshness"])
        self.assertEqual(result["by_language_category"]["hi"]["india"], 1)
        self.assertEqual(result["latest_by_language"]["hi"]["title"], "Hindi latest")

    def test_review_and_published_ledgers_infer_language_from_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            path.write_text(json.dumps({"items": [
                {"id": "hi-1", "reasons": ["machine_translation_review"]},
                {"id": "en-2", "reasons": ["insufficient_value"]},
            ]}), encoding="utf-8")
            result = audit.ledger_summary(path, "items")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["by_language"], {"hi": 1, "en": 1})
        self.assertEqual(result["reasons"]["machine_translation_review"], 1)

    def test_sitemap_counts_only_article_paths_per_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sitemap.xml"
            path.write_text("""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://example.test/en/posts/a.html</loc></url>
            <url><loc>https://example.test/hi/posts/b.html</loc></url>
            <url><loc>https://example.test/hi/</loc></url>
            </urlset>""", encoding="utf-8")
            result = audit.sitemap_summary(path)
        self.assertEqual(result["total_urls"], 3)
        self.assertEqual(result["article_urls"], {"en": 1, "hi": 1})

    def test_feed_check_parses_rss_and_marks_old_feed_stale(self):
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def getcode(self):
                return 200
            def read(self, limit):
                return b"""<rss><channel><item><title>Old</title><pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""
        feed = {"name": "Hindi sample", "lang": "hi", "category": "india",
                "url": "https://publisher.example/rss"}
        result = audit.check_feed(feed, opener=lambda *a, **k: Response(),
                                  now=datetime(2026, 12, 11, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["item_count"], 1)
        self.assertEqual(result["language"], "hi")

    def test_blocked_feed_is_not_mislabelled_broken(self):
        feed = {"name": "Blocked", "lang": "en", "url": "https://example.test/rss"}
        error = urllib.error.HTTPError(feed["url"], 403, "Forbidden", {}, None)
        with mock.patch.object(audit.urllib.request, "urlopen", side_effect=error):
            result = audit.check_feed(feed)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["http_status"], 403)

    def test_run_writes_json_and_markdown_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({"feeds": []}), encoding="utf-8")
            (root / "posts.json").write_text(json.dumps({"posts": [
                {"id": "en-1", "lang": "en", "category": "india",
                 "published_at": "2026-12-11T10:00:00+00:00"}
            ]}), encoding="utf-8")
            (root / "published.json").write_text(json.dumps({"items": [{"id": "en-1"}]}), encoding="utf-8")
            (root / "review.json").write_text(json.dumps({"items": [{"id": "hi-2"}]}), encoding="utf-8")
            (root / "sitemap.xml").write_text('<urlset><url><loc>https://x/en/posts/a.html</loc></url></urlset>', encoding="utf-8")
            report = audit.run_audit(root / "config.json", root / "posts.json",
                root / "published.json", root / "review.json", root / "sitemap.xml",
                root / "report.json", root / "report.md", check_feeds=False,
                now=datetime(2026, 12, 11, 12, tzinfo=timezone.utc))
            self.assertEqual(report["summary"]["posts"]["by_language"]["en"], 1)
            self.assertEqual(report["summary"]["review_queue"]["by_language"], {"hi": 1})
            self.assertTrue((root / "report.json").exists())
            self.assertIn("Coverage & Freshness Audit", (root / "report.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
