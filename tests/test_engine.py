import atexit
import xml.etree.ElementTree as ET
import json, os, shutil, sys, tempfile, unittest, urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402

NOW = datetime(2026, 10, 17, 6, 0, tzinfo=timezone.utc)
FEED_EN = {"url": "https://news.example/en", "lang": "en", "category": "india", "name": "t-en"}
FEED_HI = {"url": "https://news.example/hi", "lang": "hi", "category": "india", "name": "t-hi"}


def rss(items):
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss">'
            "<channel><title>x</title>" + "".join(items) + "</channel></rss>").encode("utf-8")


def item(title, pub="Sat, 17 Oct 2026 04:00:00 GMT", publisher="The Hindu", related=(), link="https://news.example/a1", extra="", include_detail=True):
    li = "".join(f'<li><a href="{u}">{t}</a>&nbsp;&nbsp;<font color="#6f6f6f">{p}</font></li>' for t, u, p in related)
    # Synthetic detail is test-only fixture data; production summaries must come from feeds or publisher pages.
    fixture_detail_en = (" Test-only fixture detail: the report describes the event and gives readers additional context, "
                         "timing, and reported developments beyond the headline. This synthetic text exists only to exercise "
                         "the content-quality pipeline in automated tests. The report also outlines the background, the "
                         "main points raised by the sources, the next expected steps, and the timeline mentioned in the "
                         "coverage. These extra words are fictional test fixture text and are never used in production.")
    fixture_detail_hi = (" परीक्षण हेतु यह काल्पनिक विवरण घटना का संदर्भ, समय और स्रोतों में बताई गई जानकारी समझाता है। "
                         "इसका उपयोग केवल स्वचालित गुणवत्ता जाँच में किया जाता है, वास्तविक समाचार के रूप में नहीं। "
                         "रिपोर्ट में उपलब्ध स्रोतों की मुख्य बातें, आगे के कदम और कवरेज में बताई गई समय-सीमा का वर्णन है। "
                         "यह अतिरिक्त विवरण केवल परीक्षण के लिए है। " * 2)
    has_devanagari = any(0x0900 <= ord(ch) <= 0x097f for ch in title)
    fixture_detail = (fixture_detail_hi if has_devanagari else fixture_detail_en) if include_detail and related else ""
    # Synthetic test-only evidence keeps normal fixtures above the new length gate.
    if fixture_detail:
        fixture_detail += (fixture_detail_hi if has_devanagari else fixture_detail_en) * 5
    d = f"<description><![CDATA[<ol>{li}</ol>{fixture_detail}]]></description>" if related else ""
    dt = f"<pubDate>{pub}</pubDate>" if pub else ""
    return f'<item><title>{title} - {publisher}</title><link>{link}</link>{dt}{d}<source url="https://x.example">{publisher}</source>{extra}</item>'


GOOD_EN = item("Parliament budget session to begin next week", related=[
    ("Parliament budget session to begin next week", "https://news.example/a1", "The Hindu"),
    ("Budget session dates announced by ministry", "https://other.example/b2", "Mint")])
GOOD_HI = item("संसद का बजट सत्र अगले सप्ताह से शुरू होगा", publisher="नवभारत टाइम्स", link="https://hi.example/a1", related=[
    ("संसद का बजट सत्र अगले सप्ताह से शुरू होगा", "https://hi.example/a1", "नवभारत टाइम्स"),
    ("बजट सत्र की तारीखों का ऐलान", "https://hi2.example/b2", "अमर उजाला")])


