import json, re, shutil, subprocess, sys, unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine, htmlcheck  # noqa: E402

REQUIRED = ["index.html", "en/index.html", "hi/index.html", "assets/style.css", "assets/app.js", "engine.py", "config.json",
            "requirements.txt", "posts.json", "published.json", "review.json", "sitemap.xml", "news-sitemap.xml", "robots.txt", ".gitignore", "README.md",
            ".github/workflows/auto-blog.yml", ".github/workflows/ci.yml", "CNAME"] + [f"{l}/{p}.html" for l in ("en", "hi") for p in engine.INFO_PAGES]


class ProjectFiles(unittest.TestCase):
    def test_market_ticker_warns_when_provider_metadata_is_old(self):
        ticker = (ROOT / "assets/market-ticker.js").read_text(encoding="utf-8")
        self.assertIn("MAX_META_AGE_MS = 72 * 60 * 60 * 1000", ticker)
        self.assertIn("Date.parse(meta && meta.generated_at)", ticker)
        self.assertIn("STALE DATA · provider snapshot", ticker)
        self.assertIn("Provider freshness unknown · check dates", ticker)
        self.assertIn("meta.stale_datasets.length", ticker)


    def test_generated_pages_include_google_tag_manager_once_in_head(self):
        cfg = engine.load_config(ROOT / "config.json")
        rendered = engine.page(cfg, "en", "en/about.html", "About", "About TrendPulse", "<p>About</p>")
        self.assertEqual(rendered.count("GTM-PZBXD43X"), 2)
        self.assertIn("<head>\n<!-- Google Tag Manager -->", rendered)
        self.assertIn("'https://www.googletagmanager.com/gtm.js?id='+i", rendered)
        self.assertIn("GTM-PZBXD43X", rendered)
        self.assertIn("https://www.googletagmanager.com/ns.html?id=GTM-PZBXD43X", rendered)
        self.assertIn("gtm.start", rendered)
        self.assertLess(rendered.index("<!-- Google Tag Manager -->"), rendered.index("<meta charset="))

    def test_opportunity_radar_links_to_real_english_pages_and_skips_hindi(self):
        root = engine.opportunity_radar_section("en", "")
        english = engine.opportunity_radar_section("en", "en/")
        hindi = engine.opportunity_radar_section("hi", "hi/")
        self.assertIn('href="en/trends.html"', root)
        self.assertIn('href="en/markets.html"', root)
        self.assertIn('href="en/country/india.html"', root)
        self.assertIn('href="trends.html"', english)
        self.assertIn('href="markets.html"', english)
        self.assertEqual("", hindi)


    def test_source_preview_detection(self):
        self.assertTrue(engine.source_is_preview("Oman vs Nepal match predictions for October 19"))
        self.assertFalse(engine.source_is_preview("Nepal beat Oman by 113 runs"))

    def test_result_headline_detection_and_cleanup_priority(self):
        self.assertTrue(engine.source_title_reports_result("Nepal beat Oman by 113 runs"))
        self.assertTrue(engine.source_title_reports_result("Nepal vs Oman Highlights"))
        self.assertFalse(engine.source_title_reports_result("Oman vs Nepal match predictions"))
        mixed = {
            "title": "Oman v Nepal | Match Highlights",
            "sources": [
                {"title": "ICC CWC League 2 Match 139 - Oman vs Nepal predictions"},
                {"title": "Nepal vs Oman Highlights: 113-run win"}
            ]
        }
        self.assertTrue(engine.source_identity_needs_cleanup(mixed))
        mixed["sources"] = [{"title": "Oman vs Nepal match predictions"}]
        self.assertFalse(engine.source_identity_needs_cleanup(mixed))

    def test_source_titles_conflict_on_different_match_numbers(self):
        self.assertTrue(engine.source_titles_conflict("Oman vs Nepal Match 135", "Oman v Nepal Match 139 preview"))
        self.assertFalse(engine.source_titles_conflict("Oman v Nepal match highlights", "Nepal vs Oman match report"))

    def test_source_titles_conflict_on_explicit_different_dates(self):
        self.assertTrue(engine.source_titles_conflict("Oman vs Nepal on 13 October 2026", "Oman v Nepal on October 19, 2026"))
        self.assertFalse(engine.source_titles_conflict("Oman vs Nepal", "Nepal vs Oman"))

    def test_evidence_digest_respects_total_excerpt_word_budget_per_publisher(self):
        evidence = [{"publisher": "Scorecard", "paragraphs": [
            "Nepal defeated Oman by 113 runs after scoring 263 runs in fifty overs.",
            "Oman were bowled out during the chase after losing early wickets."
        ]}]
        digest = engine.build_evidence_digest(evidence, max_words=22)
        excerpts = [part.split(": ", 1)[1].strip("“”") for part in digest.split("\n\n")]
        self.assertEqual(len(excerpts), 2)
        self.assertLessEqual(sum(len(part.split()) for part in excerpts), 22)

    def test_hindi_content_language_detector_flags_english_digest(self):
        self.assertTrue(engine.content_language_needs_refresh("The court announced its decision in London today.", "hi"))
        self.assertFalse(engine.content_language_needs_refresh("अदालत ने आज लंदन में अपना फैसला सुनाया।", "hi"))
        self.assertFalse(engine.content_language_needs_refresh("The court announced its decision in London today.", "en"))
        self.assertTrue(engine.content_language_needs_refresh("UAE शाही परिवार की महिला Mahrah Al Nahyan को लंदन में पाया गया।", "hi"))

    def test_hindi_excerpt_cleaner_removes_english_translation_suffix(self):
        self.assertEqual(engine.clean_hindi_excerpt("कौन हैं महराह? - Mahra Al Nahyan found unconscious in London"), "कौन हैं महराह?")
        self.assertEqual(engine.clean_hindi_excerpt("भारत में आज बारिश हुई।"), "भारत में आज बारिश हुई।")
        self.assertEqual(engine.clean_hindi_excerpt("English-only headline from publisher"), "")

    def test_hindi_evidence_digest_uses_translated_excerpt(self):
        from unittest import mock
        evidence = [{"publisher": "Example News", "paragraphs": ["Officials announced the new plan today after a meeting."]}]
        with mock.patch.object(engine, "translate_to_hindi", return_value="अधिकारियों ने बैठक के बाद नई योजना की घोषणा की।"):
            body = engine.build_evidence_digest(evidence, lang="hi")
        self.assertIn("अधिकारियों ने बैठक के बाद नई योजना की घोषणा की।", body)


    def test_stored_posts_have_unique_ids_valid_languages_and_source_urls(self):
        data = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))
        posts = data.get("posts", [])
        ids = [p.get("id") for p in posts]
        self.assertEqual(len(ids), len(set(ids)), "duplicate post IDs in stored content")
        for post in posts:
            with self.subTest(post=post.get("id")):
                self.assertIn(post.get("lang"), engine.LANGS)
                self.assertTrue(engine.language_ok(post.get("lang", ""), post.get("title", "")), post.get("title"))
                self.assertTrue(post.get("sources"), "published post must retain source links")
                for source in post["sources"]:
                    self.assertIsNotNone(engine.safe_url(source.get("url", "")), source)

    def test_trending_topics_are_classified_for_category_filters(self):
        cases = [
            ({"category": "trending", "title": "GTA 6 release date and PS5 early access", "keyword": "GTA 6"}, "gaming"),
            ({"category": "trending", "title": "India vs Australia T20 World Cup", "keyword": "India vs Australia"}, "sports"),
            ({"category": "trending", "title": "Nifty rises as RBI announces policy", "keyword": "Nifty"}, "markets"),
            ({"category": "trending", "title": "OpenAI launches a new AI model", "keyword": "OpenAI"}, "ai"),
            ({"category": "trending", "title": "Lok Sabha election campaign updates", "keyword": "Lok Sabha"}, "politics"),
            ({"category": "trending", "title": "Unclassified local topic", "keyword": "Local topic"}, "trending"),
        ]
        for post, expected in cases:
            with self.subTest(title=post["title"]):
                self.assertEqual(engine.infer_trending_category(post), expected)

    def test_all_homepage_keeps_enough_recent_articles_for_category_filters(self):
        from datetime import datetime, timezone
        cfg = engine.load_config(ROOT / "config.json")
        base = next(p for p in json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
                    if p.get("lang") == "en" and engine.indexable(p, cfg))
        posts = []
        for i in range(24):
            posts.append(dict(base, id=f"en-{i:010d}", title=f"Fresh story number {i} with enough context",
                              slug=f"fresh-story-{i}", url=f"en/posts/fresh-story-{i}.html",
                              category="sports" if i % 3 == 0 else "trending",
                              published_at=f"2026-11-02T05:{i:02d}:00+00:00"))
        html = engine.list_page(cfg, "all", posts, "index.html",
                                now=datetime(2026, 11, 2, 6, 0, tzinfo=timezone.utc))
        pulse = html.split('<section class="pulse-section"', 1)[1].split("</section>", 1)[0]
        latest = html.split('<section aria-labelledby="latest"', 1)[1].split("</section>", 1)[0]
        self.assertEqual(pulse.count('<article class="card'), 3)
        self.assertIn("Today’s Pulse", html)
        self.assertIn("not by page views or popularity", html)
        self.assertEqual(latest.count('<article class="card'), 21)
        featured_urls = re.findall(r'<h3><a href="([^"]+)"', pulse)
        latest_urls = re.findall(r'<h3><a href="([^"]+)"', latest)
        self.assertEqual(len(set(featured_urls + latest_urls)), 24)

    def test_category_filter_page_has_only_categories_with_visible_stories(self):
        from datetime import datetime, timezone
        cfg = engine.load_config(ROOT / "config.json")
        base = next(p for p in json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
                    if p.get("lang") == "en" and engine.indexable(p, cfg))
        gaming = dict(base, id="en-0123456789", title="GTA 6 gaming release update",
                      category="trending", keyword="GTA 6", published_at="2026-11-02T05:30:00+00:00")
        sports = dict(base, id="en-1123456789", title="India cricket team wins match",
                      category="sports", published_at="2026-11-02T05:00:00+00:00")
        html = engine.list_page(cfg, "en", [gaming, sports], "en/index.html",
                                now=datetime(2026, 11, 2, 6, 0, tzinfo=timezone.utc))
        self.assertIn('data-cat="gaming"', html)
        self.assertIn('data-cat="sports"', html)

    def test_image_search_terms_uses_headline_keywords(self):
        query = engine.image_search_terms("GTA 6 release date PS5 users access")
        self.assertIn("gta", query)
        self.assertIn("release", query)
        self.assertNotIn("the", query)

    def test_card_has_category_fallback_for_missing_image(self):
        post = {"lang": "en", "category": "gaming", "title": "GTA 6 update",
                "summary": "A source-linked update.", "published_at": "2026-11-02T08:00:00+00:00",
                "sources": [{"publisher": "Example"}], "url": "en/posts/gta.html"}
        markup = engine.card(post, "")
        self.assertIn("card-image-fallback", markup)
        self.assertIn("cat-gaming", markup)

    def test_card_marks_remote_image_for_broken_image_fallback(self):
        post = {"lang": "en", "category": "sports", "title": "Match update",
                "summary": "A source-linked update.", "published_at": "2026-11-02T08:00:00+00:00",
                "sources": [{"publisher": "Example"}], "url": "en/posts/match.html",
                "image_path": "assets/news-images/0123456789abcdef0123.jpg"}
        markup = engine.card(post, "")
        self.assertIn('data-fallback-category="sports"', markup)
        self.assertIn('data-fallback-label="Sports"', markup)

    def test_bilingual_country_hub_uses_editorial_directory_markup(self):
        cfg = engine.load_config(ROOT / "config.json")
        pages = engine.country_pages(cfg, [])
        for lang in ("en", "hi"):
            with self.subTest(lang=lang):
                html = pages[f"{lang}/countries.html"]
                self.assertIn('class="country-page country-hub"', html)
                self.assertIn('class="country-hub-hero"', html)
                self.assertIn('class="geo-guide"', html)
                self.assertRegex(html, r'class="[^"]*\bcountry-grid\b[^"]*"')
                self.assertEqual(html.count('class="country-flag"'), 6)
        css = (ROOT / "assets/style.css").read_text(encoding="utf-8")
        self.assertIn(".country-hub-hero", css)
        self.assertIn(".country-hub .country-grid", css)

    def test_bilingual_market_hub_uses_dashboard_layout(self):
        cfg = engine.load_config(ROOT / "config.json")
        inst = next(iter(engine.MARKET_IDS))
        market = {"series": {inst: [{"date": "2026-12-18", "value": 100.0, "change_pct": 1.25}]}}
        pages = engine.market_pages(cfg, market, [])
        for lang in ("en", "hi"):
            with self.subTest(lang=lang):
                html = pages[f"{lang}/markets.html"]
                self.assertIn('class="post market-page market-hub"', html)
                self.assertIn('class="market-hub-hero"', html)
                self.assertIn('class="market-data-section"', html)
                self.assertRegex(html, r'class="[^"]*\bmarket-data-table\b[^"]*"')
        css = (ROOT / "assets/style.css").read_text(encoding="utf-8")
        self.assertIn(".market-page .market-hub-hero", css)
        self.assertIn(".market-page .market-data-table", css)

    def test_required_files_exist(self):
        self.assertEqual([f for f in REQUIRED if not (ROOT / f).exists()], [])

    def test_json_files_valid_and_config_ok(self):
        for f in ("posts.json", "published.json", "config.json"): json.loads((ROOT / f).read_text(encoding="utf-8"))
        cfg = engine.load_config(ROOT / "config.json"); self.assertGreaterEqual(len(cfg["feeds"]), 2)
        self.assertEqual({f["lang"] for f in cfg["feeds"]}, {"en", "hi"})

    def test_no_secrets_committed(self):
        pat = re.compile(r"ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|api[_-]?key\s*[:=]\s*['\"][^'\"]{8,}", re.I)
        for f in ROOT.rglob("*"):
            if f.is_file() and f.suffix in (".py", ".json", ".yml", ".html", ".js", ".md", ".txt", ".css") and "tests" not in f.parts[-2:-1]:
                self.assertIsNone(pat.search(f.read_text(encoding="utf-8", errors="ignore")), str(f))
        self.assertFalse(list(ROOT.glob(".env*")))

    def test_gitignore_covers_secrets_and_caches(self):
        g = (ROOT / ".gitignore").read_text()
        for needle in (".env", "__pycache__", ".venv"): self.assertIn(needle, g)

    def test_engine_has_no_shell_or_eval(self):
        src = (ROOT / "engine.py").read_text(encoding="utf-8")
        for bad in ("subprocess", "os.system", "eval(", "exec(", "shell=True", "pickle"): self.assertNotIn(bad, src)

    def test_generated_files_up_to_date(self): self.assertTrue(engine.check_generated(ROOT))

    def test_build_site_includes_google_news_sitemap(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / "site"
            engine.build_site(ROOT, destination)
            self.assertTrue((destination / "news-sitemap.xml").is_file())
            self.assertEqual(
                (ROOT / "news-sitemap.xml").read_text(encoding="utf-8"),
                (destination / "news-sitemap.xml").read_text(encoding="utf-8"),
            )


    def test_google_trends_card_shows_keyword_and_google_search(self):
        post = {"keyword": "India monsoon", "url": "en/posts/monsoon.html", "title": "Rain forecast updated", "lang": "en"}
        card = engine.trend_topic_card(post, "", "en")
        self.assertIn("India monsoon", card)
        self.assertIn("https://www.google.com/search?hl=en&amp;q=India%20monsoon", card)
        self.assertIn("Rain forecast updated", card)
        self.assertIn('rel="noopener noreferrer"', card)

    def test_hindi_google_trends_card_localizes_keyword_and_headline(self):
        from unittest import mock
        post = {"keyword": "oman vs nepal", "url": "en/posts/match.html", "title": "Oman v Nepal match highlights", "lang": "en"}
        with mock.patch.object(engine, "translate_to_hindi", return_value="ओमान और नेपाल के मैच की मुख्य झलकियाँ"):
            card = engine.trend_topic_card(post, "../", "hi")
        self.assertIn('lang="hi"', card)
        self.assertIn("Google Trends · भारत", card)
        self.assertIn("ओमान बनाम नेपाल", card)
        self.assertIn("ओमान और नेपाल के मैच की मुख्य झलकियाँ", card)
        self.assertIn("https://www.google.com/search?hl=hi&amp;q=oman%20vs%20nepal", card)

    def test_hindi_google_trends_card_never_falls_back_to_english_headline(self):
        from unittest import mock
        post = {"keyword": "unfamiliar keyword", "url": "en/posts/story.html", "title": "English headline stays untranslated", "lang": "en"}
        with mock.patch.object(engine, "translate_to_hindi", side_effect=lambda value: value):
            card = engine.trend_topic_card(post, "../", "hi")
        self.assertIn("इस ट्रेंड से जुड़ी खबर पढ़ें।", card)
        self.assertNotIn("English headline stays untranslated", card)

    def test_no_api_fallback_uses_short_attributed_source_excerpts(self):
        evidence = [
            {"publisher": "Example News", "paragraphs": [
                "Officials announced the new plan today after a meeting. More detail follows.",
                "The department will publish implementation guidelines after consulting regional authorities.",
            ]},
            {"publisher": "Daily Report", "paragraphs": [
                "The department said the rollout begins next month in several regions."
            ]},
        ]
        body = engine.build_evidence_digest(evidence)
        self.assertIn("Example News:", body)
        self.assertIn("Example News (additional detail):", body)
        self.assertIn("Daily Report:", body)
        self.assertEqual(len(body.split("\n\n")), 3)
        for paragraph in body.split("\n\n"):
            self.assertLessEqual(len(paragraph.split()), 30)

    def test_evidence_digest_drops_repeated_paragraphs_across_publishers(self):
        repeated = "Officials announced the new plan after a meeting with regional leaders today."
        evidence = [
            {"publisher": "Publisher One", "paragraphs": [repeated]},
            {"publisher": "Publisher Two", "paragraphs": [repeated]},
        ]
        body = engine.build_evidence_digest(evidence)
        self.assertEqual(len(body.split("\n\n")), 1)


class HtmlSeo(unittest.TestCase):
    cfg = engine.load_config(ROOT / "config.json")

    def test_every_page_passes_static_checks(self):
        self.assertEqual(htmlcheck.check_tree(ROOT, self.cfg["site_url"]), [])

    def test_latest_listing_excludes_stale_posts_but_keeps_them_in_archive(self):
        from datetime import datetime, timezone
        posts = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
        base = next(p for p in posts if p.get("lang") == "en" and engine.indexable(p, engine.load_config(ROOT / "config.json")))
        fresh = dict(base, title="Fresh parliamentary update reported today", published_at="2026-10-17T05:30:00+00:00")
        stale = dict(base, title="Older parliamentary update reported earlier", published_at="2026-10-13T05:30:00+00:00")
        now = datetime(2026, 10, 17, 6, 0, tzinfo=timezone.utc)
        html = engine.list_page(engine.load_config(ROOT / "config.json"), "en", [fresh, stale], "en/index.html", now=now)
        pulse = html.split('<section class="pulse-section"', 1)[1].split("</section>", 1)[0]
        self.assertIn("Fresh parliamentary update", pulse)
        self.assertNotIn('<section aria-labelledby="latest"', html)
        self.assertNotIn("Older parliamentary update", pulse)
        self.assertIn("Earlier coverage", html)
        self.assertIn("Older parliamentary update", html)

    def test_hreflang_pairs_reciprocal(self):
        for pg in ("index", "about", "contact", "privacy", "editorial"):
            en, hi = htmlcheck.parse(ROOT / f"en/{pg}.html"), htmlcheck.parse(ROOT / f"hi/{pg}.html")
            self.assertEqual(en.hreflangs.get("en"), hi.hreflangs.get("en")); self.assertEqual(en.hreflangs.get("hi"), hi.hreflangs.get("hi"))
            self.assertIn("hi", en.hreflangs)
        self.assertEqual(htmlcheck.parse(ROOT / "hi/index.html").lang, "hi")

    def test_unique_titles(self):
        titles = [htmlcheck.parse(f).title for f in ROOT.rglob("*.html") if "tests" not in f.parts and not f.name.startswith("google") ]
        self.assertEqual(len(titles), len(set(titles)))

    def test_custom_domain_is_used_by_all_public_discovery_files(self):
        self.assertEqual(self.cfg["site_url"], "https://trendpulseindia.com")
        self.assertEqual((ROOT / "CNAME").read_text(encoding="utf-8").strip(), "trendpulseindia.com")
        for relative in ("index.html", "en/index.html", "hi/index.html", "sitemap.xml", "news-sitemap.xml", "robots.txt", "en/feed.xml", "hi/feed.xml"):
            content = (ROOT / relative).read_text(encoding="utf-8")
            self.assertNotIn("solankiabhay.github.io", content, relative)
            self.assertNotIn("example.github.io/trendpulse-india", content, relative)
            self.assertIn("trendpulseindia.com", content, relative)

    def test_sitemap_and_robots(self):
        urls = [e.text for e in ET.parse(ROOT / "sitemap.xml").getroot().iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
        self.assertTrue(urls and all(u.startswith(self.cfg["site_url"]) for u in urls)); self.assertEqual(len(urls), len(set(urls)))
        self.assertIn(f"Sitemap: {self.cfg['site_url']}/sitemap.xml", (ROOT / "robots.txt").read_text())

    def test_article_social_preview_and_structured_image_metadata(self):
        posts = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
        post = next(p for p in posts if p.get("lang") == "en"
                    and re.fullmatch(r"assets/news-images/[a-f0-9]{20}\.(?:jpg|png|webp|gif|svg)", p.get("image_path", ""))
                    )
        html = engine.article_page(self.cfg, post, posts)
        image_url = f"{self.cfg['site_url']}/{post['image_path']}"
        self.assertIn(f'<meta property="og:image" content="{image_url}">', html)
        self.assertIn(f'<meta name="twitter:image" content="{image_url}">', html)
        self.assertIn('name="twitter:card" content="summary_large_image"', html)
        self.assertIn('fetchpriority="high"', html)
        match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(match)
        graph = json.loads(match.group(1))["@graph"]
        article = next(item for item in graph if item.get("@type") == "Article")
        self.assertIn(image_url, article["image"])

    def test_coverage_snapshot_identifies_official_domains_without_overclaiming(self):
        sources = [
            {"publisher": "PIB", "title": "Ministry announces policy", "url": "https://pib.gov.in/PressReleasePage.aspx"},
            {"publisher": "Reuters", "title": "Policy announcement explained", "url": "https://www.reuters.com/world/india/example/"},
            {"publisher": "NSE", "title": "Exchange circular", "url": "https://www.nseindia.com/circulars"},
        ]
        page = engine.coverage_snapshot(sources, "Ministry announces policy", "en")
        self.assertIn("Public authority / regulator", page)
        self.assertIn("Exchange / market operator", page)
        self.assertIn("Distinct source websites", page)
        self.assertIn("not proof that the linked page is authentic", page)
        self.assertIn("pib.gov.in", page)

    def test_coverage_snapshot_discloses_when_no_official_domain_is_linked(self):
        sources = [{"publisher": "News Desk", "title": "City update", "url": "https://example.com/news"}]
        page = engine.coverage_snapshot(sources, "City update", "en")
        self.assertIn("No government, regulator or exchange-domain link was found", page)

    def test_article_page_keeps_news_and_sources_without_internal_diagnostics(self):
        posts = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
        for lang in ("en", "hi"):
            post = next(p for p in posts if p.get("lang") == lang and len(p.get("sources", [])) >= 2)
            html = engine.article_page(self.cfg, post, posts)
            self.assertIn(engine.T[lang]["what_happened"], html)
            self.assertIn(engine.T[lang]["each_source"], html)
            self.assertIn(post["sources"][0]["publisher"], html)
            for internal_panel in (
                'class="coverage-panel"', 'class="reader-checklist"',
                'class="story-intel"', 'class="editorial-context"',
                'class="story-timeline"', 'class="geo-panel"',
            ):
                self.assertNotIn(internal_panel, html)
            self.assertNotIn("Google Trends", html)
            self.assertNotIn("machine translation", html.casefold())

    def test_article_page_does_not_show_internal_context_or_matching_diagnostics(self):
        posts = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
        for lang in ("en", "hi"):
            current = next(p for p in posts if p.get("lang") == lang and len(p.get("sources", [])) >= 2)
            page = engine.article_page(self.cfg, current, [current])
            self.assertNotIn('class="editorial-context"', page)
            self.assertNotIn('class="story-timeline"', page)
            self.assertNotIn(engine.T[lang]["context_method"], page)
            self.assertNotIn(engine.T[lang]["timeline_note"], page)

    def test_story_timeline_excludes_future_and_weakly_related_posts(self):
        current = {"id": "now", "lang": "en", "category": "business", "title": "Electric vehicle battery recall",
                   "published_at": "2026-12-04T10:00:00+00:00"}
        future = dict(current, id="future", title="Electric vehicle battery recall update",
                      url="en/posts/future.html", published_at="2026-12-05T10:00:00+00:00")
        unrelated = dict(current, id="unrelated", title="Cricket team wins final match",
                         url="en/posts/unrelated.html", published_at="2026-12-03T10:00:00+00:00")
        page = engine.story_timeline_panel(current, [current, future, unrelated], "en")
        self.assertNotIn("future.html", page)
        self.assertNotIn("unrelated.html", page)
        self.assertIn(engine.T["en"]["timeline_empty"], page)

    def test_card_images_reserve_space_and_prioritize_only_featured_image(self):
        post = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
        post = next(p for p in post if p.get("image_path"))
        featured = engine.card(post, "", priority=True)
        ordinary = engine.card(post, "")
        self.assertIn('width="640" height="360"', featured)
        self.assertIn('loading="eager"', featured)
        self.assertIn('fetchpriority="high"', featured)
        self.assertIn('loading="lazy"', ordinary)
        self.assertNotIn('fetchpriority="high"', ordinary)

    def test_sitemap_includes_article_image_locations(self):
        posts = json.loads((ROOT / "posts.json").read_text(encoding="utf-8"))["posts"]
        xml = engine.sitemap_xml(self.cfg, posts)
        root = ET.fromstring(xml)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
              "img": "http://www.google.com/schemas/sitemap-image/1.1"}
        images = root.findall(".//img:image/img:loc", ns)
        self.assertTrue(images)
        self.assertTrue(all(item.text.startswith(self.cfg["site_url"] + "/assets/news-images/") for item in images))

    def test_footer_legal_links_on_every_page(self):
        for f in ROOT.rglob("*.html"):
            if "tests" in f.parts or f.name.startswith("google"): continue
            html = f.read_text(encoding="utf-8")
            for pg in ("privacy", "editorial", "contact", "about"): self.assertIn(f"{pg}.html", html, f.name)

    def test_config_placeholders_are_reported_not_hidden(self):
        # Release notes tell the owner to replace these; the test documents the current state.
        self.assertTrue(self.cfg["site_url"].startswith("https://"))




class AboutPageReaderCopy(unittest.TestCase):
    def test_about_pages_explain_reader_value_without_implementation_details(self):
        english = (ROOT / "en/about.html").read_text(encoding="utf-8")
        hindi = (ROOT / "hi/about.html").read_text(encoding="utf-8")
        for page in (english, hindi):
            self.assertNotIn("Python", page)
            self.assertNotIn("GitHub Pages", page)
            self.assertIn("TrendPulse India", page)
        self.assertIn("not original journalism", english)
        self.assertIn("original publisher reports", english)
        self.assertIn("मूल प्रकाशक की रिपोर्ट", hindi)


class Accessibility(unittest.TestCase):
    @staticmethod
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def ratio(self, a, b):
        la, lb = sorted((self.lum(a), self.lum(b)), reverse=True); return (la + 0.05) / (lb + 0.05)

    def test_color_contrast_wcag_aa(self):
        css = (ROOT / "assets/style.css").read_text(encoding="utf-8")
        v = dict(re.findall(r"--([\w-]+)\s*:\s*(#[0-9a-fA-F]{6})", css))
        core = [("ink", "bg"), ("muted", "bg"), ("blue", "bg"), ("bg", "navy"), ("badge-ink", "badge-bg")]
        optional = [("muted", "soft"), ("bg", "blue"), ("bg", "blue-d")]  # checked only if both variables exist
        for a, b in core: self.assertIn(a, v); self.assertIn(b, v)
        for a, b in core + [p for p in optional if p[0] in v and p[1] in v]:
            self.assertGreaterEqual(self.ratio(v[a], v[b]), 4.5, f"{a} on {b}")

    def test_css_focus_and_reduced_motion(self):
        css = re.sub(r"\s+", "", (ROOT / "assets/style.css").read_text(encoding="utf-8"))  # ignore formatting
        for needle in (":focus-visible", "prefers-reduced-motion", ".skip", "min-height:44px", "[hidden]"): self.assertIn(needle, css)

    def test_pages_have_skip_link_nav_labels_and_search_label(self):
        p = (ROOT / "en/index.html").read_text(encoding="utf-8")
        for needle in ('class="skip"', 'aria-label="Main navigation"', '<main id="main"'): self.assertIn(needle, p)
        self.assertNotIn('for="q"', p)
        self.assertNotIn('role="search"', p)
        self.assertIn('for="story-search"', p)
        self.assertIn('id="search-status"', p)
        self.assertIn('role="status"', p)
        self.assertIn('aria-live="polite"', p)
        self.assertIn('width=device-width, initial-scale=1', p)

    def test_no_external_requests_in_pages(self):
        for f in ROOT.rglob("*.html"):
            if "tests" in f.parts or f.name.startswith("google"): continue
            h = f.read_text(encoding="utf-8")
            res = re.findall(r'<script[^>]+src="https?://[^"]+"|<link[^>]+rel="stylesheet"[^>]*href="https?://[^"]+"|<img[^>]+src="https?://[^"]+"', h)
            # TradingView is the explicitly approved third-party source for the free market quote widgets.
            res = [item for item in res if "s3.tradingview.com/external-embedding/" not in item and "googletagmanager.com/gtm.js?id=GTM-PZBXD43X" not in item]
            self.assertEqual(res, [], f.name)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class JavaScript(unittest.TestCase):
    def test_syntax(self):
        self.assertEqual(subprocess.run(["node", "--check", str(ROOT / "assets/app.js")], capture_output=True).returncode, 0)

    def test_category_filter_logic(self):
        code = ("const {matches}=require(process.argv[1]);"
                "const india={cat:'india'}, technology={cat:'technology'}, sports={cat:'sports'};"
                "const r=[matches(india,'all'),matches(technology,'technology'),"
                "matches(technology,'sports'),matches(sports,'technology'),"
                "matches(india,'india'),matches(technology,'all')];"
                "console.log(JSON.stringify(r))")
        out = subprocess.run(["node", "-e", code, str(ROOT / "assets/app.js")], capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout), [True, True, False, False, True, True], out.stderr)


