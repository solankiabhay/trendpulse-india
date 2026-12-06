import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT))
from intelligence import competitor_audit, search_console


class CompetitorMetadataTests(unittest.TestCase):
    def test_extracts_only_public_homepage_metadata(self):
        html = b"""<html lang="en-IN"><head><title>Example News</title>
        <meta name="description" content="A public description">
        <meta property="og:title" content="Example OG">
        <link rel="canonical" href="/home">
        <script type="application/ld+json">{"@type":"NewsMediaOrganization"}</script>
        </head><body><h1>Top stories</h1><article></article></body></html>"""
        response = mock.MagicMock()
        response.headers = {"Content-Type": "text/html; charset=utf-8"}
        response.status = 200
        response.read.return_value = html
        response.__enter__.return_value = response
        with mock.patch.object(competitor_audit.urllib.request, "urlopen", return_value=response):
            result = competitor_audit.fetch_homepage("https://example.com/")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["title"], "Example News")
        self.assertEqual(result["description"], "A public description")
        self.assertEqual(result["canonical"], "https://example.com/home")
        self.assertEqual(result["jsonld_types"], ["NewsMediaOrganization"])
        self.assertEqual(result["h1_count"], 1)
        self.assertEqual(result["article_element_count"], 1)
        self.assertNotIn("visits", result)

    def test_rejects_non_https_competitor_url(self):
        self.assertEqual(competitor_audit.fetch_homepage("http://example.com")["status"], "invalid_url")

    def test_collect_keeps_previous_snapshot_date_and_labels_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "competitors.json"
            output = root / "snapshot.json"
            config.write_text(json.dumps({"market": "IN", "competitors": [
                {"id": "one", "name": "One", "url": "https://one.example"}
            ]}), encoding="utf-8")
            output.write_text(json.dumps({"competitors": [{"id": "one", "checked_at": "2026-01-01T00:00:00+00:00"}]}), encoding="utf-8")
            with mock.patch.object(competitor_audit, "fetch_homepage", return_value={"status": "fetch_error"}):
                result = competitor_audit.collect(config, output, now=datetime(2026, 1, 2, tzinfo=timezone.utc), delay=0)
            self.assertEqual(result["competitors"][0]["previous_checked_at"], "2026-01-01T00:00:00+00:00")
            self.assertEqual(result["competitors"][0]["metrics_scope"], "public_homepage_metadata_only")
            self.assertIn("does not measure visits", result["notice"])


class SearchConsoleImportTests(unittest.TestCase):
    def test_india_filter_and_opportunity_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gsc.csv"
            path.write_text(
                "Top queries,Top pages,Country,Clicks,Impressions,CTR,Position\n"
                "RBI repo rate,https://example.com/rbi,IND,30,1200,2.5%,8.2\n"
                "RBI repo rate,https://example.com/rbi,USA,10,900,1%,6.0\n"
                "random query,https://example.com/random,IND,0,40,0%,35\n"
                "UPI security,https://example.com/upi,India,2,200,1%,12\n",
                encoding="utf-8")
            result = search_console.analyze_csv(path, generated_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
            self.assertEqual(result["rows_analyzed"], 3)
            rbi = next(row for row in result["opportunities"] if row["query"] == "RBI repo rate")
            upi = next(row for row in result["opportunities"] if row["query"] == "UPI security")
            self.assertEqual(rbi["pillar"], "india-economy-markets")
            self.assertGreater(rbi["opportunity_score"], 0)
            self.assertEqual(rbi["ctr"], 0.025)
            self.assertEqual(upi["ctr"], 0.01)
            self.assertIn("not search-volume estimates", result["notice"])

    def test_requires_country_dimension_to_avoid_mislabeled_india_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gsc.csv"
            path.write_text("Query,Clicks,Impressions,CTR,Position\nexample,1,20,5%,4\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "country"):
                search_console.analyze_csv(path)


if __name__ == "__main__":
    unittest.main()
