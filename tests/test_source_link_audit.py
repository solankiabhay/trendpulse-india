import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import source_link_audit as audit


class SourceLinkAuditTests(unittest.TestCase):
    def test_normalise_url_rejects_unsafe_and_removes_fragment(self):
        self.assertEqual(audit.normalise_url("HTTPS://Example.com/story#section"), "https://Example.com/story")
        self.assertIsNone(audit.normalise_url("javascript:alert(1)"))
        self.assertIsNone(audit.normalise_url("https://user:pass@example.com/"))

    def test_collect_sources_deduplicates_urls(self):
        data = {"posts": [
            {"id": "p1", "sources": [{"url": "https://example.com/a", "publisher": "One"}]},
            {"id": "p2", "sources": [{"url": "https://example.com/a#top", "publisher": "Two"},
                                     {"url": "https://example.com/b"}]},
        ]}
        rows = audit.collect_sources(data)
        self.assertEqual([row["url"] for row in rows], ["https://example.com/a", "https://example.com/b"])
        self.assertEqual(rows[0]["post_id"], "p1")

    def test_http_404_is_broken(self):
        item = {"url": "https://example.com/missing"}
        error = urllib.error.HTTPError(item["url"], 404, "Not Found", {}, None)
        with mock.patch.object(audit.urllib.request, "urlopen", side_effect=error):
            result = audit.check_url(item)
        self.assertEqual(result["status"], "broken")
        self.assertEqual(result["http_status"], 404)

    def test_forbidden_is_blocked_not_broken(self):
        item = {"url": "https://example.com/private"}
        error = urllib.error.HTTPError(item["url"], 403, "Forbidden", {}, None)
        with mock.patch.object(audit.urllib.request, "urlopen", side_effect=error):
            result = audit.check_url(item)
        self.assertEqual(result["status"], "blocked")

    def test_timeout_is_error_not_broken(self):
        item = {"url": "https://example.com/slow"}
        with mock.patch.object(audit.urllib.request, "urlopen", side_effect=TimeoutError("timed out")):
            result = audit.check_url(item)
        self.assertEqual(result["status"], "error")

    def test_run_writes_machine_readable_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            posts = Path(tmp) / "posts.json"
            output = Path(tmp) / "report.json"
            posts.write_text(json.dumps({"posts": []}), encoding="utf-8")
            report = audit.run_audit(posts, output)
            self.assertTrue(output.exists())
            self.assertEqual(report["total"], 0)
            self.assertIn("authenticity", report["note"])


if __name__ == "__main__":
    unittest.main()
