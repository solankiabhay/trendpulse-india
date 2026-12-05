import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import link_health


class FakeResponse:
    def __init__(self, code):
        self.code = code
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def getcode(self):
        return self.code


class LinkHealthTests(unittest.TestCase):
    def test_normalize_url_rejects_non_http_and_credentials(self):
        self.assertIsNone(link_health.normalize_url("javascript:alert(1)"))
        self.assertIsNone(link_health.normalize_url("https://user:pass@example.com/story"))
        self.assertIsNone(link_health.normalize_url("not a url"))

    def test_normalize_url_removes_fragment_and_normalizes_host(self):
        self.assertEqual(link_health.normalize_url("HTTPS://WWW.Example.COM/story#section"),
                         "https://www.example.com/story")

    @mock.patch("link_health.urllib.request.urlopen")
    def test_2xx_is_healthy(self, urlopen):
        urlopen.return_value = FakeResponse(200)
        result = link_health.check_url("https://example.com/story")
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(urlopen.call_args.args[0].get_method(), "HEAD")

    @mock.patch("link_health.urllib.request.urlopen")
    def test_404_is_broken(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError("https://example.com/story", 404, "Not Found", {}, None)
        result = link_health.check_url("https://example.com/story")
        self.assertEqual(result["status"], "broken")
        self.assertEqual(result["http_status"], 404)

    @mock.patch("link_health.urllib.request.urlopen")
    def test_403_is_restricted_not_broken(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError("https://example.com/story", 403, "Forbidden", {}, None)
        result = link_health.check_url("https://example.com/story")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["http_status"], 403)

    @mock.patch("link_health.urllib.request.urlopen")
    def test_method_not_allowed_falls_back_to_get(self, urlopen):
        urlopen.side_effect = [
            urllib.error.HTTPError("https://example.com/story", 405, "Method Not Allowed", {}, None),
            FakeResponse(206),
        ]
        result = link_health.check_url("https://example.com/story")
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(urlopen.call_args.args[0].get_method(), "GET")

    @mock.patch("link_health.urllib.request.urlopen", side_effect=TimeoutError())
    def test_timeout_is_reported_separately(self, _urlopen):
        result = link_health.check_url("https://example.com/story")
        self.assertEqual(result["status"], "timeout")

    def test_only_published_posts_and_unique_source_urls_are_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "posts.json").write_text(json.dumps({"posts": [
                {"id": "new", "title": "New story", "published_at": "2026-12-01T00:00:00Z",
                 "sources": [{"url": "https://example.com/a#one", "publisher": "A", "title": "A story"},
                             {"url": "https://example.com/a#two", "publisher": "A", "title": "A story"}]},
                {"id": "draft", "title": "Draft", "published_at": "2026-12-02T00:00:00Z",
                 "sources": [{"url": "https://draft.example/story", "publisher": "Draft"}]},
            ]}), encoding="utf-8")
            (root / "published.json").write_text(json.dumps({"items": [
                {"id": "new", "url": "en/posts/new.html"}
            ]}), encoding="utf-8")
            records, scope = link_health.load_source_urls(root / "posts.json", root / "published.json")
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["url"], "https://example.com/a")
            self.assertEqual(scope["published_posts_checked_for_links"], 1)

    def test_report_counts_statuses_and_keeps_source_context(self):
        records = [{"url": "https://example.com/a", "publisher": "Example"}]
        with mock.patch.object(link_health, "check_url", return_value={
            "url": "https://example.com/a", "status": "broken", "http_status": 404
        }):
            report = link_health.build_report(records, workers=1)
        self.assertEqual(report["counts"], {"broken": 1})
        self.assertEqual(report["results"][0]["publisher"], "Example")


if __name__ == "__main__":
    unittest.main()
