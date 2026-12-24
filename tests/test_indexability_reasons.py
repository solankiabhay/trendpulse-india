import unittest
import engine


class IndexabilityReasonTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {**engine.DEFAULTS, "min_summary_chars": 80}

    def test_unreviewed_machine_translation_is_not_blocked_by_review_gate(self):
        post = {
            "lang": "hi", "machine_translated": True, "translated_from": "en",
            "translation_reviewed": False, "source_summary": "यह एक पर्याप्त लंबा हिंदी सारांश है। " * 8,
            "title": "हिंदी समाचार की पूरी जानकारी", "sources": [],
        }
        self.assertNotIn("unreviewed_machine_translation", engine.indexability_reasons(post, self.cfg))

    def test_reviewed_translation_is_also_not_blocked_by_translation_gate(self):
        post = {
            "lang": "hi", "machine_translated": True, "translated_from": "en",
            "translation_reviewed": True, "source_summary": "यह एक पर्याप्त लंबा हिंदी सारांश है। " * 8,
            "title": "हिंदी समाचार की पूरी जानकारी", "sources": [],
        }
        self.assertNotIn("unreviewed_machine_translation", engine.indexability_reasons(post, self.cfg))

    def test_indexability_requires_substantial_context_not_only_a_short_digest(self):
        post = {
            "lang": "en", "title": "A meaningful headline",
            "source_summary": ("This report describes a relevant development with verified details. " * 12),
            "article_body": "", "sources": [],
        }
        self.assertIn("summary_needs_refresh", engine.indexability_reasons(post, self.cfg))

    def test_missing_cached_article_length_does_not_bypass_minimum_content_gate(self):
        post = {
            "lang": "en", "title": "A meaningful headline",
            "source_summary": ("Detailed reporting provides verified context for this important development. " * 8),
            "article_body": "", "sources": [],
        }
        reasons = engine.indexability_reasons(post, self.cfg)
        self.assertIn("article_below_minimum_length", reasons)

    def test_sufficient_context_without_cached_length_can_pass_content_gates(self):
        words = [f"detail{i}" for i in range(180)]
        post = {
            "lang": "en", "title": "A meaningful headline",
            "source_summary": " ".join(words) + ".",
            "article_body": "", "sources": [],
        }
        reasons = engine.indexability_reasons(post, self.cfg)
        self.assertNotIn("summary_needs_refresh", reasons)
        self.assertNotIn("article_below_minimum_length", reasons)

    def test_short_summary_reports_length_gate(self):
        post = {"lang": "en", "title": "A meaningful headline", "source_summary": "Short summary.",
                "sources": [], "article_body": ""}
        self.assertIn("summary_below_minimum_length", engine.indexability_reasons(post, self.cfg))


if __name__ == "__main__":
    unittest.main()