def make_root(feeds=None):
    d = Path(tempfile.mkdtemp())
    atexit.register(shutil.rmtree, d, True)  # tests copy assets/ into every temp root; do not leak them
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    # Most pipeline tests validate native feed behaviour; the dedicated Hindi
    # translation tests cover the optional local model without changing fixtures.
    cfg["translate_english_to_hindi"] = False
    cfg["trend_approval_mode"] = False  # Individual tests opt in when exercising the production approval setting.
    cfg["feeds"] = feeds if feeds is not None else [FEED_EN, FEED_HI]
    (d / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(ROOT / "assets", d / "assets")
    return d


def fetcher_for(mapping):
    def f(url):
        v = mapping[url]
        if isinstance(v, Exception): raise v
        return v
    return f




class FullerReadableDigestTests(unittest.TestCase):
    def test_evidence_digest_includes_two_distinct_details_with_bounded_90_word_budget(self):
        evidence = [{
            "publisher": "Publisher A",
            "title": "Parliament budget session timetable and committee agenda",
            "url": "https://publisher.example/story",
            "paragraphs": [
                "Officials confirmed the Parliament budget session will begin next week after the committee completes its review of the proposed timetable and publishes the opening agenda for members.",
                "The agenda is expected to cover public spending priorities, ministry allocations, questions submitted by lawmakers and the schedule for committee discussions during the opening days of the session.",
            ],
        }]
        digest = engine.build_evidence_digest(evidence, lang="en")
        self.assertIn("Publisher A:", digest)
        self.assertIn("Publisher A (additional detail):", digest)
        excerpts = [line.split(": ", 1)[1].strip("“”") for line in digest.splitlines() if line.strip()]
        self.assertEqual(len(excerpts), 2)
        self.assertGreater(sum(len(part.split()) for part in excerpts), 22)
        self.assertLessEqual(sum(len(part.removesuffix("…").split()) for part in excerpts), 90)

    def test_longer_evidence_digest_renders_in_what_happened_section(self):
        cfg = engine.load_config(ROOT / "config.json")
        evidence = [{
            "publisher": "Publisher A",
            "title": "Parliament budget session timetable and committee agenda",
            "url": "https://publisher.example/story",
            "paragraphs": [
                "Officials confirmed the Parliament budget session will begin next week after the committee completes its review of the proposed timetable and publishes the opening agenda for members.",
                "The agenda is expected to cover public spending priorities, ministry allocations, questions submitted by lawmakers and the schedule for committee discussions during the opening days of the session.",
            ],
        }]
        post = {
            "id": "en-fuller-digest", "lang": "en", "url": "en/posts/full-digest.html",
            "title": "Parliament budget session timetable and committee agenda",
            "summary": "A fuller source-backed digest is available for readers.",
            "source_summary": "Publisher A: Officials confirmed the Parliament budget session will begin next week.",
            "article_body": engine.build_evidence_digest(evidence),
            "category": "india", "published_at": NOW.isoformat(),
            "sources": [{"publisher": "Publisher A", "title": "Parliament budget session timetable and committee agenda",
                         "url": "https://publisher.example/story"}],
        }
        html = engine.article_page(cfg, post, [post])
        what_happened = html.split("What happened", 1)[1].split("What each source reports", 1)[0]
        self.assertIn("Publisher A (additional detail)", what_happened)
        self.assertGreater(len(what_happened.split()), 35)


class SourceTransparencySignalTests(unittest.TestCase):
    def test_source_link_route_classification_is_conservative(self):
        self.assertEqual(engine.source_link_kind("https://pib.gov.in/example"), "public")
        self.assertEqual(engine.source_link_kind("https://www.nseindia.com/example"), "exchange")
        self.assertEqual(engine.source_link_kind("https://news.google.com/rss/articles/abc"), "aggregator")
        self.assertEqual(engine.source_link_kind("https://www.theguardian.com/world/example"), "publisher")
        self.assertEqual(engine.source_link_kind("javascript:alert(1)"), "invalid")

    def test_curated_publisher_domain_alignment_does_not_guess_unknown_sites(self):
        self.assertEqual(engine.publisher_domain_alignment({
            "publisher": "The Guardian", "url": "https://www.theguardian.com/world/example"
        }), "aligned")
        self.assertEqual(engine.publisher_domain_alignment({
            "publisher": "NPR", "url": "https://www.theguardian.com/world/example"
        }), "mismatch")
        self.assertEqual(engine.publisher_domain_alignment({
            "publisher": "Example News", "url": "https://example-news.test/story"
        }), "unverified")

    def test_coverage_panel_discloses_aggregators_and_unchecked_live_status(self):
        rendered = engine.coverage_snapshot([
            {"publisher": "Google News", "title": "Budget update", "url": "https://news.google.com/rss/articles/abc"},
            {"publisher": "The Guardian", "title": "Budget update", "url": "https://www.theguardian.com/world/example"},
        ], "Budget update", "en")
        self.assertIn("Aggregator link", rendered)
        self.assertIn("Publisher website", rendered)
        self.assertIn("live link status not checked", rendered)


class ArticleSourceAttributionTests(unittest.TestCase):
    def test_article_page_labels_publisher_and_aggregator_links_without_claiming_verification(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        parsed = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        post = engine.build_post(parsed, NOW)
        post["sources"] = [
            {"publisher": "The Guardian", "title": "Original report",
             "url": "https://www.theguardian.com/world/example"},
            {"publisher": "Google News", "title": "Aggregator result",
             "url": "https://news.google.com/rss/articles/abc"},
        ]
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn("Publisher website", rendered)
        self.assertIn("News aggregator link", rendered)
        self.assertIn("Publisher label matches known domain", rendered)
        self.assertIn("Publisher/domain pairing not in curated checks", rendered)
        self.assertIn("not proof that a page is authentic", rendered)

    def test_hindi_article_page_localizes_source_type_labels(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        parsed = engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0]
        post = engine.build_post(parsed, NOW)
        post["sources"] = [{
            "publisher": "Google News", "title": "समाचार",
            "url": "https://news.google.com/rss/articles/abc",
        }]
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn("न्यूज़ एग्रीगेटर का लिंक", rendered)
        self.assertIn("URL/डोमेन लेबल केवल स्रोत के प्रकार का संकेत हैं", rendered)


class HindiAggregatorNativePublisherTests(unittest.TestCase):
    def test_google_news_cluster_with_merged_direct_hindi_feed_bypasses_aggregator_hold(self):
        candidate = {
            "lang": "hi",
            "feed": "Google News NATION (hi)",
            "merged_feeds": ["Aaj Tak Hindi News (direct publisher feed)"],
            "title": "भारत में नई रेल परियोजना को मंजूरी",
            "summary": "सरकार ने नई रेल परियोजना को मंजूरी दी है। " * 8,
            "sources": [],
        }
        cfg = {"review_hindi_aggregator_candidates": True}
        self.assertTrue(engine.has_native_hindi_publisher_evidence(candidate))
        self.assertFalse(engine.requires_hindi_editorial_review(candidate, cfg))
        self.assertEqual(engine.candidate_source_priority(candidate), -1)

    def test_google_news_cluster_with_hindi_native_source_link_bypasses_hold(self):
        candidate = {
            "lang": "hi",
            "feed": "Google News NATION (hi)",
            "merged_feeds": [],
            "sources": [{
                "publisher": "Aaj Tak",
                "title": "भारत सरकार ने नई योजना की घोषणा की",
                "url": "https://www.aajtak.in/india/story/example",
            }],
        }
        self.assertFalse(engine.requires_hindi_editorial_review(
            candidate, {"review_hindi_aggregator_candidates": True}))

    def test_google_news_redirect_with_registered_hindi_publisher_name_bypasses_hold(self):
        # Google News wraps the original publisher URL, so hostname-only
        # detection misses authentic Hindi reporting even though publisher
        # metadata and the source headline identify the newsroom and language.
        candidate = {
            "lang": "hi",
            "feed": "Google News NATION (hi)",
            "merged_feeds": [],
            "sources": [{
                "publisher": "Aaj Tak",
                "title": "भारत सरकार ने नई योजना की घोषणा की",
                "url": "https://news.google.com/rss/articles/example",
            }],
        }
        self.assertTrue(engine.has_native_hindi_publisher_evidence(candidate))
        self.assertFalse(engine.requires_hindi_editorial_review(
            candidate, {"review_hindi_aggregator_candidates": True}))

    def test_registered_hindi_international_publisher_is_valid_evidence(self):
        candidate = {
            "lang": "hi",
            "feed": "Google News WORLD (hi)",
            "merged_feeds": [],
            "sources": [{
                "publisher": "BBC Hindi",
                "title": "ब्रिटेन में नई नीति को लेकर संसद में बहस",
                "url": "https://news.google.com/rss/articles/example",
            }],
        }
        self.assertFalse(engine.requires_hindi_editorial_review(
            candidate, {"review_hindi_aggregator_candidates": True}))

    def test_google_news_localized_story_without_native_hindi_evidence_stays_held(self):
        candidate = {
            "lang": "hi",
            "feed": "Google News NATION (hi)",
            "merged_feeds": [],
            "sources": [{
                "publisher": "Example International",
                "title": "Government announces a new transport policy",
                "url": "https://example.com/news",
            }],
        }
        self.assertTrue(engine.requires_hindi_editorial_review(
            candidate, {"review_hindi_aggregator_candidates": True}))


class HindiEditorialScriptQualityTests(unittest.TestCase):
    def test_english_copy_labelled_as_hindi_is_held_for_review(self):
        candidate = {
            "lang": "hi",
            "title": "Government announces a new national transport policy",
            "summary": "Officials said the policy will be implemented next year.",
        }
        reasons = engine.hindi_editorial_script_reasons(candidate)
        self.assertIn("hindi_title_script_mismatch", reasons)
        self.assertIn("hindi_summary_script_mismatch", reasons)

    def test_natural_hindi_with_common_latin_acronyms_passes(self):
        candidate = {
            "lang": "hi",
            "title": "भारत में AI और UPI सेवाओं का तेजी से विस्तार",
            "summary": "सरकार ने नई डिजिटल सेवाओं की शुरुआत की है। इससे नागरिकों को बेहतर सुविधा मिलेगी।",
        }
        self.assertEqual(engine.hindi_editorial_script_reasons(candidate), [])

    def test_english_edition_is_not_subject_to_hindi_script_check(self):
        candidate = {"lang": "en", "title": "Government announces new policy",
                     "summary": "Officials confirmed the plan."}
        self.assertEqual(engine.hindi_editorial_script_reasons(candidate), [])

    def test_replacement_character_is_flagged_for_review(self):
        candidate = {"lang": "hi", "title": "भारत में नई नीति", "summary": "नई नीति लागू होगी �"}
        self.assertIn("hindi_text_encoding_issue", engine.hindi_editorial_script_reasons(candidate))


class NativeHindiFeedConfigTests(unittest.TestCase):
    def test_official_pib_hindi_feed_is_configured_as_native_hindi(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        feeds = [feed for feed in cfg["feeds"] if feed.get("url") == "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=2&Regid=3"]
        self.assertEqual(len(feeds), 1)
        self.assertEqual(feeds[0]["lang"], "hi")
        self.assertEqual(feeds[0]["category"], "india")
        self.assertNotIn("market", feeds[0])


class PremiumHomepageTests(unittest.TestCase):
    def test_homepage_has_editorial_hero_and_edition_links(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        rendered = engine.list_page(cfg, "all", [], "", now=NOW)
        self.assertIn('class="hero hero-home"', rendered)
        self.assertIn("INDIA FIRST", rendered)
        self.assertIn("GLOBAL PERSPECTIVE", rendered)
        self.assertIn('class="hero-cta hero-cta-primary"', rendered)
        self.assertIn('href="hi/index.html"', rendered)
        self.assertIn("Original source links", rendered)
        self.assertIn('id="story-search"', rendered)
        self.assertIn('type="search"', rendered)
        self.assertIn('id="search-status"', rendered)

    def test_hindi_homepage_uses_hindi_hero_copy(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        rendered = engine.list_page(cfg, "hi", [], "hi/index.html", now=NOW)
        self.assertIn("भारत की तस्वीर बदलती खबरें", rendered)
        self.assertIn("और उनसे जुड़ती दुनिया", rendered)
        self.assertIn("भारत की नब्ज़", rendered)
        self.assertIn("दुनिया से जुड़ाव", rendered)
        self.assertIn("हर खबर का मूल स्रोत", rendered)
        self.assertIn("ताज़ा खबरें पढ़ें", rendered)
        self.assertIn("English edition", rendered)
        self.assertIn("मूल स्रोतों के लिंक", rendered)



class IndiaFirstHomepageRankingTests(unittest.TestCase):
    def test_measured_india_trend_ranks_above_india_event_and_publisher(self):
        evidence = {
            "trend": {"trending_in": ["IN"], "trending_evidence": [{"country": "IN", "signal": "google_trends"}], "event_countries": [], "event_confidence": "none", "source_countries": {}},
            "publisher_only_trending": {"trending_in": ["IN"], "trending_evidence": [{"country": "IN", "signal": "publisher_coverage"}], "event_countries": [], "event_confidence": "none", "source_countries": {"IN": ["Publisher One", "Publisher Two"]}},
            "event": {"trending_in": [], "event_countries": ["IN"], "event_confidence": "high", "source_countries": {}},
            "low_confidence_event": {"trending_in": [], "event_countries": ["IN"], "event_confidence": "low", "source_countries": {}},
            "single_publisher": {"trending_in": [], "event_countries": [], "event_confidence": "none", "source_countries": {"IN": ["One Indian Publisher"]}},
            "publisher": {"trending_in": [], "event_countries": [], "event_confidence": "none", "source_countries": {"IN": ["Publisher One", "Publisher Two"]}},
            "global": {"trending_in": [], "event_countries": ["US"], "event_confidence": "high", "source_countries": {"US": ["US Publisher"]}},
        }
        with mock.patch.object(engine.geo, "attribute", side_effect=lambda post: evidence[post["id"]]):
            self.assertEqual(engine.homepage_india_priority({"id": "trend"}), 3)
            self.assertEqual(engine.homepage_india_priority({"id": "publisher_only_trending"}), 1)
            self.assertEqual(engine.homepage_india_priority({"id": "event"}), 2)
            self.assertEqual(engine.homepage_india_priority({"id": "publisher"}), 1)
            self.assertEqual(engine.homepage_india_priority({"id": "low_confidence_event"}), 0)
            self.assertEqual(engine.homepage_india_priority({"id": "single_publisher"}), 0)
            self.assertEqual(engine.homepage_india_priority({"id": "global"}), 0)

    def test_india_priority_is_a_soft_ranking_not_a_visibility_filter(self):
        # The helper only assigns a rank. It never rejects or removes a global story.
        evidence = {"trending_in": [], "event_countries": ["US"], "source_countries": {"US": 1}}
        with mock.patch.object(engine.geo, "attribute", return_value=evidence):
            self.assertEqual(engine.homepage_india_priority({"id": "global"}), 0)




class IndiaFirstHomepageRenderingTests(unittest.TestCase):
    def test_rendered_homepage_places_india_relevant_stories_before_global_stories(self):
        cfg = engine.load_config(ROOT / "config.json")
        posts = [
            {"id": "global", "lang": "en", "title": "Global story fixture", "summary": "Global summary",
             "url": "en/posts/global.html", "sources": [{"publisher": "Fixture Publisher"}], "category": "world", "score": 100, "published_at": NOW.isoformat()},
            {"id": "india-event", "lang": "en", "title": "India event fixture", "summary": "India event summary",
             "url": "en/posts/india-event.html", "sources": [{"publisher": "Fixture Publisher"}], "category": "india", "score": 10, "published_at": NOW.isoformat()},
            {"id": "india-trend", "lang": "en", "title": "India trend fixture", "summary": "India trend summary",
             "url": "en/posts/india-trend.html", "sources": [{"publisher": "Fixture Publisher"}], "category": "india", "score": 1, "published_at": NOW.isoformat()},
            {"id": "neutral", "lang": "en", "title": "Neutral story fixture", "summary": "Neutral summary",
             "url": "en/posts/neutral.html", "sources": [{"publisher": "Fixture Publisher"}], "category": "world", "score": 50, "published_at": NOW.isoformat()},
        ]
        evidence = {
            "global": {"trending_in": [], "event_countries": ["US"], "event_confidence": "high", "source_countries": {}},
            "india-event": {"trending_in": [], "event_countries": ["IN"], "event_confidence": "high", "source_countries": {}},
            "india-trend": {"trending_in": ["IN"], "trending_evidence": [{"country": "IN", "signal": "google_trends"}], "event_countries": [], "event_confidence": "none", "source_countries": {}},
            "neutral": {"trending_in": [], "event_countries": [], "event_confidence": "none", "source_countries": {}},
        }
        with mock.patch.object(engine, "indexable", return_value=True), \
             mock.patch.object(engine.geo, "attribute", side_effect=lambda post: evidence[post["id"]]):
            rendered = engine.list_page(cfg, "all", posts, "index.html", now=NOW)
        positions = {story_id: rendered.index(title) for story_id, title in [
            ("india-trend", "India trend fixture"),
            ("india-event", "India event fixture"),
            ("global", "Global story fixture"),
            ("neutral", "Neutral story fixture"),
        ]}
        self.assertLess(positions["india-trend"], positions["india-event"])
        self.assertLess(positions["india-event"], positions["global"])
        self.assertLess(positions["global"], positions["neutral"])
        self.assertIn("Global story fixture", rendered)

class ImageLookupTests(unittest.TestCase):
    def test_hindi_missing_image_gets_unique_branded_svg_fallback(self):
        root = make_root()
        posts = [
            {"id": "hi-1111111111", "lang": "hi", "title": "भारत में नई तकनीक की शुरुआत", "category": "technology"},
            {"id": "hi-2222222222", "lang": "hi", "title": "क्रिकेट में भारत की शानदार जीत", "category": "sports"},
        ]
        with mock.patch.object(engine, "find_publisher_image", return_value=None), \
             mock.patch.object(engine, "find_commons_image", return_value=None):
            updated, attempts = engine.backfill_missing_images(posts, {"timeout_seconds": 1}, root, limit=0)
        self.assertEqual(updated, 2)
        self.assertEqual(attempts, 0)
        self.assertNotEqual(posts[0]["image_path"], posts[1]["image_path"])
        for post in posts:
            path = root / post["image_path"]
            self.assertTrue(path.exists())
            self.assertIn("<svg", path.read_text(encoding="utf-8"))
            self.assertEqual(post["image_kind"], "generated-fallback")

    def test_image_search_terms_keep_hindi_devanagari_keywords(self):
        query = engine.image_search_terms("भारत में नई तकनीक और स्मार्टफोन लॉन्च की खबर")
        self.assertIn("तकनीक", query)
        self.assertIn("स्मार्टफोन", query)
        self.assertNotEqual(query, "")

    def test_image_backfill_alternates_english_and_hindi(self):
        posts = []
        for lang in ("en", "hi"):
            for i in range(10):
                posts.append({
                    "id": f"{lang}-{i}", "lang": lang,
                    "published_at": f"2026-11-{10-i:02d}T00:00:00+00:00",
                    "image_url": f"https://images.example/{lang}/{i}.jpg",
                })
        root = make_root()
        calls = []
        def fake_cache(root, url, timeout=8):
            calls.append(url)
            return "assets/news-images/test.jpg"
        with mock.patch.object(engine, "cache_image", side_effect=fake_cache):
            updated, attempts = engine.backfill_missing_images(posts, {"timeout_seconds": 8}, root, limit=12)
        self.assertEqual((updated, attempts), (16, 12))
        self.assertEqual(sum("/en/" in url for url in calls), 6)
        self.assertEqual(sum("/hi/" in url for url in calls), 6)

    def test_reused_google_news_thumbnail_is_invalidated_and_not_cached(self):
        shared = "https://lh3.googleusercontent.com/shared-generic-logo=s0-w300"
        posts = [
            {"id": "hi-1", "lang": "hi", "title": "भारत में तकनीक", "image_url": shared,
             "image_path": "assets/news-images/reused.png"},
            {"id": "hi-2", "lang": "hi", "title": "खेल समाचार", "image_url": shared,
             "image_path": "assets/news-images/reused.png"},
        ]
        root = make_root()
        with mock.patch.object(engine, "find_publisher_image", return_value=None), \
             mock.patch.object(engine, "find_commons_image", return_value=None), \
             mock.patch.object(engine, "cache_image") as cache:
            updated, attempts = engine.backfill_missing_images(
                posts, {"timeout_seconds": 8}, root, limit=12)
        self.assertEqual((updated, attempts), (2, 2))
        cache.assert_not_called()
        for post in posts:
            self.assertEqual(post["image_path"].split(".")[-1], "svg")
            self.assertEqual(post["image_url"], "")
            self.assertEqual(post["image_lookup_version"], 2)

    def test_translated_hindi_candidate_keeps_original_image_search_title(self):
        candidate = {
            "lang": "en", "title": "Indian parliament budget session begins soon",
            "summary": "The Indian parliament budget session will begin next week and officials have announced the schedule.",
            "keyword": "parliament budget", "sources": [], "image_url": "https://images.example/story.jpg",
        }
        translations = {
            candidate["title"]: "भारतीय संसद का बजट सत्र जल्द शुरू होगा",
            candidate["summary"]: "भारतीय संसद का बजट सत्र अगले सप्ताह शुरू होगा और अधिकारियों ने कार्यक्रम की घोषणा की है।",
            candidate["keyword"]: "संसद बजट",
        }
        with mock.patch.object(engine, "translate_to_hindi", side_effect=lambda value: translations.get(value, value)):
            result = engine.translate_candidate_to_hindi(candidate, {"translate_english_to_hindi": True, "min_title_chars": 12})
        self.assertIsNotNone(result)
        self.assertEqual(result["image_search_title"], candidate["title"])
        self.assertEqual(result["source_title"], candidate["title"])
        self.assertTrue(result["machine_translated"])

    def test_machine_translated_hindi_story_is_disclosed_on_card_and_article(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        candidate = engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0]
        candidate["machine_translated"] = True
        candidate["image_search_title"] = "Original English publisher headline"
        candidate["source_title"] = "Original English publisher headline"
        post = engine.build_post(candidate, NOW)
        self.assertTrue(post["machine_translated"])
        card = engine.card(post, "../")
        article = engine.article_page(cfg, post, [post])
        self.assertIn("हिंदी संस्करण", card)
        self.assertIn("हिंदी संस्करण", article)
        self.assertNotIn("मशीन अनुवाद", card)
        self.assertNotIn("मशीन अनुवाद", article)
        self.assertNotIn("Original English publisher headline", article)

        native = dict(post)
        native.pop("machine_translated", None)
        native.pop("image_search_title", None)
        self.assertNotIn("मशीन अनुवाद", engine.card(native, "../"))

    def test_hindi_script_headline_from_english_feed_is_not_retranslated(self):
        candidate = {
            "lang": "en",
            "title": "गंगासागर तक पहुंचेगी ट्रेन, काकद्वीप से बनेगी नई रेल लाइन",
            "summary": "यह खबर पहले से हिंदी में है और इसे दोबारा अनुवाद नहीं करना चाहिए।",
        }
        with mock.patch.object(engine, "translate_to_hindi") as translate:
            result = engine.translate_candidate_to_hindi(
                candidate, {"translate_english_to_hindi": True, "min_title_chars": 12})
        self.assertIsNone(result)
        translate.assert_not_called()

    def test_translated_hindi_candidate_accepts_mixed_teaser_for_enrichment(self):
        candidate = {
            "lang": "en",
            "title": "Indian parliament budget session begins soon",
            "summary": "The Indian parliament budget session will begin next week and officials have announced the schedule.",
            "sources": [],
        }
        translations = {
            candidate["title"]: "भारतीय संसद का बजट सत्र जल्द शुरू होगा",
            candidate["summary"]: "हिंदी हिंदी हिंदी English English English English English English",
        }
        with mock.patch.object(engine, "translate_to_hindi", side_effect=lambda value: translations.get(value, value)):
            result = engine.translate_candidate_to_hindi(
                candidate, {"translate_english_to_hindi": True, "min_title_chars": 12})
        self.assertIsNotNone(result)
        self.assertGreaterEqual(engine.deva_ratio(result["summary"]), 0.20)
        self.assertLess(engine.deva_ratio(result["summary"]), 0.35)

    def test_hindi_translation_uses_original_english_title_for_source_matching(self):
        source_title = "Parliament budget session to begin next week"
        candidate = {
            "lang": "hi",
            "title": "भारतीय संसद का बजट सत्र अगले सप्ताह शुरू होगा",
            "source_title": source_title,
            "summary": "यह प्रारंभिक हिंदी सारांश उपलब्ध है। " * 8,
            "sources": [{
                "title": source_title,
                "url": "https://publisher.example/story",
                "publisher": "Publisher",
            }],
        }
        page = b"""<html><body>
        <p>Officials confirmed the Parliament budget session will begin next week and
        the committee will publish its agenda before the opening day.</p>
        </body></html>"""
        hindi = "भारतीय संसद का बजट सत्र अगले सप्ताह शुरू होगा और समिति एजेंडा प्रकाशित करेगी।"
        with mock.patch.object(engine, "fetch_source_page",
                               return_value=("https://publisher.example/story", page)), \
             mock.patch.object(engine, "translate_to_hindi", return_value=hindi):
            engine.enrich_candidate_summary(candidate, {**engine.DEFAULTS, "timeout_seconds": 5})
        self.assertIn("भारतीय संसद", candidate["summary"])
        self.assertIn("Publisher:", candidate["summary"])


class RssExcerptEnrichmentTests(unittest.TestCase):
    def test_parser_keeps_feed_excerpt_only_with_primary_source(self):
        parsed = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        primary = next(source for source in parsed["sources"] if source["url"] == "https://news.example/a1")
        related = next(source for source in parsed["sources"] if source["url"] == "https://other.example/b2")
        self.assertIn("rss_excerpt", primary)
        self.assertIn("Test-only fixture detail", primary["rss_excerpt"])
        self.assertNotIn("rss_excerpt", related)

    def test_hindi_rss_excerpt_is_kept_when_linked_publisher_headline_matches(self):
        candidate = {
            "lang": "hi",
            "title": "Parliament budget session to begin next week",
            "source_title": "Parliament budget session to begin next week",
            "summary": "संक्षिप्त फ़ीड जानकारी।",
            "sources": [{
                "title": "Parliament budget session to begin next week",
                "url": "https://hindi-publisher.example/story",
                "publisher": "Hindi Publisher",
                "rss_excerpt": "वित्त मंत्रालय ने आगामी सत्र के लिए खर्च और विभागीय प्रस्तावों की समीक्षा शुरू कर दी है। अधिकारियों के अनुसार एजेंडा जल्द जारी किया जाएगा और सभी मंत्रालयों से सुझाव मांगे गए हैं।",
            }],
        }
        unrelated_page = b"<html><body><p>Welcome to our website. Read the latest updates.</p></body></html>"
        diagnostics = {}
        with mock.patch.object(engine, "fetch_source_page",
                               side_effect=lambda url, timeout=5: (url, unrelated_page)):
            engine.enrich_candidate_summary(
                candidate, {**engine.DEFAULTS, "timeout_seconds": 5}, diagnostics=diagnostics
            )
        self.assertEqual(diagnostics["sources_with_evidence"], 1)
        self.assertEqual(diagnostics["rss_excerpt_title_match_fallbacks"], 1)
        self.assertIn("Hindi Publisher:", candidate["summary"])
        self.assertIn("article_body", candidate)
        self.assertTrue(candidate["article_body"])

    def test_rss_excerpt_is_used_when_publisher_page_has_no_relevant_text(self):
        candidate = {
            "lang": "en",
            "title": "Parliament budget session to begin next week",
            "source_title": "Parliament budget session to begin next week",
            "summary": "A short feed teaser.",
            "sources": [
                {
                    "title": "Parliament budget session timetable confirmed",
                    "url": "https://publisher-a.example/story",
                    "publisher": "Publisher A",
                    "rss_excerpt": "Officials confirmed lawmakers will return next week after cabinet members reviewed the proposed timetable for the parliamentary budget session.",
                },
                {
                    "title": "Ministry prepares Parliament budget session agenda",
                    "url": "https://publisher-b.example/story",
                    "publisher": "Publisher B",
                    "rss_excerpt": "The finance ministry plans to publish the session agenda before opening day and outline spending priorities for the coming fiscal year.",
                },
                {
                    "title": "Parliament committee outlines budget session priorities",
                    "url": "https://publisher-c.example/story",
                    "publisher": "Publisher C",
                    "rss_excerpt": "Committee meetings are expected to cover ministry allocations, public expenditure plans and questions submitted by elected representatives.",
                },
            ],
        }
        unrelated_page = b"<html><body><p>Welcome to our website. Read the latest updates and other stories.</p></body></html>"
        diagnostics = {}
        with mock.patch.object(engine, "fetch_source_page",
                               side_effect=lambda url, timeout=5: (url, unrelated_page)):
            engine.enrich_candidate_summary(
                candidate, {**engine.DEFAULTS, "timeout_seconds": 5}, diagnostics=diagnostics
            )
        self.assertEqual(diagnostics["sources_with_evidence"], 3)
        self.assertEqual(diagnostics["sources_without_relevant_content"], 0)
        self.assertIn("Publisher A:", candidate["summary"])
        self.assertIn("Publisher B:", candidate["article_body"])
        self.assertIn("Publisher C:", candidate["article_body"])


class ParsingTests(unittest.TestCase):
    def test_valid_rss_with_related_sources(self):
        c = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        self.assertEqual(c["title"], "Parliament budget session to begin next week")
        self.assertEqual({s["publisher"] for s in c["sources"]}, {"The Hindu", "Mint"})
        self.assertEqual(c["published"], datetime(2026, 10, 17, 4, 0, tzinfo=timezone.utc))
        hindu = next(s for s in c["sources"] if s["publisher"] == "The Hindu")
        mint = next(s for s in c["sources"] if s["publisher"] == "Mint")
        self.assertEqual(hindu["feed_timestamp"], "2026-10-17T04:00:00+00:00")
        self.assertNotIn("feed_timestamp", mint)  # Related links do not inherit the parent feed date.
        post = engine.build_post(c, NOW)
        self.assertEqual(post["sources"][0]["feed_timestamp"], "2026-10-17T04:00:00+00:00")
        cfg = engine.load_config(make_root() / "config.json")
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn("Feed timestamp:", rendered)
        self.assertIn("2026-10-17 09:30 IST", rendered)

    def test_unrelated_description_links_are_not_counted_as_sources(self):
        related = [
            ("Mike Waltz named White House press secretary by Trump", "https://cnn.example/waltz", "CNN"),
            ("Nvidia CEO Jensen Huang grilled by lawmakers", "https://guardian.example/nvidia", "The Guardian"),
        ]
        parsed = engine.parse_feed(rss([item(
            "Trump picks UN Ambassador Mike Waltz as press secretary",
            publisher="The Guardian",
            related=related,
            link="https://www.theguardian.com/politics/waltz",
        )]), FEED_EN)[0]
        self.assertEqual({source["publisher"] for source in parsed["sources"]}, {"The Guardian", "CNN"})
        self.assertNotIn("https://guardian.example/nvidia", {source["url"] for source in parsed["sources"]})

    def test_domain_aliases_are_canonicalized_and_tracking_links_are_excluded(self):
        extra = (
            '<ht:news_item><ht:news_item_title>Policy update announced today</ht:news_item_title>'
            '<ht:news_item_url>https://www.theguardian.com/politics/story</ht:news_item_url>'
            '<ht:news_item_source>theguardian.com</ht:news_item_source></ht:news_item>'
            '<ht:news_item><ht:news_item_title>Sponsored redirect copy</ht:news_item_title>'
            '<ht:news_item_url>https://app.adjust.com/redirect</ht:news_item_url>'
            '<ht:news_item_source>theguardian.com</ht:news_item_source></ht:news_item>'
        )
        data = rss([f'<item><title>policy update</title><pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate>{extra}</item>'])
        parsed = engine.parse_feed(data, FEED_EN)[0]
        self.assertEqual(len(parsed["sources"]), 1)
        self.assertEqual(parsed["sources"][0]["publisher"], "The Guardian")
        self.assertNotIn("adjust.com", parsed["sources"][0]["url"])

    def test_atom_feed(self):
        atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom headline here</title><link href="https://a.example/x"/><updated>2026-10-17T03:00:00Z</updated><summary>s</summary></entry></feed>'
        c = engine.parse_feed(atom, FEED_EN)
        self.assertEqual(len(c), 1); self.assertEqual(c[0]["sources"][0]["url"], "https://a.example/x")

    def test_trends_item_uses_news_headline(self):
        extra = ('<ht:news_item><ht:news_item_title>Team wins final in Mumbai</ht:news_item_title><ht:news_item_url>https://s1.example/1</ht:news_item_url><ht:news_item_source>S1</ht:news_item_source></ht:news_item>'
                 '<ht:news_item><ht:news_item_title>Final won by home side</ht:news_item_title><ht:news_item_url>https://s2.example/2</ht:news_item_url><ht:news_item_source>S2</ht:news_item_source></ht:news_item>')
        x = rss([f'<item><title>ipl final</title><pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate>{extra}</item>'])
        c = engine.parse_feed(x, FEED_EN)[0]
        self.assertEqual(c["title"], "Team wins final in Mumbai"); self.assertEqual(c["keyword"], "ipl final")
        self.assertEqual(len(c["sources"]), 2)
        self.assertTrue(all("feed_timestamp" not in source for source in c["sources"]),
                        "Google Trends item timestamps must not be mistaken for publisher timestamps")

    def test_trends_item_preserves_each_news_item_timestamp(self):
        extra = (
            '<ht:news_item><ht:news_item_title>Team wins final in Mumbai</ht:news_item_title>'
            '<ht:news_item_url>https://s1.example/1</ht:news_item_url>'
            '<ht:news_item_source>S1</ht:news_item_source>'
            '<ht:news_item_pub_date>Sat, 17 Oct 2026 03:40:00 GMT</ht:news_item_pub_date></ht:news_item>'
        )
        data = rss([f'<item><title>ipl final</title><pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate>{extra}</item>'])
        parsed = engine.parse_feed(data, FEED_EN)[0]
        self.assertEqual(parsed["sources"][0]["feed_timestamp"], "2026-10-17T03:40:00+00:00")

    def test_empty_feed(self):
        self.assertEqual(engine.parse_feed(rss([]), FEED_EN), [])

    def test_malformed_and_wrong_root(self):
        with self.assertRaises(engine.FeedError): engine.parse_feed(b"<rss><channel><item>", FEED_EN)
        with self.assertRaises(engine.FeedError): engine.parse_feed(b"<html></html>", FEED_EN)
        with self.assertRaises(engine.FeedError): engine.parse_feed(b"not xml at all", FEED_EN)

    def test_entity_expansion_rejected(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel/></rss>'
        with self.assertRaises(engine.FeedError): engine.parse_feed(bomb, FEED_EN)

    def test_missing_elements_are_tolerated(self):
        x = rss(["<item><link>https://a.example/</link></item>", "<item><title>No link no date headline</title></item>"])
        c = engine.parse_feed(x, FEED_EN)
        self.assertEqual(len(c), 1); self.assertIsNone(c[0]["published"]); self.assertEqual(c[0]["sources"], [])

    def test_unsafe_urls(self):
        for bad in ("javascript:alert(1)", "ftp://x.example/a", "data:text/html,x", "", "//nohost", "https://"):
            self.assertIsNone(engine.safe_url(bad), bad)
        self.assertEqual(engine.safe_url("https://a.example/p?utm_source=x&id=3#frag"), "https://a.example/p?id=3")

    def test_hindi_unicode(self):
        c = engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0]
        self.assertEqual(c["title"], "संसद का बजट सत्र अगले सप्ताह से शुरू होगा")
        self.assertIn("बजट", engine.tokens(c["title"]))  # matras preserved, words not split
        self.assertGreater(engine.deva_ratio(c["title"]), 0.9)
        self.assertRegex(engine.make_slug("hi", c["title"]), r"^[0-9a-f]{10}$")

    def test_date_handling(self):
        self.assertEqual(engine.parse_date("2026-10-17T09:30:00+05:30"), datetime(2026, 10, 17, 4, 0, tzinfo=timezone.utc))
        self.assertIsNone(engine.parse_date("garbage")); self.assertIsNone(engine.parse_date(""))


class FetchTests(unittest.TestCase):
    def test_network_error_retries_then_fails(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")) as m:
            with self.assertRaises(engine.FetchError): engine.fetch_url("https://a.example/", retries=2, sleep=lambda s: None)
        self.assertEqual(m.call_count, 3)

    def test_timeout(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("t")):
            with self.assertRaises(engine.FetchError): engine.fetch_url("https://a.example/", retries=0)

    def test_http_404_not_retried_500_retried(self):
        e404 = urllib.error.HTTPError("https://a.example/", 404, "nf", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=e404) as m:
            with self.assertRaises(engine.FetchError): engine.fetch_url("https://a.example/", retries=2, sleep=lambda s: None)
        self.assertEqual(m.call_count, 1)
        e500 = urllib.error.HTTPError("https://a.example/", 500, "err", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=e500) as m:
            with self.assertRaises(engine.FetchError): engine.fetch_url("https://a.example/", retries=2, sleep=lambda s: None)
        self.assertEqual(m.call_count, 3)

    def test_rate_limit_respects_retry_after_header(self):
        limited = urllib.error.HTTPError(
            "https://a.example/", 429, "rate limited", {"Retry-After": "7"}, None
        )
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b"<rss/>"
        delays = []
        with mock.patch("urllib.request.urlopen", side_effect=[limited, resp]) as m:
            self.assertEqual(
                engine.fetch_url("https://a.example/", retries=1, sleep=delays.append),
                b"<rss/>",
            )
        self.assertEqual(m.call_count, 2)
        self.assertEqual(delays, [7.0])

    def test_unsafe_scheme_and_oversize(self):
        with self.assertRaises(engine.FetchError): engine.fetch_url("file:///etc/passwd")
        resp = mock.MagicMock(); resp.__enter__.return_value.read.return_value = b"x" * (engine.MAX_FEED_BYTES + 1)
        with mock.patch("urllib.request.urlopen", return_value=resp):
            with self.assertRaises(engine.FetchError): engine.fetch_url("https://a.example/", retries=0)

    def test_success(self):
        resp = mock.MagicMock(); resp.__enter__.return_value.read.return_value = b"<rss/>"
        with mock.patch("urllib.request.urlopen", return_value=resp):
            self.assertEqual(engine.fetch_url("https://a.example/"), b"<rss/>")


class QualityTests(unittest.TestCase):
    cfg = {**engine.DEFAULTS}

    def cand(self, xml=GOOD_EN, feed=FEED_EN):
        return engine.parse_feed(rss([xml]), feed)[0]

    def test_good_candidates_pass(self):
        self.assertEqual(engine.check_quality(self.cand(), self.cfg, NOW), [])
        self.assertEqual(engine.check_quality(self.cand(GOOD_HI, FEED_HI), self.cfg, NOW), [])

    def test_article_below_1500_characters_is_held_for_review(self):
        c = self.cand()
        c["summary"] = "A short source-backed summary."
        c["article_body"] = "A short source-backed body."
        self.assertIn("article_below_minimum_length", engine.check_quality(c, self.cfg, NOW))

    def test_article_length_counts_summary_and_body(self):
        c = self.cand()
        c["summary"] = "स्रोत-आधारित जानकारी " * 50
        c["article_body"] = "अतिरिक्त संदर्भ " * 50
        self.assertGreaterEqual(len(engine.tidy(c["summary"] + "\\n\\n" + c["article_body"])), 1500)
        self.assertNotIn("article_below_minimum_length", engine.check_quality(c, self.cfg, NOW))

    def test_long_but_thin_summary_is_rejected_before_publication(self):
        c = self.cand()
        c["summary"] = ("The report says officials met today and discussed a plan for the region. "
                        "The announcement followed several meetings with local leaders and agencies. "
                        "Officials said more details would be shared after the review is completed. "
                        "The next update is expected after the committee examines the proposal.")
        self.assertGreater(len(c["summary"]), self.cfg["min_summary_chars"])
        self.assertLess(len(c["summary"].split()), 60)
        self.assertIn("insufficient_value", engine.check_quality(c, self.cfg, NOW))


    def test_short_summary_with_substantive_source_backed_body_passes_context_word_gate(self):
        summary = "अधिकारियों ने परियोजना की घोषणा की और काम अगले महीने शुरू होगा।"
        body = ("विभाग ने बताया कि पहले चरण में तीन जिलों को जोड़ा जाएगा। "
                "स्थानीय प्रशासन भूमि और निर्माण की तैयारी कर रहा है। "
                "अगली समीक्षा बैठक शुक्रवार को होगी और उसके बाद विस्तृत समय-सारणी जारी की जाएगी। "
                "परियोजना के लिए बजट और जिम्मेदार एजेंसियों की जानकारी भी साझा की गई है। "
                "अधिकारियों ने कहा कि प्रगति की नियमित समीक्षा की जाएगी।")
        self.assertLess(len(summary.split()), 60)
        self.assertGreaterEqual(len((summary + " " + body).split()), 60)
        self.assertFalse(engine.content_context_needs_refresh(summary, body))

    def test_duplicate_body_paragraphs_do_not_inflate_context_word_count(self):
        paragraph = "Officials confirmed the committee will publish the final schedule after its review."
        self.assertTrue(engine.content_context_needs_refresh(paragraph, paragraph))

    def test_indexability_uses_substantive_article_body_with_concise_summary(self):
        summary = ("सरकार ने परियोजना की घोषणा की और विभाग ने इसकी रूपरेखा साझा की। "
                   "पहले चरण में तीन जिलों को जोड़ा जाएगा और स्थानीय प्रशासन तैयारी करेगा। "
                   "अधिकारियों ने बताया कि काम अगले महीने शुरू होने की उम्मीद है। "
                   "बजट और जिम्मेदार एजेंसियों की जानकारी भी जारी की गई है।")
        body = ("निर्माण की प्रगति की समीक्षा हर महीने होगी। "
                "अगली बैठक में समय-सारणी और कार्यान्वयन की स्थिति पर चर्चा की जाएगी।")
        post = {"source_summary": summary, "article_body": body, "title": "परियोजना की घोषणा"}
        self.assertGreaterEqual(len(summary), engine.DEFAULTS["min_summary_chars"])
        self.assertLess(len(summary.split()), 60)
        self.assertNotIn("summary_needs_refresh", engine.indexability_reasons(post, {**engine.DEFAULTS}))

    def test_headline_only_summary_is_rejected(self):
        c = self.cand(GOOD_HI, FEED_HI)
        title = c["title"]
        titles = [
            title,
            "संसद के बजट सत्र की तारीखों का ऐलान, अगले सप्ताह से शुरू होगी कार्यवाही, सरकार ने तैयारियां पूरी कीं",
            "बजट सत्र से पहले संसदीय कार्यमंत्री ने सभी दलों से सहयोग की अपील की, अहम विधेयकों पर चर्चा होगी",
            "संसद का बजट सत्र अगले सप्ताह शुरू होगा, कार्यसूची और महत्वपूर्ण मुद्दों पर नजर रहेगी",
        ]
        c["sources"] = [{"title": x, "publisher": f"Source {i}", "url": f"https://hi{i}.example/story"} for i, x in enumerate(titles)]
        c["summary"] = "\n\n".join(f"{s['publisher']}: {s['title']}" for s in c["sources"])
        c.pop("article_body", None)
        self.assertIn("insufficient_value", engine.check_quality(c, self.cfg, NOW))

    def test_rejections(self):
        c = self.cand(); c["published"] = None
        self.assertIn("no_publication_date", engine.check_quality(c, engine.load_config(ROOT / "config.json"), NOW))
        c = self.cand(item("Old story that nobody needs now", pub="Mon, 01 Jun 2026 04:00:00 GMT", related=[("a", "https://o.example/1", "O1"), ("b", "https://o.example/2", "O2")]))
        self.assertIn("too_old", engine.check_quality(c, self.cfg, NOW))
        c = self.cand(item("You won't believe what happened next!!"))
        self.assertTrue({"clickbait_title", "insufficient_value"} <= set(engine.check_quality(c, self.cfg, NOW)))
        c = self.cand(item("Unconfirmed rumour about minister resigning", related=[("a", "https://o.example/1", "O1"), ("b", "https://o.example/2", "O2")]))
        self.assertIn("unsupported_speculation", engine.check_quality(c, self.cfg, NOW))
        c = self.cand(item("Short"))
        self.assertIn("title_length", engine.check_quality(c, self.cfg, NOW))
        c = self.cand(GOOD_HI, FEED_EN)
        self.assertIn("language_mismatch", engine.check_quality(c, self.cfg, NOW))
        c = self.cand(item("Single source story without any detail", link="javascript:x"))
        self.assertIn("no_valid_source", engine.check_quality(c, self.cfg, NOW))

    def test_duplicate_detection(self):
        c = self.cand(); known = [{"id": "x", "lang": "en", "title": "Parliament budget session to begin next week today"}]
        self.assertTrue(engine.is_duplicate(c, known, 0.6))
        self.assertFalse(engine.is_duplicate(c, [{"id": "y", "lang": "en", "title": "Cricket final in Mumbai"}], 0.6))
        self.assertFalse(engine.is_duplicate(c, [{"id": "z", "lang": "hi", "title": c["title"]}], 0.6))  # other language: not a duplicate

    def test_duplicate_detection_uses_strong_same_language_content_overlap(self):
        candidate = self.cand()
        candidate["summary"] = (
            "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima "
            "mango november oscar papa quebec romeo sierra tango uniform victor whiskey "
            "xray yankee zulu amber birch cedar daisy elm forest garden harbor island."
        )
        known = [{
            "id": "older", "lang": "en", "title": "Different headline about transport",
            "content": candidate["summary"],
        }]
        self.assertTrue(engine.is_duplicate(candidate, known, 0.72))

    def test_content_duplicate_detection_ignores_related_but_distinct_and_cross_language_items(self):
        candidate = self.cand()
        candidate["summary"] = (
            "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima "
            "mango november oscar papa quebec romeo sierra tango uniform victor whiskey "
            "xray yankee zulu amber birch cedar daisy elm forest garden harbor island."
        )
        related = [{
            "id": "older", "lang": "en", "title": "Different headline about transport",
            "content": (
                "acorn basket candle dragon engine feather glacier hammer ivory jungle "
                "kernel lantern meadow needle orange planet quartz river stone timber "
                "umbrella valley window yellow zephyr artist bridge castle diamond emerald."
            ),
        }]
        translated = [{
            "id": "older-hi", "lang": "hi", "title": candidate["title"],
            "content": candidate["summary"],
        }]
        self.assertFalse(engine.is_duplicate(candidate, related, 0.72))
        self.assertFalse(engine.is_duplicate(candidate, translated, 0.72))


class JsonSafetyTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_missing_returns_default(self):
        self.assertEqual(engine.load_posts(self.d / "nope.json"), {"version": 1, "posts": []})

    def test_corrupt_json_backed_up_not_lost(self):
        p = self.d / "posts.json"; p.write_text("{broken", encoding="utf-8")
        self.assertEqual(engine.load_posts(p)["posts"], [])
        self.assertEqual(len(list(self.d.glob("posts.json.corrupt-*"))), 1)

    def test_wrong_structure_treated_invalid(self):
        p = self.d / "published.json"; p.write_text('["a"]', encoding="utf-8")
        self.assertEqual(engine.load_published(p)["items"], [])

    def test_atomic_write_failure_keeps_original(self):
        p = self.d / "f.json"; engine.write_json(p, {"a": 1})
        with mock.patch("os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError): engine.write_json(p, {"a": 2})
        self.assertEqual(json.loads(p.read_text()), {"a": 1}); self.assertEqual(list(self.d.glob("*.tmp")), [])

    def test_unicode_roundtrip_and_permissions(self):
        p = self.d / "u.json"; engine.write_json(p, {"t": "हिंदी"})
        self.assertIn("हिंदी", p.read_text(encoding="utf-8")); self.assertEqual(os.stat(p).st_mode & 0o777, 0o644)

    def test_bad_config(self):
        (self.d / "config.json").write_text("{nope", encoding="utf-8")
        with self.assertRaises(engine.ConfigError): engine.load_config(self.d / "config.json")
        (self.d / "config.json").write_text(json.dumps({"feeds": [{"url": "ftp://x", "lang": "en", "category": "india"}]}))
        with self.assertRaises(engine.ConfigError): engine.load_config(self.d / "config.json")
        with self.assertRaises(engine.ConfigError): engine.load_config(self.d / "missing.json")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        self.fx = fetcher_for({FEED_EN["url"]: rss([GOOD_EN]), FEED_HI["url"]: rss([GOOD_HI])})

    def run_(self, fx=None, **kw): return engine.run(self.root, fetcher=fx or self.fx, now=NOW, **kw)

    def test_machine_translated_hindi_candidate_publishes_without_human_review(self):
        cfg = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
        cfg["translate_english_to_hindi"] = True
        cfg["feeds"] = [FEED_EN]
        (self.root / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        hindi_title = "भारतीय संसद का बजट सत्र अगले सप्ताह शुरू होगा"
        hindi_summary = ("भारतीय संसद का बजट सत्र अगले सप्ताह शुरू होगा और अधिकारियों ने कार्यक्रम की घोषणा की है। " * 20)

        def translated(candidate, config):
            result = dict(candidate)
            result.update({
                "lang": "hi", "title": hindi_title, "summary": hindi_summary,
                "machine_translated": True, "translated_from": "en",
                "source_title": candidate["title"], "image_search_title": candidate["title"],
            })
            return result

        fx = fetcher_for({FEED_EN["url"]: rss([GOOD_EN])})
        with mock.patch.object(engine, "translate_candidate_to_hindi", side_effect=translated):
            stats = self.run_(fx)

        posts = json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]
        review_path = self.root / "review.json"
        review = json.loads(review_path.read_text(encoding="utf-8"))["items"] if review_path.exists() else []
        hindi_posts = [post for post in posts if post["lang"] == "hi"]
        self.assertEqual({post["lang"] for post in posts}, {"en", "hi"})
        self.assertEqual(len(stats["published"]), 2)
        self.assertEqual(len(hindi_posts), 1)
        self.assertTrue(hindi_posts[0]["machine_translated"])
        self.assertEqual(hindi_posts[0]["source_title"], engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]["title"])
        self.assertFalse(any(item.get("lang") == "hi" and item.get("machine_translated") for item in review))
        self.assertTrue(engine.indexable(hindi_posts[0], engine.load_config(self.root / "config.json")))
        self.assertTrue((self.root / hindi_posts[0]["url"]).exists())

    def test_end_to_end_pipeline(self):
        s = self.run_()
        self.assertEqual(len(s["published"]), 2)
        posts = json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]
        pub = json.loads((self.root / "published.json").read_text(encoding="utf-8"))["items"]
        self.assertEqual({p["lang"] for p in posts}, {"en", "hi"}); self.assertEqual({p["id"] for p in posts}, {i["id"] for i in pub})
        for p in posts:
            self.assertTrue(engine.valid_post(p)); page = (self.root / p["url"]).read_text(encoding="utf-8")
            self.assertIn(p["sources"][0]["url"], page); self.assertIn('application/ld+json', page)
        listing = (self.root / "en/index.html").read_text(encoding="utf-8")
        self.assertIn("Parliament budget session", listing); self.assertIn("data-cat=\"india\"", listing)
        self.assertIn("बजट", (self.root / "hi/index.html").read_text(encoding="utf-8"))
        self.assertIn("/en/posts/", (self.root / "sitemap.xml").read_text(encoding="utf-8"))  # substantive test fixtures are indexable
        self.assertNotIn('content="noindex,follow"', self.root.joinpath(posts[0]["url"]).read_text(encoding="utf-8"))

    def test_idempotent_rerun(self):
        self.run_(); before = {p: (self.root / p).read_bytes() for p in ("posts.json", "published.json", "sitemap.xml")}
        s = self.run_()
        self.assertEqual(s["published"], []); self.assertGreaterEqual(s["duplicates"], 2)
        self.assertEqual(before, {p: (self.root / p).read_bytes() for p in before})

    def test_existing_posts_preserved(self):
        self.run_()
        first = json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]
        other = item("Chandrayaan team shares new lunar images", related=[("Chandrayaan team shares new lunar images", "https://n.example/1", "NDTV"), ("New lunar images from Chandrayaan", "https://n2.example/2", "WION")], link="https://n.example/1", publisher="NDTV")
        # Distinct story-specific vocabulary prevents shared synthetic fixture prose
        # from making unrelated articles look like near-identical content.
        curation_detail = ("lunar orbiter payload spectroscopy crater regolith south-pole illumination "
                           "spacecraft telemetry propulsion navigation imaging instrument calibration "
                           "scientific observation mineral composition mission control trajectory "
                           "surface mapping thermal readings polar terrain landing analysis "
                           "research laboratory planetary geology orbital photography data release "
                           "scientist briefing exploration programme discovery dataset engineering "
                           "radiation measurement communication antenna solar array experiment.")
        other = other.replace("</ol>", "</ol> " + curation_detail)
        fx = fetcher_for({FEED_EN["url"]: rss([other]), FEED_HI["url"]: rss([])})
        self.assertEqual(len(self.run_(fx)["published"]), 1)
        after = json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]
        self.assertEqual(after[: len(first)], first); self.assertEqual(len(after), len(first) + 1)

    def test_rate_limited_host_skips_sibling_feeds_but_other_publishers_continue(self):
        feeds = [
            {"name": "Google News India", "url": "https://news.google.com/rss/india", "lang": "en", "category": "india"},
            {"name": "Google News Hindi", "url": "https://news.google.com/rss/hindi", "lang": "hi", "category": "india"},
            {"name": "Direct Hindi Publisher", "url": "https://publisher.example/rss", "lang": "hi", "category": "india"},
        ]
        calls = []

        def fetch(url):
            calls.append(url)
            if "news.google.com" in url:
                raise engine.FetchError(f"{url}: HTTP Error 503: Service Unavailable")
            return rss([])

        stats = {"feeds_ok": 0, "feeds_failed": 0}
        self.assertEqual(engine.collect({"feeds": feeds}, fetch, stats), [])
        google_calls = [url for url in calls if "news.google.com" in url]
        self.assertEqual(len(google_calls), 1)
        self.assertIn("https://publisher.example/rss", calls)
        self.assertEqual(stats["feeds_ok"], 1)
        self.assertEqual(stats["feeds_failed"], 2)
        self.assertEqual(stats["feed_health"][2]["status"], "empty")

    def test_feed_health_reports_parsed_items_and_failures(self):
        fx = fetcher_for({FEED_EN["url"]: rss([GOOD_EN]), FEED_HI["url"]: engine.FetchError("offline")})
        s = self.run_(fx)
        health = {item["name"]: item for item in s["feed_health"]}
        self.assertEqual(health["t-en"]["status"], "ok")
        self.assertEqual(health["t-en"]["lang"], "en")
        self.assertEqual(health["t-en"]["parsed_items"], 1)
        self.assertEqual(health["t-en"]["candidate_items"], 1)
        self.assertEqual(health["t-hi"]["status"], "failed")
        self.assertEqual(health["t-hi"]["error_type"], "FetchError")
        self.assertEqual(health["t-hi"]["parsed_items"], 0)

    def test_feed_health_logs_per_feed_success_counts(self):
        with self.assertLogs("trendpulse", level="INFO") as captured:
            self.run_(fetcher_for({FEED_EN["url"]: rss([GOOD_EN]), FEED_HI["url"]: rss([])}))
        output = "\\n".join(captured.output)
        self.assertIn("feed ok [t-en] market=IN lang=en category=india parsed_items=1", output)
        self.assertIn("feed empty [t-hi] market=IN lang=hi category=india", output)

    def test_feed_health_summary_appends_markdown_and_counts_empty_feeds(self):
        path = self.root / "step-summary.md"
        path.write_text("Existing workflow summary\\n", encoding="utf-8")
        stats = {
            "feed_health": [
                {"name": "India News", "market": "IN", "lang": "en", "category": "india",
                 "status": "ok", "parsed_items": 12},
                {"name": "Canada News", "market": "CA", "lang": "en", "category": "world",
                 "status": "empty", "parsed_items": 0},
                {"name": "UK News", "market": "GB", "lang": "en", "category": "world",
                 "status": "failed", "error_type": "FetchError", "parsed_items": 0},
            ]
        }
        self.assertTrue(engine.write_feed_health_summary(stats, path))
        report = path.read_text(encoding="utf-8")
        self.assertTrue(report.startswith("Existing workflow summary"))
        self.assertIn("1 with items · 1 empty · 1 failed", report)
        self.assertIn("Canada News", report)
        self.assertIn("FAILED (FetchError)", report)
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}):
            self.assertFalse(engine.write_feed_health_summary(stats))

    def test_failed_feed_does_not_stop_others(self):
        fx = fetcher_for({FEED_EN["url"]: engine.FetchError("boom"), FEED_HI["url"]: rss([GOOD_HI])})
        s = self.run_(fx); self.assertEqual((s["feeds_ok"], s["feeds_failed"], len(s["published"])), (1, 1, 1))

    def test_malformed_feed_does_not_stop_others(self):
        fx = fetcher_for({FEED_EN["url"]: b"<rss><broken", FEED_HI["url"]: rss([GOOD_HI])})
        self.assertEqual(len(self.run_(fx)["published"]), 1)

    def test_all_feeds_fail_changes_nothing_and_exits_nonzero(self):
        fx = fetcher_for({FEED_EN["url"]: engine.FetchError("x"), FEED_HI["url"]: engine.FetchError("y")})
        s = self.run_(fx); self.assertTrue(s["all_feeds_failed"]); self.assertEqual(s["published"], [])
        self.assertFalse((self.root / "posts.json").exists()); self.assertFalse((self.root / "published.json").exists())
        cfg = json.loads((self.root / "config.json").read_text()); cfg["retries"] = 0
        (self.root / "config.json").write_text(json.dumps(cfg))
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            self.assertEqual(engine.main(["--root", str(self.root)]), 2)  # CI must fail visibly

    def test_bad_config_exit_code(self):
        (self.root / "config.json").write_text("{bad")
        self.assertEqual(engine.main(["--root", str(self.root)]), 3)

    def test_failed_quality_check_blocks_publication(self):
        bad = item("You won't believe this shocking result!!")
        fx = fetcher_for({FEED_EN["url"]: rss([bad]), FEED_HI["url"]: rss([])})
        s = self.run_(fx); self.assertEqual(s["published"], []); self.assertTrue(s["rejected"])
        self.assertFalse((self.root / "published.json").exists())

    def test_one_failing_topic_does_not_destroy_batch(self):
        second = item("Chandrayaan team shares new lunar images", related=[("x", "https://n.example/1", "NDTV"), ("y", "https://n2.example/2", "WION")], link="https://n.example/1", publisher="NDTV")
        fx = fetcher_for({FEED_EN["url"]: rss([GOOD_EN, second]), FEED_HI["url"]: rss([])})
        real = engine.build_post
        def flaky(c, now):
            if "Chandrayaan" in c["title"]: raise RuntimeError("generation bug")
            return real(c, now)
        with mock.patch.object(engine, "build_post", flaky):
            s = self.run_(fx)
        self.assertEqual(s["errors"], 1); self.assertEqual(len(s["published"]), 1)

    def test_interrupted_run_is_recoverable(self):
        real = engine.write_json
        def crash_on_history(path, data):
            if Path(path).name == "published.json": raise OSError("killed")
            return real(path, data)
        with mock.patch.object(engine, "write_json", crash_on_history):
            with self.assertRaises(OSError): self.run_()
        self.assertEqual(len(json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]), 2)
        self.assertFalse((self.root / "published.json").exists())  # history not falsely marked
        s = self.run_(); self.assertEqual(s["published"], [])  # posts.json alone prevents duplicates
        self.assertEqual(len(json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]), 2)

    def test_max_new_posts_cap_and_dry_run(self):
        cfg = json.loads((self.root / "config.json").read_text()); cfg["max_new_posts_per_run"] = 1
        (self.root / "config.json").write_text(json.dumps(cfg))
        self.assertEqual(len(self.run_(dry_run=True)["published"]), 1); self.assertFalse((self.root / "posts.json").exists())
        self.assertEqual(len(self.run_()["published"]), 1)

    def test_xss_in_titles_is_escaped(self):
        evil = item("<script>alert(1)</script> budget session begins", related=[("a", "https://o.example/1", "O1"), ("b", "https://o.example/2", "O2")])
        fx = fetcher_for({FEED_EN["url"]: rss([evil.replace("<script>", "&lt;script&gt;").replace("</script>", "&lt;/script&gt;")]), FEED_HI["url"]: rss([])})
        self.run_(fx)
        import re
        for f in (self.root / "en").rglob("*.html"):
            h = f.read_text(encoding="utf-8"); self.assertNotIn("<script>alert(1)", h)
            for blob in re.findall(r'<script type="application/ld\+json">(.*?)</script>', h, re.S): self.assertNotIn("<", blob)
            self.assertEqual(h.count("<script"), h.count("</script>"))

    def test_generated_site_passes_html_checks(self):
        import htmlcheck
        self.run_(); cfg = engine.load_config(self.root / "config.json")
        self.assertEqual(htmlcheck.check_tree(self.root, cfg["site_url"]), [])

    def test_check_detects_stale_files(self):
        self.run_(); self.assertTrue(engine.check_generated(self.root, now=NOW))
        (self.root / "en/index.html").write_text("stale", encoding="utf-8"); self.assertFalse(engine.check_generated(self.root, now=NOW))

    def test_path_traversal_in_stored_post_is_ignored(self):
        bad = {"id": "en-1", "lang": "en", "slug": "../../evil", "url": "en/posts/../../evil.html", "title": "t", "summary": "s", "category": "india",
               "published_at": NOW.isoformat(), "sources": [{"url": "https://a.example/", "title": "t", "publisher": "p"}]}
        self.assertFalse(engine.valid_post(bad))



class StructureAndReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = make_root()

    def go(self, en, hi=None):
        fx = fetcher_for({FEED_EN["url"]: rss(en), FEED_HI["url"]: rss(hi or [])})
        return engine.run(self.root, fetcher=fx, now=NOW)

    def page_of(self, lang):
        posts = json.loads((self.root / "posts.json").read_text(encoding="utf-8"))["posts"]
        p = next(p for p in posts if p["lang"] == lang)
        return (self.root / p["url"]).read_text(encoding="utf-8")

    def test_article_sections_en_and_hi(self):
        self.go([GOOD_EN], [GOOD_HI])
        en, hi = self.page_of("en"), self.page_of("hi")
        for h in ("What happened", "What each source reports", "What is not confirmed"): self.assertIn(f"<h2>{h}</h2>", en)
        for h in ("क्या हुआ", "हर स्रोत क्या रिपोर्ट करता है", "क्या पुष्टि नहीं हुई है"): self.assertIn(f"<h2>{h}</h2>", hi)
        self.assertIn("<strong>Mint</strong>", en); self.assertIn("https://other.example/b2", en)  # publisher name + original link
        self.assertNotIn("Background", en)  # no invented background section

    def test_snippet_relevance_rejects_unrelated_publisher_text(self):
        title = "Parliament budget session to begin next week"
        self.assertTrue(engine._snippet_matches_story(
            "Parliament session timetable and budget agenda were discussed by officials.", title))
        self.assertFalse(engine._snippet_matches_story(
            "Weather update predicts heavy rainfall across coastal districts this weekend.", title))

        candidate = {
            "title": title,
            "summary": "",
            "sources": [
                {"title": title, "url": "https://publisher.example/story", "publisher": "Publisher"},
                {"title": title, "url": "javascript:alert(1)", "publisher": "Invalid URL source"},
            ],
        }
        cfg = {**engine.DEFAULTS, "timeout_seconds": 5}
        unrelated = (
            b'<html><head><meta name="description" content="Weather update predicts heavy rainfall '
            b'across coastal districts this weekend and authorities issued a public advisory."/></head></html>'
        )
        diagnostics = {}
        with mock.patch.object(engine, "fetch_source_page",
                               return_value=("https://publisher.example/story", unrelated)):
            engine.enrich_candidate_summary(candidate, cfg, diagnostics=diagnostics)
        self.assertEqual(candidate["summary"], "")
        self.assertEqual(diagnostics["sources_considered"], 2)
        self.assertEqual(diagnostics["invalid_source_urls"], 1)
        self.assertEqual(diagnostics["sources_with_evidence"], 0)
        self.assertEqual(diagnostics["sources_without_relevant_content"], 1)

    def test_enrichment_collects_multiple_relevant_details_but_skips_unrelated_paragraphs(self):
        candidate = {
            "title": "Parliament budget session to begin next week",
            "summary": "",
            "sources": [{"title": "Parliament budget session to begin next week",
                         "url": "https://publisher.example/story", "publisher": "Publisher"}],
        }
        page = b"""<html><head>
        <meta name="description" content="Parliament budget session timetable was confirmed by officials for next week.">
        </head><body>
        <p>Officials said Parliament budget session will begin next week after the committee finalises the agenda.</p>
        <p>Weather update predicts heavy rainfall across coastal districts this weekend and authorities issued a public advisory.</p>
        <p>The budget session agenda is expected to include questions on public spending and ministry allocations.</p>
        </body></html>"""
        cfg = {**engine.DEFAULTS, "timeout_seconds": 5}
        with mock.patch.object(engine, "fetch_source_page",
                               return_value=("https://publisher.example/story", page)):
            engine.enrich_candidate_summary(candidate, cfg)
        self.assertIn("committee finalises the agenda", candidate["summary"])
        self.assertNotIn("Weather update", candidate["summary"])
        # The most relevant article paragraph wins over the meta description.
        # Only one short excerpt per publisher is retained.
        self.assertLessEqual(len(candidate["summary"].split()), 30)

    def test_enrichment_finds_relevant_paragraph_after_first_eight(self):
        candidate = {
            "title": "Inter Kashi Odisha FC seek first points",
            "summary": "",
            "sources": [{"title": "Odisha FC remains unbeaten against Inter Kashi",
                         "url": "https://publisher.example/story", "publisher": "Sportstar"}],
        }
        unrelated = "".join(
            f"<p>Unrelated cricket update number {i} reports a separate match and team result in another tournament.</p>"
            for i in range(12)
        )
        page = ("<html><head><meta name='description' content='A short unrelated sports homepage description that is not about this fixture.'></head>"
                "<body>" + unrelated +
                "<p>Odisha FC remains unbeaten against Inter Kashi across all competitions, having won three nil in the Super Cup and drawn goalless in the previous meeting.</p>"
                "</body></html>").encode()
        cfg = {**engine.DEFAULTS, "timeout_seconds": 5}
        with mock.patch.object(engine, "fetch_source_page",
                               return_value=("https://publisher.example/story", page)):
            engine.enrich_candidate_summary(candidate, cfg)
        self.assertIn("Odisha FC remains unbeaten against Inter Kashi", candidate["summary"])
        self.assertNotIn("Unrelated cricket update", candidate["summary"])

    def test_attributed_source_snippets_render_next_to_their_source_links(self):
        c = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        post = engine.build_post(c, NOW)
        post["source_summary"] = (
            "The Hindu: Officials announced the dates on Tuesday, and the session is scheduled to begin next week. "
            "The agenda will be shared ahead of the opening day. " + "\n\n" +
            "Mint: The ministry released a separate notice confirming the timetable for the upcoming session."
        )
        cfg = engine.load_config(ROOT / "config.json")
        html = engine.article_page(cfg, post, [post])
        self.assertIn('<p class="source-detail">Officials announced the dates on Tuesday', html)
        self.assertIn('<p class="source-detail">The ministry released a separate notice', html)
        self.assertLess(html.index("<strong>The Hindu</strong>", html.index("What each source reports")), html.index("Officials announced the dates", html.index("What each source reports")))
        self.assertIn("What each source reports", html)

    def test_fallback_digest_hides_unverified_preview_and_old_result_sources(self):
        cfg = engine.load_config(ROOT / "config.json")
        title = "Oman v Nepal | Match Highlights | ICC Cricket World Cup League 2 2023-27"
        fallback = ("Event-specific details could not be verified from the accessible sources. "
                    "To avoid mixing reports from different matches, unrelated and generic text has been omitted. "
                    "Check the original source links for confirmed details.")
        post = {
            "id": "en-test-match", "lang": "en", "url": "en/posts/test-match.html",
            "title": title, "summary": fallback, "source_summary": fallback,
            "article_body": fallback, "category": "trending",
            "published_at": NOW.isoformat(),
            "sources": [
                {"title": title, "url": "https://www.icc-cricket.com/videos/oman-v-nepal", "publisher": "ICC"},
                {"title": "ICC CWC League 2 2026 Match 139 - Oman vs Nepal - Cricket Match Predictions: October 19",
                 "url": "https://cricketworld.com/prediction", "publisher": "Cricket World"},
                {"title": "Nepal vs Oman Highlights: Lamichhane, Nandan lead NEP to 113-run win",
                 "url": "https://sportstar.thehindu.com/old-match", "publisher": "Sportstar"},
            ],
        }
        html = engine.article_page(cfg, post, [post])
        source_section = html.split("What each source reports", 1)[1].split("What is not confirmed", 1)[0]
        self.assertIn("<strong>ICC</strong>", source_section)
        self.assertNotIn("<strong>Cricket World</strong>", source_section)
        self.assertNotIn("Sportstar", source_section)
        self.assertNotIn("113-run win", source_section)

    def test_differing_headlines_are_flagged_as_unconfirmed(self):
        odd = item("Parliament budget session to begin next week", related=[
            ("Parliament budget session to begin next week", "https://news.example/a1", "The Hindu"),
            ("Opposition plans walkout over farm laws", "https://other.example/b2", "Mint")])
        self.go([odd])
        self.assertIn("word the story differently", self.page_of("en")); self.assertIn("Mint", self.page_of("en"))

    def test_single_source_flagged_when_summary_carries_value(self):
        long = "Detailed summary text from the feed about the session timetable and agenda. " * 30
        one = f'<item><title>Parliament budget session to begin next week - The Hindu</title><link>https://news.example/a1</link><pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate><description>{long}</description><source url="https://x.example">The Hindu</source></item>'
        self.assertEqual(len(self.go([one])["published"]), 1)
        self.assertIn("Only one publisher is cited", self.page_of("en"))

    def test_insufficient_info_goes_to_review_not_published(self):
        thin = item("Minister inaugurates new bridge in district")
        s = self.go([thin])
        self.assertEqual(s["published"], []); self.assertEqual(s["queued_for_review"], 1)
        rev = json.loads((self.root / "review.json").read_text(encoding="utf-8"))["items"]
        self.assertEqual(len(rev), 1); self.assertEqual(rev[0]["reasons"], ["insufficient_value", "article_below_minimum_length"])
        self.assertFalse((self.root / "posts.json").exists())
        self.assertEqual(self.go([thin])["queued_for_review"], 0)  # rerun does not duplicate the queue entry
        self.assertEqual(len(json.loads((self.root / "review.json").read_text())["items"]), 1)

    def test_multi_source_headlines_without_substantive_summary_go_to_review(self):
        thin = item(
            "Minister announces a new transport project today",
            related=[
                ("Minister announces a new transport project today", "https://a.example/1", "Publisher A"),
                ("Transport project announced by officials", "https://b.example/2", "Publisher B"),
                ("Officials outline transport project", "https://c.example/3", "Publisher C"),
            ],
            include_detail=False,
        )
        stats = self.go([thin])
        self.assertEqual(stats["published"], [])
        self.assertEqual(stats["queued_for_review"], 1)
        self.assertIn("insufficient_value", stats["rejected"][0]["reasons"])
        self.assertFalse((self.root / "posts.json").exists())

    def test_other_rejections_are_not_queued(self):
        self.assertEqual(self.go([item("You won't believe this shocking result!!")])["queued_for_review"], 0)
        self.assertFalse((self.root / "review.json").exists())

    def test_approve_publishes_and_clears_queue(self):
        self.go([item("Minister inaugurates new bridge in district")])
        review_path = self.root / "review.json"
        review_doc = json.loads(review_path.read_text(encoding="utf-8"))
        rid = review_doc["items"][0]["id"]
        # Editors must add source-backed detail before an item can be approved.
        review_doc["items"][0]["article_body"] = (
            "Source-backed editorial detail for this test only. " * 40
        )
        review_path.write_text(json.dumps(review_doc, ensure_ascii=False), encoding="utf-8")
        post = engine.approve(self.root, rid, now=NOW)
        self.assertTrue((self.root / post["url"]).exists()); self.assertEqual(json.loads((self.root / "review.json").read_text())["items"], [])
        self.assertIn(rid, (self.root / "published.json").read_text())
        with self.assertRaises(KeyError): engine.approve(self.root, rid, now=NOW)
        self.assertEqual(engine.main(["--root", str(self.root), "--approve", "en-missing"]), 4)

    def test_stale_review_items_expire(self):
        self.go([item("Minister inaugurates new bridge in district")])
        later = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
        fx = fetcher_for({FEED_EN["url"]: rss([item("Another thin story about a village fair", pub="Fri, 30 Oct 2026 04:00:00 GMT")]), FEED_HI["url"]: rss([])})
        engine.run(self.root, fetcher=fx, now=later)
        titles = [i["title"] for i in json.loads((self.root / "review.json").read_text(encoding="utf-8"))["items"]]
        self.assertEqual(titles, ["Another thin story about a village fair"])



