import unittest
import engine


class IndexabilityReasonTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {**engine.DEFAULTS, "min_summary_chars": 80}

    def test_unreviewed_machine_translation_has_explicit_reason(self):
        post = {
            "lang": "hi", "machine_translated": True, "translated_from": "en",
            "translation_reviewed": False, "source_summary": "यह एक पर्याप्त लंबा हिंदी सारांश है। " * 8,
            "title": "हिंदी समाचार की पूरी जानकारी", "sources": [],
        }
        self.assertIn("unreviewed_machine_translation", engine.indexability_reasons(post, self.cfg))
        self.assertFalse(engine.indexable(post, self.cfg))

    def test_reviewed_translation_is_not_blocked_by_translation_gate(self):
        post = {
            "lang": "hi", "machine_translated": True, "translated_from": "en",
            "translation_reviewed": True, "source_summary": "यह एक पर्याप्त लंबा हिंदी सारांश है। " * 8,
            "title": "हिंदी समाचार की पूरी जानकारी", "sources": [],
        }
        self.assertNotIn("unreviewed_machine_translation", engine.indexability_reasons(post, self.cfg))

    def test_short_summary_reports_length_gate(self):
        post = {"lang": "en", "title": "A meaningful headline", "source_summary": "Short summary.",
                "sources": [], "article_body": ""}
        self.assertIn("summary_below_minimum_length", engine.indexability_reasons(post, self.cfg))


if __name__ == "__main__":
    unittest.main()
