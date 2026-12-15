import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import content_quality_audit as audit


class ContentQualityAuditTests(unittest.TestCase):
    def test_article_flags_thin_context_and_single_source_without_claiming_fact_check(self):
        html = """<!doctype html><html><head>
        <meta name="description" content="A source-linked digest">
        <meta name="robots" content="noindex,follow">
        <meta property="article:published_time" content="2026-12-06T10:00:00+00:00">
        <link rel="canonical" href="https://example.test/story">
        </head><body><article><h1>Sample story headline</h1>
        <h2>What happened</h2><p>A short source summary with limited context.</p>
        <h2>What each source reports</h2><a href="https://news.example/story">Original report</a>
        </article></body></html>"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "en" / "posts" / "sample.html"
            path.parent.mkdir(parents=True)
            path.write_text(html, encoding="utf-8")
            result = audit.audit_article(path, now=datetime(2026, 12, 7, tzinfo=timezone.utc))
        self.assertIn("thin_context_under_60_words", result["flags"])
        self.assertIn("fewer_than_2_distinct_source_domains", result["flags"])
        self.assertIn("page_is_noindex", result["flags"])
        self.assertEqual(result["quality_score"], 45)


    def test_hindi_heading_is_counted_and_google_news_redirects_are_not_domains(self):
        html = """<!doctype html><html lang="hi"><head>
        <meta name="description" content="हिंदी सारांश">
        <meta property="article:published_time" content="2026-12-06T10:00:00+00:00">
        <link rel="canonical" href="https://example.test/story">
        </head><body><article><h1>हिंदी समाचार</h1>
        <h2>क्या हुआ</h2><p>यह एक विस्तृत हिंदी संदर्भ है जिसमें घटना का विवरण, पृष्ठभूमि और पाठकों के लिए उपयोगी जानकारी शामिल है। यह अनुच्छेद केवल शीर्षक दोहराने के बजाय विषय को समझाता है।</p>
        <a href="https://news.google.com/rss/articles/example">Aggregator</a>
        <a href="https://publisher-one.example/story">Publisher one</a>
        <a href="https://publisher-two.example/story">Publisher two</a>
        </article></body></html>"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hi" / "posts" / "sample.html"
            path.parent.mkdir(parents=True)
            path.write_text(html, encoding="utf-8")
            result = audit.audit_article(path, now=datetime(2026, 12, 7, tzinfo=timezone.utc))
        self.assertGreater(result["context_word_count"], 20)
        self.assertEqual(result["distinct_source_domains"], ["publisher-one.example", "publisher-two.example"])

    def test_report_splits_english_and_hindi_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for language in ("en", "hi"):
                folder = root / language / "posts"
                folder.mkdir(parents=True)
                (folder / "one.html").write_text(
                    '<html><head><meta name="description" content="ok"></head>'
                    '<body><h1>Headline</h1><h2>What happened</h2>'
                    '<p>' + ("useful context " * 40) + '</p>'
                    '<h2>What each source reports</h2>'
                    '<a href="https://one.example/a">A</a>'
                    '<a href="https://two.example/b">B</a></body></html>',
                    encoding="utf-8")
            report = audit.build_report(root, now=datetime(2026, 12, 7, tzinfo=timezone.utc))
        self.assertEqual(report["summary"]["total_articles"], 2)
        self.assertEqual(report["summary"]["by_language"]["en"]["articles"], 1)
        self.assertEqual(report["summary"]["by_language"]["hi"]["articles"], 1)
        self.assertIn("not a fact-check", report["methodology"]["purpose"])

    def test_report_matches_sitemap_urls_with_github_pages_base_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "hi" / "posts"
            folder.mkdir(parents=True)
            (folder / "story.html").write_text(
                '<html><head><meta name="robots" content="index,follow"></head>'
                '<body><h1>हिंदी समाचार</h1><h2>क्या हुआ</h2><p>सारांश</p></body></html>',
                encoding="utf-8")
            (root / "config.json").write_text(
                '{"site_url":"https://example.test/trendpulse-india","feeds":[]}',
                encoding="utf-8")
            (root / "posts.json").write_text('{"posts":[]}', encoding="utf-8")
            (root / "sitemap.xml").write_text(
                '<urlset><url><loc>https://example.test/trendpulse-india/hi/posts/story.html</loc></url></urlset>',
                encoding="utf-8")
            report = audit.build_report(root, now=datetime(2026, 12, 7, tzinfo=timezone.utc))
        self.assertTrue(report["articles"][0]["in_sitemap"])

    def test_report_exposes_pipeline_indexability_reason_and_sitemap_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "hi" / "posts"
            folder.mkdir(parents=True)
            (folder / "story.html").write_text(
                '<html><head><meta name="robots" content="noindex,follow"></head>'
                '<body><h1>हिंदी समाचार</h1><h2>क्या हुआ</h2><p>सारांश</p></body></html>',
                encoding="utf-8")
            (root / "config.json").write_text('{"site_url":"https://example.test","feeds":[]}', encoding="utf-8")
            (root / "posts.json").write_text(__import__("json").dumps({"posts":[{
                "url":"hi/posts/story.html","lang":"hi","title":"हिंदी समाचार",
                "machine_translated":True,"translated_from":"en","translation_reviewed":False,
                "source_summary":"यह एक हिंदी सारांश है जो छोटा है।","sources":[]
            }]}), encoding="utf-8")
            (root / "sitemap.xml").write_text(
                '<urlset><url><loc>https://example.test/hi/posts/story.html</loc></url></urlset>',
                encoding="utf-8")
            report = audit.build_report(root, now=datetime(2026, 12, 7, tzinfo=timezone.utc))
        row = report["articles"][0]
        self.assertNotIn("unreviewed_machine_translation", row["indexability_reasons"])
        # This fixture remains noindex because its summary is too short, not because it is unreviewed.
        self.assertTrue(row["in_sitemap"])


if __name__ == "__main__":
    unittest.main()