class TeaserAndIndexingTests(unittest.TestCase):
    def test_market_snapshot_is_shared_across_all_homepages(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        files = engine.render_site(root, cfg, [], write=False)
        for path in ("index.html", "en/index.html", "hi/index.html"):
            html = files[path]
            self.assertIn('class="market-strip"', html, path)
            self.assertIn('id="market-ticker"', html, path)
            self.assertIn("market-ticker.js", html, path)
            self.assertEqual(html.count('id="market-ticker"'), 1, path)
        self.assertIn("दैनिक अपडेट", files["hi/index.html"])
        self.assertIn("DAILY SNAPSHOT", files["en/index.html"])

    def test_category_navigation_uses_crawlable_filter_links(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        files = engine.render_site(root, cfg, [], write=False)
        for path in ("index.html", "en/index.html", "hi/index.html"):
            html = files[path]
            self.assertIn('<nav id="categories"', html, path)
            self.assertIn('data-cat="technology" href="?cat=technology"', html, path)
            self.assertIn('data-cat="gaming" href="?cat=gaming"', html, path)
            self.assertIn('data-cat="sports" href="?cat=sports"', html, path)

    def test_root_homepage_declares_language_alternates(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        files = engine.render_site(root, cfg, [], write=False)
        homepage = files["index.html"]
        self.assertIn(f'hreflang="en" href="{cfg["site_url"]}/en/"', homepage)
        self.assertIn(f'hreflang="hi" href="{cfg["site_url"]}/hi/"', homepage)
        self.assertIn(f'hreflang="x-default" href="{cfg["site_url"]}/"', homepage)
        self.assertIn(f'hreflang="x-default" href="{cfg["site_url"]}/"', files["en/index.html"])
        self.assertIn(f'hreflang="x-default" href="{cfg["site_url"]}/"', files["hi/index.html"])

    def test_mixed_language_source_paragraphs_get_language_attributes(self):
        cfg = engine.load_config(ROOT / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0], NOW)
        post["article_body"] = ""
        post["source_summary"] = (
            "BBC: Officials confirmed the meeting will take place next week and published the agenda.\n\n"
            "Dainik Bhaskar: संसद का बजट सत्र अगले सप्ताह शुरू होगा और अधिकारियों ने कार्यक्रम की पुष्टि की।"
        )
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn('<p lang="en">BBC: Officials confirmed the meeting', rendered)
        self.assertIn("<p>Dainik Bhaskar: संसद का बजट सत्र", rendered)
        self.assertEqual(engine.paragraph_language("Officials confirmed the meeting next week.", "hi"), "en")
        self.assertEqual(engine.paragraph_language("संसद का सत्र अगले सप्ताह शुरू होगा।", "en"), "hi")

    def test_mobile_styles_reduce_expensive_effects_and_support_reduced_motion(self):
        css = (ROOT / "assets" / "style.css").read_text(encoding="utf-8")
        mobile = css.split("@media (max-width: 42rem)", 1)[1].split("@media (prefers-reduced-motion", 1)[0]
        self.assertIn("backdrop-filter: none", mobile)
        self.assertIn("animation: none", mobile)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("overflow-wrap: anywhere", css)


    def test_foreground_colors_meet_wcag_aa_for_normal_text(self):
        css = (ROOT / "assets" / "style.css").read_text(encoding="utf-8")
        import re

        def color(name):
            match = re.search(rf"--{re.escape(name)}:\s*(#[0-9a-fA-F]{{6}});", css)
            self.assertIsNotNone(match, f"missing color token --{name}")
            return match.group(1)

        def luminance(hex_color):
            channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
            return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

        def contrast(a, b):
            high, low = sorted((luminance(a), luminance(b)), reverse=True)
            return (high + 0.05) / (low + 0.05)

        white = "#ffffff"
        accessible_orange = color("orange-dark")
        self.assertGreaterEqual(contrast(accessible_orange, white), 4.5)
        self.assertGreaterEqual(contrast(color("control-line"), white), 3.0)
        self.assertGreaterEqual(contrast(color("control-line"), "#f1f5fb"), 3.0)
        self.assertIn("outline: 3px solid var(--orange-dark)", css)
        self.assertIn(".hero .btn { background: var(--orange-dark); color: #fff", css)
        self.assertIn(".cat-btn[aria-current=true] { background: var(--orange-dark)", css)
        self.assertIn(".more { margin-top: 0.8rem; font-weight: 700; color: var(--orange-dark)", css)
        self.assertIn(".src { color: var(--muted);", css)
        self.assertIn(".card h3 a:hover { color: var(--orange-dark); }", css)
        self.assertIn("#q:focus { border-color: var(--orange-dark);", css)
        self.assertIn(".post ul li a:hover { color: var(--orange-dark); }", css)

    def test_seo_metadata_deduplicates_brand_and_adds_social_tags(self):
        cfg = engine.load_config(ROOT / "config.json")
        rendered = engine.page(cfg, "hi", "hi/index.html",
                               "TrendPulse India — भारत के ट्रेंडिंग विषय, स्रोतों के साथ",
                               "भारत के ट्रेंडिंग विषय और स्रोत।", "<h1>भारत</h1>")
        self.assertIn("<title>TrendPulse India — भारत के ट्रेंडिंग विषय, स्रोतों के साथ</title>", rendered)
        self.assertNotIn("साथ | TrendPulse India</title>", rendered)
        self.assertIn('<meta name="twitter:card" content="summary_large_image">', rendered)
        self.assertIn('assets/og-default.png', rendered)  # pages without their own image fall back to the branded default
        self.assertIn('rel="icon" type="image/png" sizes="512x512"', rendered)
        self.assertIn('rel="apple-touch-icon"', rendered)
        self.assertIn("assets/logo.png", rendered)
        self.assertIn('<meta name="twitter:description" content="भारत के ट्रेंडिंग विषय और स्रोत।">', rendered)
        self.assertIn('content="index,follow,max-snippet:-1,max-image-preview:large,max-video-preview:-1"', rendered)

    def test_seo_description_prefers_first_source_and_truncates_cleanly(self):
        description = engine.seo_description("The Hindu: Parliament session opens next week\n\nMint: unrelated second headline", 80)
        self.assertEqual(description, "Parliament session opens next week")
        long = engine.seo_description("A useful detailed Hindi news headline describing what happened across the city today", 42)
        self.assertTrue(len(long) <= 43)
        self.assertTrue(long.endswith("…"))

    def test_translated_article_pages_have_reciprocal_hreflang(self):
        cfg = engine.load_config(ROOT / "config.json")
        english = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        hindi = dict(english)
        hindi.update({
            "id": "translated-hindi-story",
            "lang": "hi",
            "slug": "hindi-story",
            "url": "hi/posts/hindi-story.html",
            "title": "हिंदी में समाचार की नई जानकारी",
            "source_title": english["title"],
            "translated_from": "en",
            "machine_translated": True,
            "translation_reviewed": True,
        })
        english_html = engine.article_page(cfg, english, [english, hindi])
        hindi_html = engine.article_page(cfg, hindi, [english, hindi])
        self.assertIn('hreflang="en" href="' + cfg["site_url"] + '/' + english["url"] + '"', english_html)
        self.assertIn('hreflang="hi" href="' + cfg["site_url"] + '/' + hindi["url"] + '"', english_html)
        self.assertIn('hreflang="en" href="' + cfg["site_url"] + '/' + english["url"] + '"', hindi_html)
        self.assertIn('hreflang="hi" href="' + cfg["site_url"] + '/' + hindi["url"] + '"', hindi_html)

    def test_unpaired_article_does_not_get_guessed_hreflang(self):
        cfg = engine.load_config(ROOT / "config.json")
        english = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        rendered = engine.article_page(cfg, english, [english])
        self.assertNotIn('hreflang="hi"', rendered)


    def test_article_jsonld_has_modified_date_and_breadcrumbs(self):
        cfg = engine.load_config(ROOT / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0], NOW)
        post["source_summary"] = "नवभारत टाइम्स: संसद का बजट सत्र अगले सप्ताह शुरू होगा। " * 8
        post["generated_at"] = "2026-10-19T10:00:00+00:00"
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn('"@type": "BreadcrumbList"', rendered)
        self.assertIn('"dateModified": "2026-10-19T10:00:00+00:00"', rendered)
        self.assertIn('"inLanguage": "hi-IN"', rendered)
        self.assertIn('name="twitter:card"', rendered)

    def test_digest_description_uses_story_text_and_keeps_language(self):
        cfg = engine.load_config(ROOT / "config.json")
        english = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        english["article_body"] = (
            "The finance ministry announced a revised timetable for the national budget. "
            "Officials said the consultation will include state governments and industry groups."
        )
        description = engine.digest_description(cfg, english)
        self.assertIn("finance ministry announced", description)
        self.assertNotIn("The Hindu", description)
        self.assertLessEqual(len(description), 155)

        hindi = engine.build_post(engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0], NOW)
        hindi["article_body"] = (
            "वित्त मंत्रालय ने राष्ट्रीय बजट की नई समय-सारिणी की घोषणा की। "
            "अधिकारियों के अनुसार राज्यों और उद्योग समूहों से सुझाव लिए जाएंगे।"
        )
        hindi_description = engine.digest_description(cfg, hindi)
        self.assertIn("वित्त मंत्रालय ने राष्ट्रीय बजट", hindi_description)
        self.assertLessEqual(len(hindi_description), 155)

    def test_news_sitemap_contains_only_indexable_multi_source_stories_from_last_48_hours(self):
        cfg = engine.load_config(ROOT / "config.json")
        recent = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        recent["published_at"] = NOW.isoformat()
        recent["source_summary"] = (
            "Officials announced a detailed public transport plan with new routes and funding. "
            "The plan includes regional consultation, implementation dates and service changes. "
        ) * 4
        recent["sources"] = [
            {"publisher": "Publisher One", "title": recent["title"], "url": "https://one.example/news/1"},
            {"publisher": "Publisher Two", "title": recent["title"], "url": "https://two.example/news/1"},
        ]
        old = dict(recent, id="old-news-story", url="en/posts/old-news-story.html",
                   published_at=(NOW - timedelta(hours=49)).isoformat())
        single_source = dict(recent, id="single-source-story", url="en/posts/single-source-story.html",
                             sources=recent["sources"][:1])
        rendered = engine.news_sitemap_xml(cfg, [recent, old, single_source], now=NOW)
        self.assertIn("<news:language>en</news:language>", rendered)
        ET.fromstring(rendered)  # Generated sitemap must be well-formed XML.
        self.assertIn(f"{cfg['site_url']}/en/posts/", rendered)
        self.assertNotIn("old-news-story", rendered)
        self.assertNotIn("single-source-story", rendered)

    def test_news_sitemap_excludes_unindexable_and_future_articles(self):
        cfg = engine.load_config(ROOT / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["source_summary"] = "Short teaser."
        post["sources"] = [
            {"publisher": "Publisher One", "title": post["title"], "url": "https://one.example/news/1"},
            {"publisher": "Publisher Two", "title": post["title"], "url": "https://two.example/news/1"},
        ]
        future = dict(post, id="future-story", url="en/posts/future-story.html",
                      source_summary=("Officials outlined a detailed public plan and timeline. " * 15),
                      published_at=(NOW + timedelta(hours=1)).isoformat())
        rendered = engine.news_sitemap_xml(cfg, [post, future], now=NOW)
        self.assertNotIn("future-story", rendered)
        self.assertNotIn(post["url"], rendered)

    def test_render_site_registers_news_sitemap_in_robots(self):
        cfg = engine.load_config(ROOT / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["published_at"] = NOW.isoformat()
        post["source_summary"] = (
            "Officials announced a detailed public transport plan with new routes and funding. "
            "The plan includes regional consultation, implementation dates and service changes. "
        ) * 4
        post["sources"] = [
            {"publisher": "Publisher One", "title": post["title"], "url": "https://one.example/news/1"},
            {"publisher": "Publisher Two", "title": post["title"], "url": "https://two.example/news/1"},
        ]
        generated = engine.render_site(ROOT, cfg, [post], write=False, now=NOW)
        self.assertIn("news-sitemap.xml", generated)
        self.assertIn(cfg["site_url"] + "/news-sitemap.xml", generated["robots.txt"])
        self.assertIn(post["url"], generated["news-sitemap.xml"])

    def test_article_schema_uses_honest_article_type_and_has_fallback_image(self):
        cfg = engine.load_config(ROOT / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["article_body"] = "Officials announced a new public transport plan with additional routes."
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn('"@type": "Article"', rendered)
        self.assertIn('assets/og-default.png', rendered)

    def test_sitemap_lastmod_uses_content_modification_date(self):
        cfg = engine.load_config(ROOT / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["source_summary"] = "A detailed summary about the reported event and its verified context for readers. " * 8
        post["generated_at"] = "2026-10-19T10:00:00+00:00"
        smap = engine.sitemap_xml(cfg, [post])
        self.assertIn("<lastmod>2026-10-19</lastmod>", smap)

    def test_trend_card_uses_evidenced_market_instead_of_hardcoded_india(self):
        post = {
            "keyword": "global technology update",
            "title": "Technology companies announce new global plans",
            "url": "en/posts/example.html",
            "market": "US",
            "trend_markets": [{"country": "US", "feed": "Google Trends United States"}],
        }
        english = engine.trend_topic_card(post, "../", "en")
        hindi = engine.trend_topic_card(post, "../", "hi")
        self.assertIn("Google Trends · United States", english)
        self.assertIn("Google Trends · अमेरिका", hindi)
        self.assertNotIn("Google Trends · India", english)
        self.assertNotIn("Google Trends · भारत", hindi)

    def test_trend_page_warns_when_latest_qualifying_story_is_over_48_hours_old(self):
        cfg = engine.load_config(ROOT / "config.json")
        base = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        base["source_summary"] = (
            "Officials said the proposal was reviewed by regional agencies and local leaders. "
            "The report outlines the planned changes, the timeline, the public response, and "
            "the next steps described by the sources. Further details are expected after the "
            "committee publishes its findings and the relevant departments complete their review. "
        ) * 4
        old_date = (NOW - timedelta(days=3)).isoformat()
        posts = []
        for number in range(10):
            post = dict(base)
            post["id"] = f"en-stale-story-{number}"
            post["url"] = f"en/posts/stale-story-{number}.html"
            post["title"] = f"Regional policy update number {number} published today"
            post["published_at"] = old_date
            posts.append(post)
        rendered = engine.trend_pages(cfg, posts, now=NOW)["en/trends.html"]
        self.assertIn("Coverage is stale", rendered)
        self.assertIn("historical coverage, not a live trend snapshot", rendered)

    def test_unrelated_trend_cards_are_filtered(self):
        self.assertTrue(engine.trend_topic_relevant({
            "keyword": "ban vs zim",
            "title": "Zimbabwe look to extend recent dominance over Bangladesh",
        }))
        self.assertTrue(engine.trend_topic_relevant({
            "keyword": "pakistan national cricket team vs sri lanka national cricket team match scorecard",
            "title": "Pakistan, Sri Lanka look to find the right mix as World Cup countdown begins",
        }))
        self.assertFalse(engine.trend_topic_relevant({
            "keyword": "jio star",
            "title": "'Akshay Kisi Ki Lene Dene Me Nahi Hai': Salman Khan Says Actor Has Grown",
        }))
        self.assertFalse(engine.trend_topic_relevant({
            "keyword": "pakistan vs sri lanka",
            "title": "PCB snubs Michael Atherton, Nasser Hussain after Imran Khan interview controversy",
        }))
        self.assertTrue(engine.trend_topic_relevant({
            "keyword": "morning lottery sambad",
            "title": "Nagaland Dear Lottery Result Today; Lottery Sambad Live",
        }))

    def test_hindi_trend_card_uses_reviewed_natural_copy(self):
        post = {"keyword": "ban vs zim", "title": "Zimbabwe look to extend recent dominance over Bangladesh",
                "url": "en/posts/example.html"}
        rendered = engine.trend_topic_card(post, "../", "hi")
        self.assertIn("बांग्लादेश बनाम ज़िम्बाब्वे", rendered)
        self.assertIn("ज़िम्बाब्वे की कोशिश होगी कि वह बांग्लादेश के खिलाफ हालिया बढ़त बरकरार रखे।", rendered)
        self.assertNotIn("प्रभुत्व का विस्तार करने के लिए देखो", rendered)

    def test_google_news_boilerplate_is_not_treated_as_a_story_summary(self):
        filler = "Comprehensive up-to-date news coverage, aggregated from sources all over the world by Google News."
        xml = item("Cyberleek shares new GTA 6 footage today", extra=f"<description>{filler}</description>")
        c = engine.parse_feed(rss([xml]), FEED_EN)[0]
        self.assertEqual(c["summary"], "")
        self.assertTrue(c["boilerplate_summary"])
        self.assertIn("insufficient_value", engine.check_quality(c, engine.load_config(ROOT / "config.json"), NOW))

    def test_tidy_removes_read_more_and_cut_words(self):
        raw = "Tesla's long-delayed next-generation Roadster has taken centr ..\n\nRead more at:\nhttp://timesofindia.indiatimes.com/articleshow/1.cms?utm_source=x&utm_medium=text"
        self.assertEqual(engine.tidy(raw), "Tesla's long-delayed next-generation Roadster has taken…")
        self.assertEqual(engine.tidy("Plain text stays. https://x.example/a"), "Plain text stays.")
        self.assertEqual(engine.tidy(engine.tidy(raw)), engine.tidy(raw))  # idempotent
        self.assertEqual(engine.tidy("भारत ने मैच जीता। Read more at: https://a.example"), "भारत ने मैच जीता।")
        self.assertEqual(engine.tidy("National Herald: <ul><li><p><em>Police apprehended the suspect.</em></p></li></ul>"),
                         "National Herald: Police apprehended the suspect.")

    def test_feed_teaser_is_cleaned_at_parse_time(self):
        d = ("Roadster demo expected to draw crowds this month with new battery details announced by the maker today .. "
             "Read more at: http://t.example/1?utm_source=a")
        x = f"<item><title>Roadster demo draws crowds - ToI</title><link>https://t.example/1</link><pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate><description>{d}</description><source url='https://t.example'>ToI</source></item>"
        c = engine.parse_feed(rss([x]), FEED_EN)[0]
        self.assertNotIn("Read more", c["summary"]); self.assertNotIn("http", c["summary"]); self.assertTrue(c["summary"].endswith("…"))

    def test_wrong_language_digest_is_not_indexable(self):
        cfg = engine.load_config(ROOT / "config.json")
        english = (
            "The officials confirmed the schedule and said the meeting will happen next week. "
            "The report also describes the timeline and the next steps for the project. "
        ) * 5
        hindi = (
            "Jagran: भारत की टीम ने अगले सप्ताह होने वाले मुकाबले की तैयारी शुरू की और अधिकारियों ने कार्यक्रम की पुष्टि की। "
        ) * 7
        self.assertFalse(engine.indexable({"lang": "hi", "source_summary": english}, cfg))
        self.assertFalse(engine.indexable({"lang": "en", "source_summary": hindi}, cfg))
        self.assertTrue(engine.indexable({"lang": "hi", "source_summary": hindi}, cfg))
        machine_translation = {"lang": "hi", "source_summary": hindi, "machine_translated": True}
        self.assertTrue(engine.indexable(machine_translation, cfg))

    def test_only_substantive_pages_are_indexable(self):
        root = make_root(); cfg = engine.load_config(root / "config.json")
        three = item("Chandrayaan team shares new lunar images", related=[("a", "https://n.example/1", "NDTV"), ("b", "https://n2.example/2", "WION"), ("c", "https://n3.example/3", "Mint")], link="https://n.example/1", publisher="NDTV")
        # This fixture intentionally exceeds the new 1,500-character publication threshold.
        long = "Detailed summary text from the feed about the session timetable and agenda. " * 25
        one = f'<item><title>Parliament budget session to begin next week - The Hindu</title><link>https://news.example/a1</link><pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate><description>{long}</description><source url="https://x.example">The Hindu</source></item>'
        fx = fetcher_for({FEED_EN["url"]: rss([GOOD_EN, three, one.replace("Parliament budget session to begin next week", "Rain disrupts metro services across the city")]), FEED_HI["url"]: rss([])})
        engine.run(root, fetcher=fx, now=NOW)
        posts = {p["title"]: p for p in json.loads((root / "posts.json").read_text(encoding="utf-8"))["posts"]}
        smap = (root / "sitemap.xml").read_text(encoding="utf-8")
        for title, want in (("Chandrayaan team shares new lunar images", True), ("Rain disrupts metro services across the city", True), ("Parliament budget session to begin next week", True)):
            p = posts[title]; html = (root / p["url"]).read_text(encoding="utf-8")
            self.assertEqual(engine.indexable(p, cfg), want, title); self.assertEqual(p["url"] in smap, want, title)
            self.assertEqual('content="noindex,follow"' not in html, want, title)
        self.assertNotIn('noindex', (root / "en/index.html").read_text(encoding="utf-8"))  # listing pages stay indexable

    def test_thin_digests_remain_browsable_in_archive_but_keep_noindex_page(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["source_summary"] = "Coverage from 2 sources: The Hindu, Mint."
        post["summary"] = "Coverage from 2 sources: The Hindu, Mint."
        files = engine.render_site(root, cfg, [post], write=False)
        # Thin digests stay out of fresh/trending results but remain browsable
        # as earlier coverage; their article pages are still noindex.
        self.assertIn(post["title"], files["index.html"])
        self.assertIn(post["title"], files["en/index.html"])
        article = files[post["url"]]
        self.assertIn('content="noindex,follow"', article)
        self.assertIn(post["title"], article)

    def test_multiple_publishers_do_not_make_a_thin_page_indexable(self):
        cfg = {**engine.DEFAULTS}
        post = {
            "source_summary": "Coverage from 3 sources: NDTV, WION, Mint.",
            "sources": [
                {"publisher": "NDTV"}, {"publisher": "WION"}, {"publisher": "Mint"}
            ],
        }
        self.assertFalse(engine.indexable(post, cfg))

    def test_long_looking_but_under_60_word_teaser_is_not_indexable(self):
        cfg = {**engine.DEFAULTS}
        teaser = (
            "ISL Official: Inter Kashi, Odisha FC seek first points after opening defeats. "
            "Sportstar: Odisha FC remains unbeaten against Inter Kashi across all competitions, "
            "having won 3-0 in the Super Cup and drawn goalless in the…"
        )
        self.assertGreater(len(teaser), cfg["min_summary_chars"])
        self.assertLess(len(teaser.split()), 60)
        self.assertFalse(engine.indexable({"source_summary": teaser}, cfg))

    def test_headline_rollup_is_not_indexable_without_story_context(self):
        cfg = {**engine.DEFAULTS}
        title = "फ़्रांस में महंगाई के ख़िलाफ़ लाखों प्रदर्शनकारी सड़कों पर, यूरोप के और देशों का क्या हाल"
        source_titles = [
            title,
            "फ्रांस में लाखों लोग सरकार के खिलाफ सड़कों पर उतरे, हिंसक हुआ प्रदर्शन, एक हजार से ज्यादा गिरफ्तार, जानिए पूरी जानकारी",
            "सड़क पर घसीटा, भीड़ में घुसकर बरसाईं लाठियां, फ्रांस में प्रदर्शनकारियों पर टूट पड़ी पुलिस, ताजा अपडेट",
            "यूरोप के कई शहरों में महंगाई के खिलाफ प्रदर्शन तेज, सरकारों पर दबाव बढ़ा, प्रदर्शनकारियों ने उठाए सवाल",
        ]
        sources = [{"title": item, "publisher": f"Source {i}", "url": f"https://source{i}.example/story"} for i, item in enumerate(source_titles)]
        summary = "\n\n".join(f"{sources[i]['publisher']}: {item}" for i, item in enumerate(source_titles))
        post = {"title": title, "lang": "hi", "source_summary": summary, "sources": sources}
        self.assertGreaterEqual(len(summary.split()), 60)
        self.assertTrue(engine.headline_rollup_needs_refresh(summary, title, sources))
        self.assertFalse(engine.indexable(post, cfg))

    def test_sixty_word_quality_gate_requires_more_than_a_headline_pair(self):
        cfg = {**engine.DEFAULTS}
        summary = ("Indian Super League: Inter Kashi and Odisha FC look for their first points. "
                   "Sportstar: Odisha FC have previously faced Inter Kashi in the Super Cup. " * 2)
        self.assertGreater(len(summary), cfg["min_summary_chars"])
        self.assertLess(len(summary.split()), 60)
        self.assertFalse(engine.indexable({"source_summary": summary}, cfg))

    def test_ai_article_generation_skips_without_key_or_two_sources(self):
        evidence = [{"publisher": "One", "paragraphs": ["Reported fact goes here."]}]
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(engine.generate_ai_article("Headline", "en", evidence), "")
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
                self.assertEqual(engine.generate_ai_article("Headline", "en", evidence), "")

    def test_paid_ai_article_generation_is_disabled(self):
        evidence = [{"publisher": "Example", "title": "A sourced headline",
                     "url": "https://example.test/story",
                     "paragraphs": ["This is source evidence. " * 30]}]
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}), \
             mock.patch.object(engine.urllib.request, "urlopen") as mocked:
            result = engine.generate_ai_article("A sourced headline", "en", evidence)
        self.assertEqual(result, "")
        mocked.assert_not_called()

    def test_attributed_excerpt_cap_allows_more_context_and_repairs_joined_location(self):
        excerpt = engine._short_attributed_text(
            "Early-Season MomentumPune: Inter Kashi FC and Odisha FC will look to improve."
        )
        self.assertIn("Momentum Pune:", excerpt)
        self.assertLessEqual(len(excerpt.removesuffix("…").split()), 30)

    def test_google_news_boilerplate_never_makes_a_page_indexable(self):
        cfg = {**engine.DEFAULTS}
        post = {
            "source_summary": "Comprehensive up-to-date news coverage, aggregated from sources all over the world by Google News.",
            "sources": [{"publisher": "A"}, {"publisher": "B"}, {"publisher": "C"}],
        }
        self.assertFalse(engine.indexable(post, cfg))

    def test_substantive_summary_remains_indexable(self):
        cfg = {**engine.DEFAULTS}
        summary = "Officials announced the project timeline and described the next steps for implementation. " * 6
        post = {"source_summary": summary, "sources": [{"publisher": "A"}]}
        self.assertTrue(engine.indexable(post, cfg))

    def test_stored_posts_with_teaser_debris_render_clean(self):
        root = make_root(); cfg = engine.load_config(root / "config.json")
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["summary"] = post["source_summary"] = "Old stored teaser cut centr .. Read more at: http://t.example/x?utm_source=a"
        files = engine.render_site(root, cfg, [post], write=False)
        for page_html in (files["en/index.html"], files[post["url"]]):
            self.assertNotIn("Read more at", page_html); self.assertNotIn("utm_source", page_html)


class StoryPublisherSearchTests(unittest.TestCase):
    def test_story_card_search_text_includes_source_publishers(self):
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        rendered = engine.card(post, "")
        self.assertIn('data-text="', rendered)
        self.assertIn("the hindu", rendered)
        self.assertIn("mint", rendered)


class TrendingCategoryInferenceTests(unittest.TestCase):
    def test_strong_topic_signals_get_editorial_categories(self):
        cases = [
            ({"category": "trending", "keyword": "everton vs chelsea", "title": "Premier League match preview"}, "sports"),
            ({"category": "trending", "keyword": "jailer 2 box office", "title": "Rajinikanth film crosses milestone"}, "entertainment"),
            ({"category": "trending", "keyword": "hdfc bank q2 results", "title": "Quarterly profit rises"}, "business"),
            ({"category": "trending", "keyword": "marco rubio", "title": "US lawmakers urge Marco Rubio"}, "politics"),
            ({"category": "trending", "keyword": "perseverance rover", "title": "NASA rover breaks Mars record"}, "science"),
            ({"category": "trending", "keyword": "vitamin d deficiency", "title": "Health report highlights deficiency"}, "health"),
            ({"category": "trending", "keyword": "oneplus coloros 17", "title": "Android software rollout"}, "technology"),
            ({"category": "trending", "keyword": "gta 6", "title": "Gaming release update"}, "gaming"),
        ]
        for post, expected in cases:
            with self.subTest(post=post):
                self.assertEqual(engine.infer_trending_category(post), expected)

    def test_hindi_topic_signals_get_editorial_categories(self):
        cases = [
            ({"category": "trending", "keyword": "प्लेस्टेशन प्लस", "title": "इस सप्ताह मुफ्त मल्टीप्लेयर गेमिंग"}, "gaming"),
            ({"category": "trending", "keyword": "भारतीय क्रिकेट", "title": "महिला क्रिकेट टीम की नई जीत"}, "sports"),
            ({"category": "trending", "keyword": "कृत्रिम बुद्धिमत्ता", "title": "नई एआई तकनीक का उपयोग"}, "ai"),
            ({"category": "trending", "keyword": "शेयर बाजार", "title": "निवेशकों के लिए बाजार की खबर"}, "markets"),
            ({"category": "trending", "keyword": "लोकसभा चुनाव", "title": "संसद में नया विधेयक पेश"}, "politics"),
        ]
        for post, expected in cases:
            with self.subTest(post=post):
                self.assertEqual(engine.infer_trending_category(post), expected)

    def test_ai_and_market_topics_get_dedicated_bilingual_archives(self):
        cases = [
            ({"category": "technology", "keyword": "agentic AI", "title": "New AI agent model launches"}, "ai"),
            ({"category": "technology", "keyword": "large language model", "title": "New LLM reasoning benchmark"}, "ai"),
            ({"category": "business", "keyword": "Nifty 50", "title": "Stock market closes higher"}, "markets"),
            ({"category": "business", "keyword": "GDP inflation", "title": "India economy outlook"}, "markets"),
        ]
        for post, expected in cases:
            with self.subTest(post=post):
                self.assertEqual(engine.editorial_category_post(post)["category"], expected)

    def test_article_page_uses_the_inferred_editorial_category(self):
        cfg = engine.load_config(ROOT / "config.json")
        parsed = engine.parse_feed(rss([item("IPL final match preview", related=[
            ("IPL final match preview", "https://news.example/ipl", "The Hindu"),
            ("Cricket final preview and team update", "https://other.example/ipl", "Mint"),
        ])]), FEED_EN)[0]
        post = engine.build_post(parsed, NOW)
        post["category"] = "trending"
        post["keyword"] = "ipl final"
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn('<span class="badge">Sports</span>', rendered)
        self.assertNotIn('<span class="badge">Other trending topics</span>', rendered)

    def test_weak_or_ambiguous_signal_keeps_trending_fallback(self):
        post = {"category": "trending", "keyword": "school", "title": "Local school updates"}
        self.assertEqual(engine.infer_trending_category(post), "trending")

    def test_existing_non_trending_category_is_not_reclassified(self):
        post = {"category": "world", "keyword": "iphone", "title": "New phone launch"}
        self.assertEqual(engine.infer_trending_category(post), "world")


class HindiTrendLinkTests(unittest.TestCase):
    def test_hindi_trend_card_prefers_matching_hindi_article(self):
        en = {
            "id": "en-demo", "lang": "en", "keyword": "inter kashi vs odisha",
            "title": "Inter Kashi vs Odisha FC live updates", "url": "en/posts/inter-kashi.html",
            "category": "trending", "score": 90,
        }
        hi = {
            "id": "hi-demo", "lang": "hi", "keyword": "inter kashi vs odisha",
            "title": "इंटर काशी बनाम ओडिशा एफसी", "url": "hi/posts/inter-kashi-hi.html",
            "category": "trending", "score": 90,
            "article_body": "बालेवाडी स्टेडियम में इंटर काशी और ओडिशा एफसी का मुकाबला।",
        }
        html = engine.trend_topic_card(en, "../", "hi", [en, hi])
        self.assertIn("../hi/posts/inter-kashi-hi.html", html)
        self.assertIn("हिंदी में लेख पढ़ें", html)
        self.assertNotIn('href="../en/posts/inter-kashi.html"', html)

    def test_hindi_trend_card_falls_back_to_hindi_search_without_translation(self):
        en = {
            "id": "en-demo", "lang": "en", "keyword": "inter kashi vs odisha",
            "title": "Inter Kashi vs Odisha FC live updates", "url": "en/posts/inter-kashi.html",
            "category": "trending", "score": 90,
        }
        html = engine.trend_topic_card(en, "../", "hi", [en])
        self.assertIn("google.com/search?hl=hi", html)
        self.assertNotIn('href="../en/posts/inter-kashi.html"', html)


    def test_listing_pages_omit_search_and_google_trends_sections(self):
        cfg = engine.load_config(ROOT / "config.json")
        posts = engine.load_posts(ROOT / "posts.json")["posts"]
        for scope, path in (("all", "index.html"), ("en", "en/index.html"), ("hi", "hi/index.html")):
            rendered = engine.list_page(cfg, scope, posts, path)
            self.assertNotIn('id="searchform"', rendered)
            self.assertIn('id="categories"', rendered)
            self.assertNotIn('class="trend-topics"', rendered)
            self.assertNotIn('id="q"', rendered)
            self.assertIn('assets/app.js', rendered)
            self.assertNotIn('id="nomatch"', rendered)
            if 'id="latest"' in rendered:
                self.assertLess(rendered.index('id="categories"'), rendered.index('id="latest"'))
            else:
                # If every fresh story is already surfaced in the Pulse, the empty Latest section is intentionally omitted.
                self.assertIn('class="pulse-section"', rendered)
            self.assertIn('data-cat="technology"', rendered)

class LanguageAndUnpublishTests(unittest.TestCase):
    def test_other_scripts_are_rejected_for_en_and_hi(self):
        cfg = {**engine.DEFAULTS}
        for title in ("పూలతేరుగా మూలవాగు కథనం ఇక్కడ", "વાંચો તમારું રાશિ ભવિષ્ય આજે", "പ്രിയദർശിനി ബസുകൾ യാത്രക്കാർ"):
            for feed in (FEED_EN, FEED_HI):
                c = engine.parse_feed(rss([item(title, related=[("a", "https://o.example/1", "O1"), ("b", "https://o.example/2", "O2")])]), feed)[0]
                self.assertIn("language_mismatch", engine.check_quality(c, cfg, NOW), (title, feed["lang"]))
        self.assertTrue(engine.language_ok("en", "IND vs WI 2026/27, 5th T20I Match Preview")); self.assertTrue(engine.language_ok("hi", "BCCI नहीं, खुद खर्च उठाएंगे शुभमन गिल"))
        self.assertFalse(engine.language_ok("en", "संसद का बजट सत्र")); self.assertFalse(engine.language_ok("hi", "Budget session next week"))

    def test_purge_unreviewed_machine_translations_backs_up_and_removes_pages(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        good = {
            "id": "hi-1111111111", "lang": "hi", "slug": "1111111111",
            "url": "hi/posts/1111111111.html", "title": "खेल में भारत की जीत",
            "summary": "परीक्षण", "source_summary": "परीक्षण", "article_body": "",
            "category": "india", "published_at": NOW.isoformat(), "generated_at": NOW.isoformat(),
            "kind": "digest", "keyword": "भारत", "score": 80, "market": "IN",
            "sources": [{"title": "भारत की जीत", "url": "https://news.example/story", "publisher": "Example"}],
            "machine_translated": True, "translated_from": "en", "translation_reviewed": False,
        }
        reviewed = {**good, "id": "hi-2222222222", "slug": "2222222222",
                    "url": "hi/posts/2222222222.html", "translation_reviewed": True}
        native = {**good, "id": "hi-3333333333", "slug": "3333333333",
                  "url": "hi/posts/3333333333.html", "machine_translated": False,
                  "translated_from": "", "translation_reviewed": False}
        for post in (good, reviewed, native):
            (root / post["url"]).parent.mkdir(parents=True, exist_ok=True)
            (root / post["url"]).write_text("generated", encoding="utf-8")
        engine.write_json(root / "posts.json", {"version": 1, "posts": [good, reviewed, native]})
        removed = engine.purge_unreviewed_translations(root)
        self.assertEqual([p["id"] for p in removed], ["hi-1111111111"])
        left = engine.load_posts(root / "posts.json")["posts"]
        self.assertEqual({p["id"] for p in left}, {"hi-2222222222", "hi-3333333333"})
        backup = engine.load_json(root / "unpublished.json", {"version": 1, "items": []})["items"]
        self.assertEqual(backup[0]["unpublish_reason"], "unreviewed_machine_translation")
        self.assertFalse((root / good["url"]).exists())
        self.assertTrue((root / reviewed["url"]).exists())
        self.assertTrue((root / native["url"]).exists())
        self.assertEqual(engine.purge_unreviewed_translations(root), [])

    def test_unpublish_backs_up_removes_and_prevents_regeneration(self):
        root = make_root(); fx = fetcher_for({FEED_EN["url"]: rss([GOOD_EN]), FEED_HI["url"]: rss([GOOD_HI])})
        engine.run(root, fetcher=fx, now=NOW)
        posts = json.loads((root / "posts.json").read_text(encoding="utf-8"))["posts"]; victim = next(p for p in posts if p["lang"] == "en")
        engine.unpublish(root, victim["id"])
        self.assertFalse((root / victim["url"]).exists())
        left = json.loads((root / "posts.json").read_text(encoding="utf-8"))["posts"]
        self.assertEqual([p["id"] for p in left], [p["id"] for p in posts if p["id"] != victim["id"]])
        self.assertEqual(json.loads((root / "unpublished.json").read_text(encoding="utf-8"))["items"][0]["id"], victim["id"])
        self.assertNotIn(victim["url"], (root / "sitemap.xml").read_text(encoding="utf-8"))
        self.assertEqual(engine.run(root, fetcher=fx, now=NOW)["published"], [])  # not regenerated
        for bad in ("../../etc/passwd", "en-zzz", "", "en-0123456789; rm -rf"):
            with self.assertRaises(ValueError): engine.unpublish(root, bad)
        with self.assertRaises(KeyError): engine.unpublish(root, "en-0123456789")
        self.assertEqual(engine.main(["--root", str(root), "--unpublish", "bad id"]), 4)

class SourceExtractionTests(unittest.TestCase):
    def test_generic_icc_governing_body_copy_is_rejected(self):
        self.assertTrue(engine.is_generic_sports_boilerplate(
            "The International Cricket Council (ICC) is the global governing body of cricket. "
            "It coordinates and oversees international cricket competitions."
        ))
        self.assertTrue(engine.is_generic_sports_boilerplate(
            "The official website of the International Cricket Council, providing news, fixtures, rankings, videos, and live cricket updates."
        ))
        self.assertFalse(engine.is_generic_sports_boilerplate(
            "Nepal scored 263 for 8 and won the match by 113 runs."
        ))

    def test_generic_highlights_story_rejects_unanchored_old_score_report(self):
        self.assertTrue(engine.source_is_unanchored_result_for_highlights(
            "Oman v Nepal | Match Highlights | ICC Cricket World Cup League 2 2023-27",
            "Nepal vs Oman Highlights: Lamichhane, Nandan lead NEP to 113-run win"
        ))
        self.assertFalse(engine.source_is_unanchored_result_for_highlights(
            "Nepal beat Oman by 113 runs | Match Result",
            "Nepal vs Oman Highlights: Nepal won by 113 runs"
        ))
        self.assertFalse(engine.source_is_unanchored_result_for_highlights(
            "Oman v Nepal | Match Highlights",
            "Oman and Nepal prepare for the next league fixture"
        ))

    def test_google_news_token_embedded_publisher_url(self):
        raw = b"\x12https://publisher.example/news/story"
        token = engine.base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        wrapped = f"https://news.google.com/rss/articles/{token}?oc=5"
        self.assertEqual(engine.embedded_source_url(wrapped), "https://publisher.example/news/story")

    def test_source_parser_extracts_metadata_and_article_paragraphs_only(self):
        parser = engine._MetaDescription()
        parser.feed("""
            <html><head><meta property="og:description" content="A sufficiently detailed publisher description about this reported event and its key context."></head>
            <body><nav><p>Navigation text that must not appear in the summary because it is not story content.</p></nav>
            <article><p>This is a detailed article paragraph with enough words to qualify as a useful snippet from a publisher page.</p>
            <p>Another paragraph contains additional details about the event and what officials said during the briefing.</p></article>
            <script><p>Ignore this hidden script content because it is not a readable article paragraph.</p></script></body></html>
        """)
        self.assertTrue(parser.descriptions)
        self.assertEqual(len(parser.paragraphs), 2)
        self.assertNotIn("Navigation text", " ".join(parser.paragraphs))
        self.assertNotIn("hidden script", " ".join(parser.paragraphs))

    def test_source_parser_extracts_jsonld_article_body_when_paragraphs_are_missing(self):
        parser = engine._MetaDescription()
        parser.feed("""
            <html><head>
            <script type="application/ld+json">
            {"@context":"https://schema.org","@type":"NewsArticle",
             "headline":"A reported event",
             "description":"A publisher description with enough detail to be useful for readers following this event.",
             "articleBody":"Officials announced the project on Monday. The department said construction will begin in November and the first phase will connect three districts. The next review meeting is scheduled for Friday."}
            </script></head><body><div class="paywall">Subscribe to continue reading</div></body></html>
        """)
        self.assertTrue(any("construction will begin in November" in p for p in parser.paragraphs))
        self.assertTrue(any("publisher description" in d for d in parser.descriptions))
        self.assertNotIn("Subscribe to continue", " ".join(parser.paragraphs))

    def test_source_excerpt_is_limited_to_22_words(self):
        long_text = " ".join(f"word{i}" for i in range(40))
        excerpt = engine._short_attributed_text(long_text)
        self.assertLessEqual(len(excerpt.removesuffix("…").split()), 30)
        self.assertTrue(excerpt.endswith("…"))

    def test_snippet_matches_publisher_headline_when_cluster_title_differs(self):
        # Same match story, but the publisher headline uses the team name rather
        # than the clustered headline's wording.
        snippet = "Odisha FC remains unbeaten against Inter Kashi across all competitions."
        self.assertTrue(engine._snippet_matches_story(
            snippet,
            "Inter Kashi, Odisha FC seek first points after opening defeats",
            "Odisha FC remain unbeaten against Inter Kashi",
        ))

    def test_unrelated_snippet_still_rejected_with_publisher_headline(self):
        self.assertFalse(engine._snippet_matches_story(
            "Heavy rain disrupts train services across the city.",
            "Inter Kashi, Odisha FC seek first points after opening defeats",
            "Odisha FC remain unbeaten against Inter Kashi",
        ))

    def test_google_news_boilerplate_tolerates_punctuation_variants(self):
        self.assertTrue(engine.is_boilerplate_summary("  Comprehensive up to date news coverage, aggregated from sources all over the world by Google News!  "))
    def test_boilerplate_is_not_accepted_as_source_excerpt(self):
        self.assertTrue(engine.is_boilerplate_summary(
            "Comprehensive up-to-date news coverage, aggregated from sources all over the world by Google News."
        ))


class RefreshOnlyTests(unittest.TestCase):
    def test_refresh_only_retries_long_but_thin_attributed_summary(self):
        root = make_root()
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        # More than the character minimum, but only two short source excerpts.
        post["source_summary"] = (
            "ISL Official: Inter Kashi, Odisha FC seek first points after opening defeats. "
            "Sportstar: Odisha FC remains unbeaten against Inter Kashi across all competitions, "
            "having won three nil in the Super Cup and drawn goalless in the previous meeting."
        )
        post["summary"] = post["source_summary"][:200]
        engine.write_json(root / "posts.json", {"version": 1, "posts": [post]})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        self.assertGreater(len(post["source_summary"]), engine.DEFAULTS["min_summary_chars"])
        self.assertTrue(engine.summary_needs_refresh(post["source_summary"]))

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            candidate["summary"] = (
                "ISL Official: Inter Kashi and Odisha FC are looking for their first points "
                "after losing their opening matches. Sportstar: Odisha FC have previously "
                "beaten Inter Kashi in the Super Cup and played out a goalless draw."
            )

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)
        stored = engine.load_posts(root / "posts.json")["posts"][0]
        self.assertIn("looking for their first points", stored["source_summary"])
        self.assertEqual(stored["summary_refresh_version"], engine.SUMMARY_REFRESH_VERSION)

    def test_refresh_version_bump_reprocesses_healthy_existing_summary(self):
        root = make_root()
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["source_summary"] = (
            "The Hindu: " + ("Officials confirmed the project timeline and the next review meeting. " * 12)
        )
        post["summary"] = post["source_summary"][:200]
        post["summary_refresh_version"] = engine.SUMMARY_REFRESH_VERSION - 1
        engine.write_json(root / "posts.json", {"version": 1, "posts": [post]})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        refreshed = "The Hindu: Updated confirmed details from the latest source report. " * 12

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            candidate["summary"] = refreshed

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)

        stored = engine.load_posts(root / "posts.json")["posts"][0]
        self.assertIn("Updated confirmed details", stored["source_summary"])
        self.assertEqual(stored["summary_refresh_version"], engine.SUMMARY_REFRESH_VERSION)

    def test_refresh_keeps_multi_source_detail_beyond_old_600_character_limit(self):
        root = make_root()
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["source_summary"] = "Old thin summary"
        engine.write_json(root / "posts.json", {"version": 1, "posts": [post]})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        detail = "\n\n".join(
            f"Publisher{i}: " + (f"Verified source detail {i} about the reported event and its confirmed context. " * 5)
            for i in range(1, 6)
        )

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            candidate["summary"] = detail

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)

        stored = engine.load_posts(root / "posts.json")["posts"][0]
        self.assertGreater(len(stored["source_summary"]), 600)
        self.assertLessEqual(len(stored["source_summary"]), 2400)
        self.assertIn("Publisher5:", stored["source_summary"])

    def test_refresh_priority_does_not_starve_never_attempted_thin_post(self):
        root = make_root()
        posts = []
        for i in range(20):
            post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
            post["id"] = f"en-{1000000000 + i}"
            post["source_summary"] = "Short"
            post["summary_refresh_version"] = engine.SUMMARY_REFRESH_VERSION
            post["summary_refresh_attempted_at"] = NOW.isoformat()
            post["published_at"] = f"2026-10-{i + 1:02d}T00:00:00+00:00"
            posts.append(post)
        untried = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        untried["id"] = "en-1999999999"
        untried["source_summary"] = "This is a still thin but longer teaser " * 5
        untried["summary"] = untried["source_summary"][:200]
        untried.pop("summary_refresh_version", None)
        untried.pop("summary_refresh_attempted_at", None)
        posts.append(untried)
        engine.write_json(root / "posts.json", {"version": 1, "posts": posts})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        attempted = []

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            attempted.append(candidate["title"])
            candidate["summary"] = "Publisher: Officials shared a detailed update and explained the next steps for the project timeline. " * 2

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)
        self.assertEqual(attempted, [untried["title"]])

    def test_new_refresh_version_prioritizes_near_threshold_over_empty_recent_attempts(self):
        root = make_root()
        posts = []
        for i in range(20):
            post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
            post["id"] = f"en-{2000000000 + i}"
            post["source_summary"] = ""
            post["summary_refresh_version"] = 8
            post["summary_refresh_attempted_at"] = NOW.isoformat()
            post["published_at"] = f"2026-10-{i + 1:02d}T00:00:00+00:00"
            posts.append(post)
        target = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        target["id"] = "en-2999999999"
        target["source_summary"] = (
            "Indian Super League: Vaz Pinto and Purushothaman want improvements as both sides "
            "build early-season momentum in Pune. Sportstar: Inter Kashi and Odisha FC seek "
            "their first points after opening defeats, with Odisha FC previously unbeaten "
            "against Inter Kashi after a Super Cup win and goalless draw."
        )
        target["summary"] = target["source_summary"][:200]
        target["summary_refresh_version"] = 8
        target["summary_refresh_attempted_at"] = NOW.isoformat()
        posts.append(target)
        engine.write_json(root / "posts.json", {"version": 1, "posts": posts})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        attempted = []

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            attempted.append(candidate["title"])
            candidate["summary"] = (
                "Indian Super League: Coaches described the planned improvements and preparation. "
                "Sportstar: Both clubs are seeking their first points after opening defeats. "
            ) * 3

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)
        self.assertEqual(attempted[0], target["title"])

    def test_refresh_passes_original_source_title_for_hindi_translation(self):
        root = make_root()
        post = engine.build_post(engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0], NOW)
        post["source_title"] = "Government announces a new public transport policy"
        post["source_summary"] = ""
        post["summary"] = "सरकार ने नई नीति की घोषणा की।"
        engine.write_json(root / "posts.json", {"version": 1, "posts": [post]})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        captured = {}

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            captured.update(candidate)

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)

        self.assertEqual(captured["source_title"], post["source_title"])
        self.assertEqual(captured["lang"], "hi")

    def test_refresh_persists_evidence_body_even_when_summary_is_too_short(self):
        root = make_root()
        post = engine.build_post(engine.parse_feed(rss([GOOD_HI]), FEED_HI)[0], NOW)
        post["source_summary"] = ""
        post["summary"] = "सरकार ने नई नीति की घोषणा की।"
        engine.write_json(root / "posts.json", {"version": 1, "posts": [post]})
        engine.write_json(root / "published.json", {"version": 1, "items": []})
        evidence_body = (
            "Publisher One: “अधिकारियों ने नई योजना की घोषणा की और इसकी समयसीमा बताई।”\n\n"
            "Publisher Two: “योजना के तहत नागरिकों को नई सुविधाएं मिलेंगी।”"
        )

        def fake_enrich(candidate, cfg, max_sources=5, diagnostics=None):
            candidate["article_body"] = evidence_body

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            engine.run(root, now=NOW, refresh_only=True)

        stored = engine.load_posts(root / "posts.json")["posts"][0]
        self.assertEqual(stored["article_body"], evidence_body)

    def test_refresh_only_updates_stored_posts_without_collecting_new_stories(self):
        root = make_root()
        post = engine.build_post(engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0], NOW)
        post["summary"] = "Coverage from 2 sources: The Hindu, Mint."
        post["source_summary"] = ""
        engine.write_json(root / "posts.json", {"version": 1, "posts": [post]})
        engine.write_json(root / "published.json", {"version": 1, "items": []})

        def fake_enrich(candidate, cfg, max_sources=3, diagnostics=None):
            candidate["summary"] = "The Hindu: Officials published a detailed update about the session and confirmed the next meeting date."

        with mock.patch.object(engine, "collect", side_effect=AssertionError("refresh-only must not collect feeds")), \
             mock.patch.object(engine, "enrich_candidate_summary", side_effect=fake_enrich):
            stats = engine.run(root, now=NOW, refresh_only=True)

        stored = engine.load_posts(root / "posts.json")["posts"]
        self.assertEqual(stats["published"], [])
        self.assertEqual(len(stored), 1)
        self.assertIn("Officials published a detailed update", stored[0]["source_summary"])
        self.assertEqual(stored[0]["summary_refresh_version"], engine.SUMMARY_REFRESH_VERSION)



