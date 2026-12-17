import importlib.util
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "audit_editorial_quality.py"
SPEC = importlib.util.spec_from_file_location("audit_editorial_quality", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class EditorialAuditTests(unittest.TestCase):
    def test_flags_missing_body_and_thin_summary(self):
        report = MODULE.audit([{
            "id": "en-test",
            "lang": "en",
            "title": "A sufficiently descriptive test headline",
            "source_summary": "Short source excerpt.",
        }])
        self.assertEqual(report["flagged_count"], 1)
        self.assertIn("missing_article_body", report["flagged"][0]["reasons"])
        self.assertIn("source_summary_under_60_words", report["flagged"][0]["reasons"])

    def test_detects_repeated_body_paragraphs(self):
        paragraph = "This is a sufficiently long repeated paragraph containing factual context for the same story."
        report = MODULE.audit([{
            "id": "en-duplicate",
            "lang": "en",
            "title": "Repeated paragraph test",
            "source_summary": " ".join(["source"] * 65),
            "article_body": paragraph + "\n\n" + paragraph,
        }])
        self.assertIn("repeated_body_paragraphs", report["flagged"][0]["reasons"])

    def test_report_does_not_call_content_original(self):
        report = MODULE.audit([{"id": "hi-test", "lang": "hi", "source_summary": ""}])
        self.assertIn("not an originality or AdSense verdict", report["scope"])


if __name__ == "__main__":
    unittest.main()
