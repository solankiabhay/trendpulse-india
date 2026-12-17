import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "editorial_explainer.py"
SPEC = importlib.util.spec_from_file_location("editorial_explainer", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def valid_record():
    checklist = {item: True for item in MODULE.CHECKLIST}
    section = lambda heading: {"heading": heading, "body": "Editor-written context supported by checked source material.", "claims": []}
    return {
        "slug": "sample-explainer",
        "language": "en",
        "content_type": "original_explainer",
        "editorial_status": "published",
        "title": "A fact-checked explainer headline",
        "meta_description": "A concise description of this original explainer.",
        "editor": {"name": "Editor", "reviewer": "Reviewer", "reviewed_at": "2026-12-17T10:00:00+05:30"},
        "published_at": "2026-12-17T10:30:00+05:30",
        "last_reviewed_at": "2026-12-17T10:00:00+05:30",
        "search_index_approved": False,
        "sections": {key: section(key.replace("_", " ").title()) for key in MODULE.REQUIRED_SECTIONS},
        "sources": [{
            "id": "source-1", "publisher": "Trusted Publisher", "title": "Original source report",
            "url": "https://news.example/story", "published_at": "2026-12-17",
            "accessed_at": "2026-12-17"
        }],
        "review_checklist": checklist,
    }


class EditorialExplainerTests(unittest.TestCase):
    def test_valid_published_explainer_passes_gate(self):
        self.assertEqual(MODULE.validate(valid_record(), for_publish=True), [])

    def test_factual_claim_requires_known_source_id(self):
        record = valid_record()
        record["sections"]["what_happened"]["claims"] = [
            {"text": "A checkable factual statement.", "source_ids": ["missing-source"]}
        ]
        errors = MODULE.validate(record, for_publish=True)
        self.assertTrue(any("unknown source id" in error for error in errors))

    def test_missing_human_review_blocks_publication(self):
        record = valid_record()
        record["editor"].pop("reviewer")
        record["review_checklist"]["claims_source_checked"] = False
        errors = MODULE.validate(record, for_publish=True)
        self.assertTrue(any("editor.reviewer" in error for error in errors))
        self.assertTrue(any("claims_source_checked" in error for error in errors))

    def test_malformed_status_returns_validation_error_not_exception(self):
        record = valid_record()
        record["editorial_status"] = {"unexpected": "object"}
        errors = MODULE.validate(record)
        self.assertTrue(any("editorial_status must be" in error for error in errors))

    def test_hindi_is_not_accepted_by_english_only_workflow(self):
        record = valid_record()
        record["language"] = "hi"
        self.assertTrue(any("English explainers only" in error for error in MODULE.validate(record)))

    def test_unpublished_draft_cannot_render(self):
        record = valid_record()
        record["editorial_status"] = "draft"
        with self.assertRaises(ValueError):
            MODULE.render(record)

    def test_render_defaults_to_noindex_and_escapes_html(self):
        record = valid_record()
        record["title"] = "A <safe> headline"
        rendered = MODULE.render(record)
        self.assertIn('name="robots" content="noindex,follow"', rendered)
        self.assertIn("A &lt;safe&gt; headline", rendered)
        self.assertNotIn("A <safe> headline", rendered)

    def test_indexing_requires_separate_explicit_approval(self):
        record = valid_record()
        with self.assertRaises(ValueError):
            MODULE.render(record, allow_index=True)
        record["search_index_approved"] = True
        rendered = MODULE.render(record, allow_index=True)
        self.assertIn('name="robots" content="index,follow"', rendered)


if __name__ == "__main__":
    unittest.main()