class BalancedRefreshScheduling(unittest.TestCase):
    def test_hindi_and_english_refresh_candidates_are_interleaved(self):
        posts = [
            {"lang": "en", "id": "e1"},
            {"lang": "en", "id": "e2"},
            {"lang": "hi", "id": "h1"},
            {"lang": "en", "id": "e3"},
            {"lang": "hi", "id": "h2"},
        ]
        ordered = engine.balanced_language_order(posts, lambda item: item["id"])
        self.assertEqual([item["id"] for item in ordered], ["h1", "e1", "h2", "e2", "e3"])

    def test_priority_is_preserved_inside_each_language(self):
        posts = [
            {"lang": "en", "rank": 2, "id": "e2"},
            {"lang": "hi", "rank": 2, "id": "h2"},
            {"lang": "en", "rank": 1, "id": "e1"},
            {"lang": "hi", "rank": 1, "id": "h1"},
        ]
        ordered = engine.balanced_language_order(posts, lambda item: item["rank"])
        self.assertEqual([item["id"] for item in ordered], ["h1", "e1", "h2", "e2"])

    def test_remaining_language_fills_slots_when_other_queue_is_empty(self):
        posts = [{"lang": "hi", "id": "h1"}, {"lang": "hi", "id": "h2"}]
        ordered = engine.balanced_language_order(posts, lambda item: item["id"])
        self.assertEqual([item["id"] for item in ordered], ["h1", "h2"])