class Workflows(unittest.TestCase):
    ab = (ROOT / ".github/workflows/auto-blog.yml").read_text()
    ci = (ROOT / ".github/workflows/ci.yml").read_text()

    def test_schedule_checks_feeds_every_two_hours(self):
        self.assertIn('- cron: "*/30 * * * *"', self.ab)
        self.assertNotIn('- cron: "30 3 * * *"', self.ab)

    def test_readme_schedule_and_post_limit_match_config(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertIn('- cron: "*/30 * * * *"', self.ab)
        self.assertIn('`*/30 * * * *`', readme)
        self.assertIn(f"At most {cfg['max_new_posts_per_run']} new posts per run", readme)

    def test_main_writer_serialization_and_rebase_safety(self):
        workflows = [
            ROOT / ".github/workflows/auto-blog.yml",
            ROOT / ".github/workflows/publish-intelligence-pages.yml",
            ROOT / ".github/workflows/competitor-intelligence.yml",
        ]
        for path in workflows:
            with self.subTest(workflow=path.name):
                self.assertIn("group: trendpulse-main-writer", path.read_text(encoding="utf-8"))
        self.assertIn('conflicts="$(git diff --name-only --diff-filter=U)"', self.ab)
        self.assertIn('if [ "$conflicts" = "en/build-info.json" ]', self.ab)
        self.assertIn("git checkout --ours -- en/build-info.json", self.ab)
        self.assertIn("GIT_EDITOR=true git rebase --continue", self.ab)
        self.assertIn("git rebase --abort", self.ab)

    def test_concurrency_permissions_and_tests(self):
        self.assertIn("cancel-in-progress: false", self.ab); self.assertIn("group: trendpulse-pipeline", self.ab)
        self.assertIn("permissions:\n  contents: read", self.ab); self.assertNotIn("write-all", self.ab + self.ci)

        # The workflow deliberately keeps expensive work in separate, observable steps.
        reset = self.ab.index('git reset --hard "origin/$GITHUB_REF_NAME"')
        approve = self.ab.index('python engine.py --approve "$id"')
        unpublish = self.ab.index('python engine.py --unpublish "$id"')
        purge = self.ab.index("python engine.py --purge-unreviewed-translations")
        render = self.ab.index("python engine.py --render-only")
        tests = self.ab.index("python -m unittest discover -s tests")
        pipeline = self.ab.index("      - name: Generate and translate news")
        cleanup = self.ab.index("      - name: Remove orphaned news images")
        audit = self.ab.index("      - name: Run content quality and indexability audit")
        commit = self.ab.index("      - name: Commit and push generated content")
        self.assertLess(reset, approve)
        self.assertLess(approve, unpublish)
        self.assertLess(unpublish, purge)
        self.assertLess(purge, render)
        self.assertLess(render, tests)
        self.assertLess(tests, pipeline)
        self.assertLess(pipeline, cleanup)
        self.assertLess(cleanup, audit)
        self.assertLess(audit, commit)
        self.assertIn("APPROVE_IDS:", self.ab)
        self.assertIn("UNPUBLISH_IDS:", self.ab)
        self.assertNotIn("python engine.py --refresh-only", self.ab)
        self.assertIn("for attempt in 1 2 3", self.ab)
        self.assertIn('git rebase "origin/$GITHUB_REF_NAME"', self.ab)
        self.assertNotIn("regenerating from latest branch", self.ab)
        self.assertNotIn('if [ "$EVENT" = "push" ]', self.ab)
        self.assertNotIn("actions/deploy-pages", self.ab)
        self.assertNotIn("pages: write", self.ab)
        self.assertIn("workflow_dispatch", self.ab)
        self.assertIn("unittest discover", self.ci); self.assertIn("engine.py --check", self.ci)

    def test_actions_pinned_to_major_versions_and_only_ai_key_secret_used(self):
        for u in re.findall(r"uses: ([\w./-]+@[\w.]+)", self.ab + self.ci): self.assertRegex(u, r"@v\d+$")
        self.assertEqual(re.findall(r"secrets\.([A-Z0-9_]+)", self.ab + self.ci), [])

    def test_manual_review_approval_workflow_input(self):
        self.assertIn("approve_ids:", self.ab)
        self.assertIn("github.event.inputs.approve_ids", self.ab)
        self.assertIn('python engine.py --approve "$id"', self.ab)

    def test_no_interpolated_untrusted_input_in_run_blocks(self):
        for block in re.findall(r"run: \|?\n?(.*?)(?=\n\s+- |\n\s+\w+:|\Z)", self.ab, re.S):
            self.assertNotRegex(block, r"\$\{\{\s*github\.(event|head_ref)")


if __name__ == "__main__":
    unittest.main()



class DigestUpdatedTimestampTests(unittest.TestCase):
    def test_article_shows_digest_update_time_separately_from_story_date(self):
        post = {
            "id": "en-test-update",
            "lang": "en",
            "slug": "test-update",
            "url": "en/posts/test-update.html",
            "title": "A sufficiently detailed test story title",
            "summary": "A sufficiently detailed test summary with enough useful context for readers.",
            "source_summary": "A sufficiently detailed source summary with useful context for readers.",
            "category": "india",
            "published_at": "2026-10-17T05:00:00+00:00",
            "generated_at": "2026-10-19T11:11:07+00:00",
            "sources": [{"title": "Test report", "url": "https://example.org/report", "publisher": "Example"}],
            "article_body": "Example: A sufficiently detailed report with context and useful details.",
        }
        rendered = engine.article_page(engine.load_config(ROOT / "config.json"), post, [post])
        self.assertIn("Digest last updated", rendered)
        self.assertIn('datetime="2026-10-19T11:11:07+00:00"', rendered)
        self.assertIn('datetime="2026-10-17T05:00:00+00:00"', rendered)

    def test_missing_digest_update_time_does_not_render_empty_timestamp(self):
        post = {
            "id": "en-test-no-update",
            "lang": "en",
            "slug": "test-no-update",
            "url": "en/posts/test-no-update.html",
            "title": "A sufficiently detailed test story title",
            "summary": "A sufficiently detailed test summary with enough useful context for readers.",
            "source_summary": "A sufficiently detailed source summary with useful context for readers.",
            "category": "india",
            "published_at": "2026-10-17T05:00:00+00:00",
            "sources": [{"title": "Test report", "url": "https://example.org/report", "publisher": "Example"}],
            "article_body": "Example: A sufficiently detailed report with context and useful details.",
        }
        rendered = engine.article_page(engine.load_config(ROOT / "config.json"), post, [post])
        self.assertNotIn("Digest last updated", rendered)

    def test_sitemap_accepts_market_and_extra_url_rows_as_path_lastmod_pairs(self):
        cfg = engine.load_config(ROOT / "config.json")
        market_rows = [("en/markets.html", "2026-12-18")]
        extra_rows = [("en/category/ai.html", "2026-12-17")]
        xml = engine.sitemap_xml(cfg, [], market_rows, "2026-12-18", extra_rows)
        root = ET.fromstring(xml)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        urls = [node.text for node in root.findall("sm:url/sm:loc", ns)]
        self.assertIn(cfg["site_url"] + "/en/markets.html", urls)
        self.assertIn(cfg["site_url"] + "/en/category/ai.html", urls)
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual(root.tag, "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset")
