import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import hindi_review_triage as triage


class HindiReviewTriageTests(unittest.TestCase):
    def test_classifies_translation_and_script_issues_without_approving(self):
        item = {
            "id": "hi-1", "lang": "hi", "title": "यहाँ जाओ! Al Khaleej match",
            "summary": "यह एक हिंदी सारांश है", "machine_translated": True,
            "reasons": ["machine_translation_review"],
            "sources": [{"url": "https://example.com/story", "publisher": "Example"}],
        }
        row = triage.enrich(item, datetime(2026, 12, 11, tzinfo=timezone.utc))
        self.assertEqual(row["triage_group"], "script_or_encoding_check")
        self.assertEqual(row["source_domains"], ["example.com"])
        self.assertNotIn("approved", row)
        self.assertEqual(item["title"], "यहाँ जाओ! Al Khaleej match")

    def test_prioritizes_native_hindi_or_aggregator_review_separately(self):
        self.assertEqual(triage.classify({"lang": "hi", "reasons": ["hindi_aggregator_editorial_review"]}),
                         "aggregator_language_check")
        self.assertEqual(triage.classify({"lang": "hi", "reasons": ["insufficient_value"]}),
                         "context_and_value_check")

    def test_age_uses_queued_at_and_reports_stale_items(self):
        now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        item = {"queued_at": "2026-12-01T00:00:00+00:00"}
        self.assertEqual(triage.age_days(item, now), 10)

    def test_report_contains_summary_and_limitations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            path.write_text(json.dumps({"items": [
                {"id": "hi-1", "lang": "hi", "title": "भारत की खबर",
                 "reasons": ["insufficient_value"], "queued_at": "2026-12-10T00:00:00+00:00",
                 "sources": [{"url": "https://news.example/a"}]},
                {"id": "en-2", "lang": "en", "title": "English story",
                 "reasons": ["insufficient_value"], "queued_at": "2026-12-09T00:00:00+00:00",
                 "sources": []},
            ]}), encoding="utf-8")
            report = triage.build_report(path, datetime(2026, 12, 11, tzinfo=timezone.utc))
            self.assertEqual(report["total_items"], 2)
            self.assertEqual(report["by_language"], {"en": 1, "hi": 1})
            self.assertEqual(report["items_older_than_7_days"], 0)
            html = triage.render_html(report)
            self.assertIn("TrendPulse — Hindi editorial review queue", html)
            self.assertIn("भारत की खबर", html)
            self.assertIn("not published as a website page", html)


if __name__ == "__main__":
    unittest.main()