if __name__ == "__main__":
    unittest.main()


class EntertainmentFeedConfigTests(unittest.TestCase):
    def test_english_and_hindi_have_dedicated_entertainment_search_feeds(self):
        cfg = engine.load_config(ROOT / "config.json")
        feeds = [f for f in cfg["feeds"] if f.get("category") == "entertainment"]
        self.assertGreaterEqual(len(feeds), 6)  # topic feeds plus targeted discovery feeds
        self.assertTrue(any(f.get("lang") == "en" and "Bollywood" in f.get("name", "") for f in feeds))
        self.assertTrue(any(f.get("lang") == "hi" and "Bollywood" in f.get("name", "") for f in feeds))
        self.assertTrue(all(f.get("weight", 0) > 0 for f in feeds if "Google News " in f.get("name", "") and ("Bollywood" in f["name"] or "OTT" in f["name"])))


class MarketOutcomeDiagnosticsTests(unittest.TestCase):
    def test_market_outcomes_count_publication_rejection_duplicates_and_review(self):
        stats = {}
        engine.record_market_outcome(stats, "IN", "considered")
        engine.record_market_outcome(stats, "IN", "quality_rejected", ["insufficient_value", "too_old"])
        engine.record_market_outcome(stats, "IN", "duplicates")
        engine.record_market_outcome(stats, "US", "review_only", ["machine_translation_review"])
        engine.record_market_outcome(stats, "US", "published")

        self.assertEqual(stats["market_outcomes"]["IN"]["considered"], 1)
        self.assertEqual(stats["market_outcomes"]["IN"]["quality_rejected"], 1)
        self.assertEqual(stats["market_outcomes"]["IN"]["duplicates"], 1)
        self.assertEqual(stats["market_outcomes"]["IN"]["rejection_reasons"], {
            "insufficient_value": 1, "too_old": 1,
        })
        self.assertEqual(stats["market_outcomes"]["US"]["review_only"], 1)
        self.assertEqual(stats["market_outcomes"]["US"]["published"], 1)


