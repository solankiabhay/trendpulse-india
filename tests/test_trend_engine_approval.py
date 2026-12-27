import unittest
from datetime import datetime, timezone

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

    def test_legacy_mode_does_not_intercept_publication(self):
        queue = []
        held = engine.queue_for_approval(
            self.candidate, self.now,
            {"approval_mode": False, "max_review_items_per_run": 12},
            queue,
        )
        self.assertFalse(held)
        self.assertEqual(queue, [])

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
