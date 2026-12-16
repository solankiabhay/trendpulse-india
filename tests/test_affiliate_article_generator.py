import json
import os
import tempfile
import unittest
from unittest.mock import patch

from affiliate.article_generator import _endpoint, build_prompt, validate_candidate, request_draft


class ArticleGeneratorTests(unittest.TestCase):
    def test_endpoint_requires_https_except_localhost(self):
        self.assertEqual(_endpoint("https://api.example/v1"), "https://api.example/v1/chat/completions")
        self.assertEqual(_endpoint("http://localhost:8000/v1"), "http://localhost:8000/v1/chat/completions")
        with self.assertRaises(ValueError):
            _endpoint("http://api.example/v1")

    def test_evidence_accepts_only_unique_https_urls(self):
        candidate = {
            "product_url": "https://merchant.example/item",
            "evidence": [
                {"url": "https://source.example/a", "facts": ["Fact A"]},
                {"url": "https://source.example/a", "facts": ["Duplicate"]},
                {"url": "http://bad.example/a"},
                {"url": "https://user:pass@bad.example/a"},
            ],
        }
        evidence, urls = validate_candidate(candidate)
        self.assertEqual(len(evidence), 1)
        self.assertEqual(urls, ["https://source.example/a"])

    def test_requires_https_product_url(self):
        with self.assertRaises(ValueError):
            validate_candidate({"product_url": "http://merchant.example/item"})

    def test_prompt_has_no_fabrication_and_compliance_guards(self):
        prompt = build_prompt({"name": "Example"}, [], "buying_guide")
        self.assertIn("Never claim hands-on testing", prompt)
        self.assertIn("Do not provide investment", prompt)
        self.assertIn("citations", prompt)

    def test_model_output_citations_are_allowlisted(self):
        candidate = {"id": "test", "product_url": "https://merchant.example/item"}
        evidence = [{"url": "https://source.example/fact"}]
        response = {"choices": [{"message": {"content": json.dumps({
            "title": "A guide", "meta_description": "A concise guide", "intro": "Intro",
            "sections": [{"heading": "Facts", "body": "Evidence-bound."}],
            "verdict": "Review this.", "limitations": "Limited evidence.",
            "citations": ["https://source.example/fact", "https://invented.example/"]
        })}}]}
        with patch("affiliate.article_generator.urllib.request.urlopen") as mocked:
            class FakeResponse:
                def __enter__(self): return self
                def __exit__(self, *args): return False
                def read(self): return json.dumps(response).encode()
            mocked.return_value = FakeResponse()
            draft = request_draft(candidate, "buying_guide", evidence,
                                   ["https://source.example/fact"], "secret", "test-model",
                                   "https://api.example/v1/chat/completions")
        self.assertEqual(draft["citations"], ["https://source.example/fact"])
        self.assertEqual(draft["publication_status"], "draft_only")
        self.assertEqual(draft["editorial_status"], "needs_human_review")


if __name__ == "__main__":
    unittest.main()