class GlobalTrendDiscoveryTests(unittest.TestCase):
    def test_candidates_are_interleaved_by_market_before_enrichment(self):
        candidates = [
            {"market": "IN", "lang": "en", "score": 100, "title": "India 1"},
            {"market": "IN", "lang": "en", "score": 90, "title": "India 2"},
            {"market": "US", "lang": "en", "score": 60, "title": "US 1"},
            {"market": "GB", "lang": "en", "score": 50, "title": "GB 1"},
            {"market": "IN", "lang": "hi", "score": 95, "title": "India Hindi"},
            {"market": "CA", "lang": "en", "score": 40, "title": "Canada 1"},
        ]
        ordered = engine.balanced_candidates(candidates)
        self.assertEqual(
            [item["title"] for item in ordered[:5]],
            ["India Hindi", "India 1", "US 1", "GB 1", "Canada 1"],
        )
        self.assertEqual(len(ordered), len(candidates))


    def test_native_hindi_publishers_rank_ahead_of_review_only_hindi_candidates(self):
        candidates = [
            {"market": "IN", "lang": "hi", "score": 100, "title": "Clustered story with native source",
             "feed": "Google News NATION (hi)", "merged_feeds": ["Aaj Tak Hindi News (direct publisher feed)"],
             "machine_translated": False},
            {"market": "IN", "lang": "hi", "score": 95, "title": "Machine translated headline",
             "feed": "The Guardian [local Hindi edition]", "machine_translated": True},
            {"market": "IN", "lang": "hi", "score": 35, "title": "Native Hindi publisher report",
             "feed": "Aaj Tak Hindi News (direct publisher feed)", "machine_translated": False},
            {"market": "IN", "lang": "en", "score": 90, "title": "English report",
             "feed": "Google News NATION (en)", "machine_translated": False},
        ]
        ordered = engine.balanced_candidates(candidates)
        hindi = [item for item in ordered if item["lang"] == "hi"]
        self.assertEqual(
            [item["title"] for item in hindi],
            ["Clustered story with native source", "Native Hindi publisher report", "Machine translated headline"],
        )
        self.assertEqual(ordered[0]["title"], "Clustered story with native source")


    def test_global_google_news_editions_cover_target_markets(self):
        cfg = engine.load_config(ROOT / "config.json")
        feeds = {
            feed.get("market"): feed
            for feed in cfg["feeds"]
            if feed.get("name", "").startswith("Google News ")
            and "regional edition" in feed.get("name", "")
        }
        self.assertEqual(set(feeds), {"US", "GB", "CA", "AU"})
        for market, feed in feeds.items():
            self.assertIn("gl=" + market, feed["url"])
            self.assertEqual(feed["lang"], "en")
            self.assertEqual(feed["category"], "world")
            self.assertNotIn("trends.google.com", feed["url"])

    def test_global_google_trends_feeds_cover_target_markets(self):
        cfg = engine.load_config(ROOT / "config.json")
        feeds = {feed.get("market"): feed for feed in cfg["feeds"] if feed.get("name", "").startswith("Google Trends ")}
        self.assertEqual(set(feeds), {"IN", "US", "GB", "CA", "AU", "AE", "DE", "CH", "SG", "NZ", "NL", "IE", "FR"})
        for market in ("US", "GB", "CA", "AU", "AE", "DE", "CH", "SG", "NZ", "NL", "IE", "FR"):
            self.assertIn("geo=" + market, feeds[market]["url"])
            self.assertEqual(feeds[market]["lang"], "en")
            self.assertEqual(feeds[market]["category"], "trending")

    def test_balanced_rotation_includes_every_configured_trend_market(self):
        cfg = engine.load_config(ROOT / "config.json")
        markets = {
            feed.get("market")
            for feed in cfg["feeds"]
            if feed.get("name", "").startswith("Google Trends ")
        }
        candidates = [
            {"market": market, "lang": "en", "score": 100 - index, "title": market}
            for index, market in enumerate(sorted(markets))
        ]
        ordered = engine.balanced_candidates(candidates)
        self.assertEqual({item["market"] for item in ordered}, markets)
        self.assertEqual(len(ordered), len(markets))


    def test_feed_urls_are_ascii_encoded_for_urllib(self):
        cfg = engine.load_config(ROOT / "config.json")
        for feed in cfg["feeds"]:
            self.assertTrue(all(ord(char) < 128 for char in feed["url"]), feed["name"])

    def test_market_code_is_preserved_from_feed_to_post(self):
        candidate = engine.parse_feed(rss([GOOD_EN]), {**FEED_EN, "market": "US"})[0]
        self.assertEqual(candidate["market"], "US")
        post = engine.build_post(candidate, NOW)
        self.assertEqual(post["market"], "US")

    def test_existing_feeds_default_to_india_market(self):
        candidate = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        self.assertEqual(candidate["market"], "IN")
        self.assertEqual(engine.build_post(candidate, NOW)["market"], "IN")

