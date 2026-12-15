import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402


class HindiPipelineTests(unittest.TestCase):
    def test_translate_to_hindi_uses_installed_argos_language_pair(self):
        import types
        translation = types.SimpleNamespace(
            translate=lambda value: "सरकार ने आज नई नीति की घोषणा की"
        )
        english = types.SimpleNamespace(
            code="en", get_translation=lambda target: translation
        )
        hindi = types.SimpleNamespace(code="hi")
        argos_module = types.SimpleNamespace(
            get_installed_languages=lambda: [english, hindi]
        )
        package = types.ModuleType("argostranslate")
        package.translate = argos_module
        with mock.patch.dict(sys.modules, {
            "argostranslate": package,
            "argostranslate.translate": argos_module,
        }):
            result = engine.translate_to_hindi("The government announced a new policy today.")
        self.assertIn("सरकार", result)
        self.assertGreaterEqual(engine.deva_ratio(result), 0.20)

    def test_english_candidate_gets_hindi_copy_with_same_sources(self):
        candidate = {
            "lang": "en", "title": "Government announces a new public transport policy",
            "summary": "The government announced a new public transport policy today. " * 5,
            "keyword": "public transport", "category": "india",
            "published": engine.datetime(2026, 11, 2, 5, 0, tzinfo=engine.timezone.utc),
            "sources": [{"title": "Original English headline", "url": "https://news.example/story",
                         "publisher": "Example News"}],
            "feed": "English feed", "weight": 0, "image_url": "",
        }
        translations = {
            candidate["title"]: "सरकार ने नई सार्वजनिक परिवहन नीति की घोषणा की",
            candidate["summary"]: "सरकार ने आज नई सार्वजनिक परिवहन नीति की घोषणा की। " * 5,
            candidate["keyword"]: "सार्वजनिक परिवहन",
        }
        with mock.patch.object(engine, "translate_to_hindi", side_effect=lambda value: translations.get(value, value)):
            result = engine.translate_candidate_to_hindi(candidate, {"translate_english_to_hindi": True,
                                                                       "min_title_chars": 12})
        self.assertIsNotNone(result)
        self.assertEqual(result["lang"], "hi")
        self.assertEqual(result["title"], translations[candidate["title"]])
        self.assertEqual(result["sources"], candidate["sources"])
        self.assertEqual(result["sources"][0]["url"], candidate["sources"][0]["url"])
        self.assertEqual(candidate["lang"], "en")

    def test_source_linked_trend_can_get_hindi_copy_without_feed_summary(self):
        candidate = {
            "lang": "en",
            "title": "New technology trend draws attention across the United States",
            "summary": "",
            "keyword": "new technology",
            "category": "trending",
            "feed": "US Google Trends",
            "market": "US",
            "sources": [
                {"title": "New technology trend draws attention across the United States",
                 "url": "https://news.example/story-1", "publisher": "Example One"},
                {"title": "Technology story gains attention in the United States",
                 "url": "https://news.example/story-2", "publisher": "Example Two"},
            ],
        }
        hindi_title = "अमेरिका में नई तकनीक के रुझान ने लोगों का ध्यान खींचा"
        with mock.patch.object(engine, "translate_to_hindi",
                               side_effect=lambda value: hindi_title if value == candidate["title"] else value):
            result = engine.translate_candidate_to_hindi(
                candidate, {"translate_english_to_hindi": True, "min_title_chars": 12})
        self.assertIsNotNone(result)
        self.assertEqual(result["lang"], "hi")
        self.assertEqual(result["market"], "US")
        self.assertEqual(result["source_title"], candidate["title"])
        self.assertEqual(result["summary"], "")
        self.assertEqual(result["sources"], candidate["sources"])

    def test_english_candidate_is_not_labelled_hindi_if_translation_fails(self):
        candidate = {
            "lang": "en", "title": "Government announces a new public transport policy",
            "summary": "The government announced a new public transport policy today. " * 5,
            "sources": [], "keyword": "", "category": "india", "feed": "English",
        }
        with mock.patch.object(engine, "translate_to_hindi", side_effect=lambda value: value):
            result = engine.translate_candidate_to_hindi(candidate, {"translate_english_to_hindi": True,
                                                                       "min_title_chars": 12})
        self.assertIsNone(result)

    def test_google_news_hindi_aggregator_requires_editorial_review(self):
        candidate = {"lang": "hi", "feed": "Google News NATION (hi)"}
        self.assertTrue(engine.requires_hindi_editorial_review(candidate, {
            "review_hindi_aggregator_candidates": True
        }))
        self.assertFalse(engine.requires_hindi_editorial_review(candidate, {
            "review_hindi_aggregator_candidates": False
        }))

    def test_direct_native_hindi_feed_remains_eligible_for_quality_gate(self):
        candidate = {"lang": "hi", "feed": "Press Information Bureau Hindi (official releases)"}
        self.assertFalse(engine.requires_hindi_editorial_review(candidate, {
            "review_hindi_aggregator_candidates": True
        }))

    def test_verified_direct_hindi_publisher_feeds_are_configured_and_not_held_as_aggregators(self):
        import json
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        expected = {
            "BBC Hindi (direct publisher feed)": (
                "https://feeds.bbci.co.uk/hindi/rss.xml", "world"
            ),
            "Amar Ujala Editors' Pick (direct publisher feed)": (
                "https://www.amarujala.com/rss/editors-pick.xml", "india"
            ),
            "Amar Ujala Breaking News (direct publisher feed)": (
                "https://www.amarujala.com/rss/breaking-news.xml", "india"
            ),
        }
        configured = {feed["name"]: feed for feed in config["feeds"]}
        for name, (url, category) in expected.items():
            with self.subTest(feed=name):
                feed = configured[name]
                self.assertEqual(feed["url"], url)
                self.assertEqual(feed["lang"], "hi")
                self.assertEqual(feed["category"], category)
                self.assertFalse(engine.requires_hindi_editorial_review(
                    {"lang": feed["lang"], "feed": feed["name"]},
                    {"review_hindi_aggregator_candidates": True}
                ))

    def test_business_standard_hindi_category_feeds_are_configured(self):
        import json
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        feeds = {feed["url"]: feed for feed in config["feeds"]}
        expected = {
            "https://hindi.business-standard.com/rss/india-news.xml": "india",
            "https://hindi.business-standard.com/rss/markets.xml": "business",
            "https://hindi.business-standard.com/rss/economy.xml": "business",
            "https://hindi.business-standard.com/rss/cricket.xml": "sports",
            "https://hindi.business-standard.com/rss/economy/international.xml": "world",
        }
        for url, category in expected.items():
            with self.subTest(url=url):
                feed = feeds[url]
                self.assertEqual(feed["lang"], "hi")
                self.assertEqual(feed["category"], category)
                self.assertEqual(feed["market"], "IN")
                self.assertEqual(feed["country"], "IN")
                self.assertEqual(feed["publisher"], "Business Standard Hindi")

    def test_review_item_preserves_feed_provenance(self):
        candidate = {
            "lang": "hi", "title": "सरकार ने नई नीति की घोषणा की", "category": "india",
            "published": engine.datetime(2026, 12, 4, 5, 0, tzinfo=engine.timezone.utc),
            "summary": "सरकार ने आज नई नीति की घोषणा की। " * 8,
            "sources": [{"title": "Source", "url": "https://example.com/news", "publisher": "Example"}],
            "feed": "Google News NATION (hi)", "market": "IN"
        }
        item = engine.review_item(candidate, engine.datetime(2026, 12, 4, 6, 0, tzinfo=engine.timezone.utc),
                                  ["hindi_aggregator_editorial_review"])
        self.assertEqual(item["feed"], "Google News NATION (hi)")
        self.assertIn("hindi_aggregator_editorial_review", item["reasons"])

    def test_candidate_order_alternates_languages(self):
        candidates = [
            {"lang": "en", "score": 100}, {"lang": "en", "score": 90},
            {"lang": "hi", "score": 80}, {"lang": "hi", "score": 70},
            {"lang": "en", "score": 60},
        ]
        ordered = engine.balanced_candidates(candidates)
        self.assertEqual([c["lang"] for c in ordered], ["hi", "en", "hi", "en", "en"])
        self.assertEqual([c["score"] for c in ordered], [80, 100, 70, 90, 60])

    def test_hindi_translation_shortlist_is_bounded_and_market_balanced(self):
        candidates = []
        for market in ("IN", "US", "GB", "CA", "AU", "AE"):
            candidates.append({"market": market, "lang": "hi", "score": 200})
            for score in (100, 90, 80, 70):
                candidates.append({"market": market, "lang": "en", "score": score})
        selected = engine.hindi_translation_sources(candidates, 12)
        self.assertEqual(len(selected), 12)
        self.assertTrue(all(item["lang"] == "en" for item in selected))
        counts = {}
        for item in selected:
            counts[item["market"]] = counts.get(item["market"], 0) + 1
        self.assertEqual(counts, {"IN": 2, "US": 2, "GB": 2, "CA": 2, "AU": 2, "AE": 2})
        self.assertEqual(engine.hindi_translation_sources(candidates, 0), [])


if __name__ == "__main__":
    unittest.main()
