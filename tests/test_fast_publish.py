import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import engine


ROOT = Path(__file__).resolve().parents[1]


class FastPublishTests(unittest.TestCase):
    def test_fast_publisher_runs_immediately_when_its_feed_config_changes(self):
        workflow = (ROOT / ".github/workflows/fast-publish.yml").read_text(encoding="utf-8")
        self.assertIn('  push:\n    branches: [main]\n    paths:\n      - "config.json"\n      - "engine.py"\n      - ".github/workflows/fast-publish.yml"', workflow)
        self.assertIn('    - cron: "*/5 * * * *"', workflow)

    def test_fast_lane_requires_two_publishers_or_one_primary_source(self):
        one_secondary = {"sources": [{"publisher": "Example", "url": "https://example.com/story"}]}
        trend_plus_one_publisher = {"sources": [
            {"publisher": "Google Trends", "url": "https://trends.google.com/trending/rss?geo=IN"},
            {"publisher": "Reuters", "url": "https://www.reuters.com/world/india/story/"},
        ]}
        two_publishers = {"sources": [
            {"publisher": "Example One", "url": "https://one.example.com/story"},
            {"publisher": "Example Two", "url": "https://two.example.com/story"},
        ]}
        primary_source = {"sources": [
            {"publisher": "NSE", "url": "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"},
        ]}
        self.assertFalse(engine.fast_publish_has_corroboration(one_secondary))
        self.assertFalse(engine.fast_publish_has_corroboration(trend_plus_one_publisher))
        self.assertTrue(engine.fast_publish_has_corroboration(two_publishers))
        self.assertTrue(engine.fast_publish_has_corroboration(primary_source))

    def test_fast_publish_allowlist_resolves_to_enabled_feeds(self):
        cfg = engine.load_config(ROOT / "config.json")
        feeds = {feed["name"]: feed for feed in cfg["feeds"] if feed.get("enabled", True)}
        self.assertTrue(cfg["fast_publish_feed_names"])
        self.assertTrue(set(cfg["fast_publish_feed_names"]).issubset(feeds))
        for name in ("NSE Official Announcements", "SEBI Press Releases, Circulars and Orders",
                     "RBI Press Releases", "RBI Notifications"):
            self.assertIn(name, cfg["fast_publish_feed_names"])
            self.assertEqual(feeds[name]["market"], "IN")
            self.assertEqual(feeds[name]["category"], "markets")
        # The five-minute lane must cover the main English news categories,
        # not only business feeds and market/regulator announcements.
        for name in ("Google News NATION (en)", "Google News WORLD (en)",
                     "Google News TECHNOLOGY (en)", "Google News ENTERTAINMENT (en)",
                     "Google News SPORTS (en)", "Google News SCIENCE (en)",
                     "Google News HEALTH (en)", "Google News POLITICS (en)",
                     "Google News GAMING (en)"):
            self.assertIn(name, cfg["fast_publish_feed_names"])

    def test_fast_publish_skips_public_render_when_no_story_is_eligible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy2(ROOT / "config.json", root / "config.json")
            with mock.patch.object(engine, "collect", return_value=[]), \
                 mock.patch.object(engine, "render_site") as render:
                stats = engine.run(
                    root,
                    fetcher=lambda _url: b"",
                    now=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc),
                    fast_publish=True,
                )
            self.assertEqual(stats["published"], [])
            render.assert_not_called()

    def test_fast_publish_uses_only_allowlisted_feeds_and_bounded_limits(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy2(ROOT / "config.json", root / "config.json")
            observed = {}

            def capture_config(cfg, fetcher, stats):
                observed.update(cfg)
                return []

            with mock.patch.object(engine, "collect", side_effect=capture_config):
                stats = engine.run(
                    root,
                    fetcher=lambda _url: b"",
                    now=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc),
                    dry_run=True,
                    fast_publish=True,
                )

            allowed = set(observed["fast_publish_feed_names"])
            self.assertTrue(observed["feeds"])
            self.assertTrue(all(feed["name"] in allowed for feed in observed["feeds"]))
            self.assertLessEqual(observed["max_new_posts_per_run"], 2)
            self.assertEqual(observed["max_enrich_candidates_per_run"], 24)
            self.assertLessEqual(observed["max_age_hours"], 6)
            self.assertEqual(observed["max_hindi_translation_candidates_per_run"], 0)
            self.assertEqual(stats["published"], [])


if __name__ == "__main__":
    unittest.main()