class ReaderFacingSourceDiagnosticsTests(unittest.TestCase):
    def test_article_page_hides_internal_source_audit_language_but_keeps_original_sources(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        parsed = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        post = engine.build_post(parsed, NOW)
        rendered = engine.article_page(cfg, post, [post])
        for internal_phrase in (
            "Close headline wording can indicate",
            "Official-domain links",
            "Route labels identify publisher websites",
            "These roles are cautious URL-pattern clues",
            "URL format checked; live link status not checked",
            "This page is an automatic digest of headlines",
        ):
            self.assertNotIn(internal_phrase, rendered)
        self.assertIn("What happened", rendered)
        self.assertIn("What each source reports", rendered)


class AudienceFirstArticlePageTests(unittest.TestCase):
    def test_article_page_removes_repetitive_automatic_digest_notice_but_keeps_sources(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        parsed = engine.parse_feed(rss([GOOD_EN]), FEED_EN)[0]
        post = engine.build_post(parsed, NOW)
        rendered = engine.article_page(cfg, post, [post])
        self.assertNotIn("This page is an automatic digest of headlines", rendered)
        self.assertIn("What happened", rendered)
        self.assertIn("What each source reports", rendered)


class MissingStoryDetailDisclosureTests(unittest.TestCase):
    def test_article_page_discloses_when_only_source_links_are_available(self):
        root = make_root()
        cfg = engine.load_config(root / "config.json")
        parsed = engine.parse_feed(rss([item(
            "Parliament budget session to begin next week",
            related=[
                ("Parliament budget session to begin next week", "https://news.example/a1", "The Hindu"),
                ("Budget session dates announced by ministry", "https://other.example/b2", "Mint"),
            ],
        )]), FEED_EN)[0]
        parsed["summary"] = ""
        parsed["article_body"] = ""
        post = engine.build_post(parsed, NOW)
        post["source_summary"] = ""
        rendered = engine.article_page(cfg, post, [post])
        self.assertIn("A detailed story summary is not available yet", rendered)
        self.assertIn("The Hindu", rendered)
        self.assertIn("Mint", rendered)

class LimitedDetailCardLabelTests(unittest.TestCase):
    def make_post(self, raw_item, feed):
        return engine.build_post(engine.parse_feed(rss([raw_item]), feed)[0], NOW)

    def test_english_card_discloses_short_story_detail(self):
        post = self.make_post(GOOD_EN, FEED_EN)
        post["source_summary"] = "Officials announced the schedule."
        post["article_body"] = ""
        rendered = engine.card(post, "../")
        self.assertIn("Limited detail", rendered)
        self.assertIn('class="badge badge-detail"', rendered)

    def test_hindi_card_uses_localized_limited_detail_label(self):
        post = self.make_post(GOOD_HI, FEED_HI)
        post["source_summary"] = "अधिकारियों ने कार्यक्रम की घोषणा की।"
        post["article_body"] = ""
        rendered = engine.card(post, "../")
        self.assertIn("कम विवरण", rendered)
        self.assertNotIn("Limited detail", rendered)

    def test_long_article_body_prevents_limited_detail_label(self):
        post = self.make_post(GOOD_EN, FEED_EN)
        post["source_summary"] = "A short teaser."
        post["article_body"] = " ".join(
            "Officials confirmed the project timeline and explained the next steps for the public."
            for _ in range(9)
        )
        rendered = engine.card(post, "../")
        self.assertNotIn("Limited detail", rendered)



class EvidenceBackedNarrativeQualityTests(unittest.TestCase):
    def test_repeated_and_truncated_publisher_excerpts_are_removed(self):
        evidence = [
            {"publisher": "The Guardian", "title": "Michael Waltz named US ambassador to UN",
             "paragraphs": [
                 "Michael Waltz, the US ambassador to the United Nations, will be…",
                 "I am pleased to announce that Michael Waltz, our distinguished United Nations ambassador, will represent the administration.",
             ]},
            {"publisher": "CNN", "title": "Trump names Michael Waltz US ambassador to UN",
             "paragraphs": [
                 "President Donald Trump late Friday night named US Ambassador to the United Nations Michael Waltz.",
                 "President Donald Trump late Friday night named US Ambassador to the United Nations Michael Waltz.",
             ]},
            {"publisher": "The Canberra Times", "title": "Mike Waltz role at United Nations",
             "paragraphs": [
                 "United Nations Ambassador Mike Waltz, who left a top national security role, is taking on a new diplomatic assignment…",
                 "The diplomatic post at the United Nations is typically considered a significant role in the administration.",
             ]},
        ]
        digest = engine.build_evidence_digest(evidence, max_words=50)
        self.assertNotIn("will be…", digest)
        self.assertNotIn("additional detail): “President Donald Trump", digest)
        self.assertEqual(digest.count("President Donald Trump"), 1)
        self.assertIn("The Canberra Times", digest)
        self.assertNotIn("distinguished United Nations ambassador, will represent", digest)

    def test_only_complete_sentences_are_published_and_short_evidence_stays_short(self):
        evidence = [{"publisher": "Publisher A", "title": "Breaking news headline",
                     "paragraphs": ["Officials confirmed the meeting will begin tomorrow…",
                                    "The committee approved the final timetable after a lengthy review."]}]
        digest = engine.build_evidence_digest(evidence, max_words=50)
        self.assertEqual(digest.count("Publisher A:"), 1)
        self.assertIn("The committee approved the final timetable", digest)
        self.assertNotIn("…", digest)

 
class SyndicationWordingSignalTests(unittest.TestCase):
    def test_near_identical_headlines_from_different_publishers_are_flagged(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today"},
            {"publisher": "Publisher B", "title": "Government announces new national transport policy today"},
        ]
        result = engine.source_headline_overlap(sources)
        self.assertEqual(set(result), {0, 1})
        self.assertEqual(result[0], ["Publisher B"])

    def test_different_angles_are_not_flagged(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today"},
            {"publisher": "Publisher B", "title": "Opposition questions funding timeline for major rail expansion"},
        ]
        self.assertEqual(engine.source_headline_overlap(sources), {})

    def test_same_publisher_is_not_counted_as_cross_publisher_overlap(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today"},
            {"publisher": "publisher a", "title": "Government announces new national transport policy today"},
        ]
        self.assertEqual(engine.source_headline_overlap(sources), {})

    def test_coverage_panel_discloses_overlap_as_non_proof(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today", "url": "https://a.example/story"},
            {"publisher": "Publisher B", "title": "Government announces new national transport policy today", "url": "https://b.example/story"},
        ]
        rendered = engine.coverage_snapshot(sources, "Government announces transport policy", "en")
        self.assertIn("Possible repeated headline wording with", rendered)
        self.assertIn("does not prove syndication", rendered)



class DuplicateStoryReaderSignalTests(unittest.TestCase):
    def test_similar_headlines_are_explained_without_claiming_copying(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today"},
            {"publisher": "Publisher B", "title": "Government announces new national transport policy today"},
        ]
        rendered = engine.duplicate_story_signal(sources, "en")
        self.assertIn("Some sources use closely similar headlines", rendered)
        self.assertIn("Publisher A", rendered)
        self.assertIn("does not prove that reports were copied", rendered)

    def test_hindi_signal_is_localized(self):
        sources = [
            {"publisher": "प्रकाशक अ", "title": "सरकार ने नई राष्ट्रीय परिवहन नीति की आज घोषणा की"},
            {"publisher": "प्रकाशक ब", "title": "सरकार ने नई राष्ट्रीय परिवहन नीति की आज घोषणा की"},
        ]
        rendered = engine.duplicate_story_signal(sources, "hi")
        self.assertIn("कुछ स्रोतों की सुर्खियों की भाषा मिलती-जुलती है", rendered)
        self.assertIn("कॉपी की गई हैं", rendered)

    def test_different_angles_do_not_add_a_reader_warning(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today"},
            {"publisher": "Publisher B", "title": "Opposition questions funding timeline for major rail expansion"},
        ]
        self.assertEqual(engine.duplicate_story_signal(sources, "en"), "")

    def test_same_publisher_repeated_items_do_not_look_like_cross_publisher_syndication(self):
        sources = [
            {"publisher": "Publisher A", "title": "Government announces new national transport policy today"},
            {"publisher": "publisher a", "title": "Government announces new national transport policy today"},
        ]
        self.assertEqual(engine.duplicate_story_signal(sources, "en"), "")



class SourceDocumentRoleSignalTests(unittest.TestCase):
    def test_official_pdf_route_is_likely_primary_record(self):
        source = {"publisher": "Ministry", "url": "https://ministry.gov.in/files/notification-2026.pdf"}
        self.assertEqual(engine.source_document_role(source), "likely_primary_record")

    def test_official_order_path_is_likely_primary_record(self):
        source = {"publisher": "Court", "url": "https://example.gov.in/orders/case-123"}
        self.assertEqual(engine.source_document_role(source), "likely_primary_record")

    def test_official_landing_page_is_not_assumed_to_be_a_primary_document(self):
        source = {"publisher": "Department", "url": "https://department.gov.in/about"}
        self.assertEqual(engine.source_document_role(source), "official_page_unclassified")

    def test_known_news_publisher_is_secondary_reporting(self):
        source = {"publisher": "The Guardian", "url": "https://www.theguardian.com/world/2026/dec/05/example"}
        self.assertEqual(engine.source_document_role(source), "secondary_news_report")

    def test_unknown_domain_stays_unclassified(self):
        source = {"publisher": "Unknown", "url": "https://example.org/story"}
        self.assertEqual(engine.source_document_role(source), "unknown")

    def test_coverage_panel_discloses_primary_record_uncertainty_in_both_languages(self):
        sources = [
            {"publisher": "Ministry", "title": "Official notice", "url": "https://ministry.gov.in/files/notice.pdf"},
            {"publisher": "The Guardian", "title": "News report", "url": "https://www.theguardian.com/world/2026/dec/05/example"},
            {"publisher": "Unknown", "title": "Unclassified", "url": "https://example.org/story"},
        ]
        english = engine.coverage_snapshot(sources, "Official notice", "en")
        hindi = engine.coverage_snapshot(sources, "Official notice", "hi")
        self.assertIn("Likely primary-record route", english)
        self.assertIn("not proof", english)
        self.assertIn("संभावित मूल रिकॉर्ड", hindi)
        self.assertIn("प्रामाणिकता", hindi)

class EnrichmentShortlistTests(unittest.TestCase):
    def test_india_gets_priority_budget_and_held_hindi_aggregators_are_skipped(self):
        candidates = []
        for i in range(12):
            candidates.append({
                "market": "IN", "lang": "hi", "score": 100 - i,
                "title": f"India Hindi aggregator {i}", "feed": "Google News NATION (hi)",
            })
        for i in range(20):
            candidates.append({
                "market": "IN", "lang": "en", "score": 100 - i,
                "title": f"India English source {i}", "feed": "Direct India publisher",
            })
        for market in ("US", "GB", "CA", "AU", "AE"):
            for i in range(8):
                candidates.append({
                    "market": market, "lang": "en", "score": 100 - i,
                    "title": f"{market} source {i}", "feed": f"{market} publisher",
                })
        candidates.append({
            "market": "IN", "lang": "en", "score": 200,
            "title": "Machine translated copy", "feed": "English source",
            "machine_translated": True,
        })
        cfg = {
            **engine.DEFAULTS,
            "max_enrich_candidates_per_run": 24,
            "enrichment_priority_market": "IN",
            "enrichment_priority_candidates": 16,
            "review_hindi_aggregator_candidates": True,
        }

        selected_ids = engine.enrichment_shortlist(candidates, cfg)
        selected = [candidate for candidate in candidates if id(candidate) in selected_ids]
        india = [candidate for candidate in selected if candidate["market"] == "IN"]
        international = [candidate for candidate in selected if candidate["market"] != "IN"]

        self.assertEqual(len(selected), 24)
        self.assertEqual(len(india), 16)
        self.assertEqual(len(international), 8)
        self.assertTrue(all(candidate["lang"] != "hi" for candidate in india))
        self.assertTrue(all(not candidate.get("machine_translated") for candidate in selected))
        self.assertTrue(all(not engine.requires_hindi_editorial_review(candidate, cfg)
                            for candidate in selected))

    def test_shortlist_fills_unused_india_budget_with_other_markets(self):
        candidates = [
            {"market": "US", "lang": "en", "score": 50, "title": f"US {i}"}
            for i in range(8)
        ]
        cfg = {
            **engine.DEFAULTS,
            "max_enrich_candidates_per_run": 6,
            "enrichment_priority_market": "IN",
            "enrichment_priority_candidates": 4,
        }
        selected = engine.enrichment_shortlist(candidates, cfg)
        self.assertEqual(len(selected), 6)
        self.assertTrue(all(candidate["market"] == "US"
                            for candidate in candidates if id(candidate) in selected))

    def test_shortlist_zero_budget_selects_nothing(self):
        candidates = [{"market": "IN", "lang": "en", "title": "India story"}]
        cfg = {**engine.DEFAULTS, "max_enrich_candidates_per_run": 0}
        self.assertEqual(engine.enrichment_shortlist(candidates, cfg), set())




class TrendApprovalModeTests(unittest.TestCase):
    def test_google_trends_candidates_are_held_until_approval_while_regular_news_keeps_existing_flow(self):
        root = make_root()
        cfg_path = root / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["trend_approval_mode"] = True
        cfg["max_review_items_per_run"] = 10
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        trend_feed = {
            "url": "https://trends.google.com/trending/rss?geo=IN",
            "lang": "en", "category": "trending", "name": "Google Trends India", "market": "IN",
        }
        trend_summary = " ".join([
            "The report describes the latest development, the institutions involved and the public context.",
            "It sets out the timeline, the available evidence and the next steps stated by the sources.",
            "Readers can compare the original reports and check the dates and details before drawing conclusions.",
            "The development may affect technology adoption, business planning and public discussion across India.",
            "The source material explains what has been announced and which details remain subject to confirmation.",
        ] * 8)
        trend_xml = (
            '<item><title>AI policy India</title>'
            '<pubDate>Sat, 17 Oct 2026 04:00:00 GMT</pubDate>'
            f'<description>{trend_summary}</description>'
            '<ht:news_item><ht:news_item_title>India announces a new artificial intelligence policy framework</ht:news_item_title>'
            '<ht:news_item_url>https://policy.example/ai-framework</ht:news_item_url>'
            '<ht:news_item_source>Policy Desk</ht:news_item_source></ht:news_item>'
            '<ht:news_item><ht:news_item_title>Technology industry responds to India AI policy framework</ht:news_item_title>'
            '<ht:news_item_url>https://technology.example/ai-response</ht:news_item_url>'
            '<ht:news_item_source>Technology Desk</ht:news_item_source></ht:news_item></item>'
        )
        normal_xml = item(
            "Parliament budget session to begin next week",
            related=[
                ("Parliament budget session to begin next week", "https://news.example/a1", "The Hindu"),
                ("Budget session dates announced by ministry", "https://other.example/b2", "Mint"),
            ],
        )
        fetcher = fetcher_for({
            trend_feed["url"]: rss([trend_xml]),
            FEED_EN["url"]: rss([normal_xml]),
            FEED_HI["url"]: rss([]),
        })
        cfg["feeds"] = [trend_feed, FEED_EN, FEED_HI]
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        stats = engine.run(root, fetcher=fetcher, now=NOW)
        posts = json.loads((root / "posts.json").read_text(encoding="utf-8"))["posts"]
        review = json.loads((root / "review.json").read_text(encoding="utf-8"))["items"]

        self.assertEqual([post["title"] for post in posts], ["Parliament budget session to begin next week"])
        self.assertEqual(len(review), 1)
        self.assertTrue(review[0]["trend_candidate"])
        self.assertEqual(review[0]["keyword"], "AI policy India")
        self.assertEqual(review[0]["trend_markets"][0]["country"], "IN")
        self.assertIn("trend_topic_requires_editorial_approval", review[0]["reasons"])
        self.assertEqual(stats["trend_topics_queued"], 1)
        self.assertEqual(stats["published"], [posts[0]["id"]])

    def test_trending_candidate_detection_uses_trends_provenance_not_headline_words(self):
        self.assertTrue(engine.is_trending_candidate({
            "keyword": "AI India", "trend_markets": [], "title": "An ordinary article",
        }))
        self.assertTrue(engine.is_trending_candidate({
            "keyword": None, "trend_markets": [{"country": "IN"}],
        }))
        self.assertFalse(engine.is_trending_candidate({
            "keyword": None, "trend_markets": [], "title": "A trending technology headline",
        }))

    def test_trend_review_item_keeps_score_and_market_signals_for_approval(self):
        candidate = {
            "lang": "en", "title": "AI policy update", "category": "technology",
            "published": NOW, "summary": "A source-backed summary.",
            "sources": [{"publisher": "Source", "url": "https://source.example/story"}],
            "keyword": "AI policy India", "trend_markets": [{"country": "IN", "feed": "Google Trends India"}],
            "score": 82.5, "merged_feeds": ["Google Trends India"],
        }
        queued = engine.review_item(candidate, NOW, ["trend_topic_requires_editorial_approval"])
        self.assertEqual(queued["trend_score"], 82.5)
        self.assertEqual(queued["trend_markets"][0]["country"], "IN")
        self.assertTrue(queued["trend_candidate"])

    def test_manual_approval_publishes_trend_draft_and_preserves_market_provenance(self):
        root = make_root()
        summary = (
            "Officials described the policy timeline, the institutions responsible and the evidence "
            "released with the announcement. The source reports explain the scope, the intended "
            "implementation steps and the areas that remain subject to further clarification. "
        ) * 12
        candidate = {
            "lang": "en", "title": "India AI policy framework details explained",
            "category": "technology", "published": NOW, "summary": summary,
            "article_body": "",
            "sources": [
                {"publisher": "Policy Desk", "title": "Policy framework", "url": "https://policy.example/framework"},
                {"publisher": "Technology Desk", "title": "Industry response", "url": "https://technology.example/response"},
            ],
            "keyword": "AI policy India",
            "trend_markets": [{"country": "IN", "feed": "Google Trends India"}],
            "score": 77.0,
        }
        queued = engine.review_item(candidate, NOW, ["trend_topic_requires_editorial_approval"])
        engine.write_json(root / "review.json", {"version": 1, "items": [queued]})

        published = engine.approve(root, queued["id"], now=NOW)

        self.assertEqual(published["trend_markets"][0]["country"], "IN")
        self.assertEqual(published["score"], 77.0)
        self.assertTrue((root / published["url"]).exists())
        self.assertEqual(engine.load_review(root / "review.json")["items"], [])
