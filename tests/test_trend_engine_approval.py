import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import engine


class TrendApprovalQueueTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
        self.candidate = {
            "lang": "en",
            "title": "India technology policy announcement",
            "category": "technology",
            "published": self.now,
            "summary": "A source-backed summary with enough context for editorial review.",
            "sources": [{
                "publisher": "Example News",
                "title": "India technology policy announcement",
                "url": "https://example.com/news",
            }],
            "market": "IN",
            "score": 91,
            "trend_markets": [{"country": "IN", "source": "google_trends"}],
        }

    def test_trends_started_within_one_hour_get_preferred_freshness_label(self):
        candidate = dict(self.candidate)
        candidate["published"] = self.now - __import__("datetime").timedelta(minutes=45)
        candidate["trend_traffic"] = "10K+"
        queue = []
        held = engine.queue_for_approval(candidate, self.now, {
            "approval_mode": True, "max_review_items_per_run": 12,
            "trend_preferred_age_hours": 1, "trend_max_age_hours": 4,
        }, queue)
        self.assertTrue(held)
        self.assertEqual(queue[0]["freshness_window"], "last_hour")
        self.assertEqual(queue[0]["trend_age_hours"], 0.75)
        self.assertEqual(queue[0]["trend_traffic"], "10K+")

    def test_trends_between_one_and_four_hours_use_fallback_window(self):
        from datetime import timedelta
        candidate = dict(self.candidate)
        candidate["published"] = self.now - timedelta(hours=2)
        queue = []
        engine.queue_for_approval(candidate, self.now, {
            "approval_mode": True, "max_review_items_per_run": 12,
            "trend_preferred_age_hours": 1, "trend_max_age_hours": 4,
        }, queue)
        self.assertEqual(queue[0]["freshness_window"], "last_4_hours")

    def test_trends_older_than_four_hours_are_dropped_not_published(self):
        from datetime import timedelta
        candidate = dict(self.candidate)
        candidate["published"] = self.now - timedelta(hours=5)
        queue = []
        held = engine.queue_for_approval(candidate, self.now, {
            "approval_mode": True, "max_review_items_per_run": 12,
            "trend_preferred_age_hours": 1, "trend_max_age_hours": 4,
        }, queue)
        self.assertTrue(held)
        self.assertEqual(queue, [])

    def test_google_trends_traffic_bands_are_parsed_and_boosted(self):
        self.assertEqual(engine._trend_traffic_value("5K+"), 5000)
        self.assertEqual(engine._trend_traffic_value("1.2M+"), 1200000)
        low = dict(self.candidate, trend_traffic="500+")
        high = dict(self.candidate, trend_traffic="100K+")
        self.assertGreater(
            engine.score(high, {"max_age_hours": 72}, self.now),
            engine.score(low, {"max_age_hours": 72}, self.now),
        )

    def test_approval_mode_holds_eligible_candidate(self):
        queue = []
        held = engine.queue_for_approval(
            self.candidate, self.now,
            {"approval_mode": True, "max_review_items_per_run": 12},
            queue,
        )
        self.assertTrue(held)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["reasons"], ["approval_required"])
        self.assertEqual(queue[0]["score"], 91)
        self.assertEqual(queue[0]["trend_markets"], self.candidate["trend_markets"])

    def test_approval_mode_does_not_change_regular_news_publishing(self):
        queue = []
        candidate = dict(self.candidate)
        candidate["trend_markets"] = []
        held = engine.queue_for_approval(
            candidate, self.now,
            {"approval_mode": True, "max_review_items_per_run": 12},
            queue,
        )
        self.assertFalse(held)
        self.assertEqual(queue, [])

    def test_legacy_mode_does_not_intercept_publication(self):
        queue = []
        held = engine.queue_for_approval(
            self.candidate, self.now,
            {"approval_mode": False, "max_review_items_per_run": 12},
            queue,
        )
        self.assertFalse(held)
        self.assertEqual(queue, [])

    def test_queue_only_run_persists_candidates_without_rendering_public_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config.json").write_text(json.dumps({
                "site_name": "TrendPulse India",
                "site_url": "https://trendpulseindia.com",
                "contact_email": "editor@example.com",
                "feeds": [
                    {"name": "US Trends", "url": "https://trends.google.com/trending/rss?geo=US", "market": "US", "lang": "en", "category": "trending"},
                    {"name": "General news", "url": "https://news.google.com/rss/search?q=technology", "market": "IN", "lang": "en", "category": "technology"},
                ],
                "approval_mode": True,
                "max_new_posts_per_run": 4,
                "max_review_items_per_run": 12,
                "max_review_items": 100,
                "min_article_chars": 1500,
            }), encoding="utf-8")
            candidate = dict(self.candidate)
            candidate["summary"] = "Evidence-backed story context. " * 70
            captured_feeds = []
            def collect_radar_feeds(cfg, fetcher, stats):
                captured_feeds.extend(cfg["feeds"])
                return [candidate]
            with (
                patch.object(engine, "collect", side_effect=collect_radar_feeds),
                patch.object(engine, "score", return_value=91),
                patch.object(engine, "hindi_translation_sources", side_effect=AssertionError("radar should not translate during the fast scan")),
                patch.object(engine, "cluster_candidates", side_effect=lambda items, cfg: items),
                patch.object(engine, "balanced_candidates", side_effect=lambda items: items),
                patch.object(engine, "is_duplicate", return_value=False),
                patch.object(engine, "check_quality", return_value=[]),
                patch.object(engine, "render_site") as render_site,
                patch.object(engine, "update_market") as update_market,
            ):
                stats = engine.run(
                    root, fetcher=lambda _url: b"", now=self.now, queue_only=True
                )
            saved = json.loads((root / "review.json").read_text(encoding="utf-8"))
            self.assertEqual(stats["published"], [])
            self.assertEqual(stats["queued_for_review"], 1)
            self.assertEqual(saved["items"][0]["reasons"], ["approval_required"])
            self.assertEqual([feed["market"] for feed in captured_feeds], ["US"])
            self.assertEqual(saved["items"][0]["trend_markets"], self.candidate["trend_markets"])
            render_site.assert_not_called()
            update_market.assert_not_called()

    def test_review_queue_limit_is_respected_without_auto_publishing(self):
        queue = [{"id": "existing"}]
        held = engine.queue_for_approval(
            self.candidate, self.now,
            {"approval_mode": True, "max_review_items_per_run": 1},
            queue,
        )
        self.assertTrue(held)
        self.assertEqual(len(queue), 1)


if __name__ == "__main__":
    unittest.main()
