"""SEO regression tests: language/promo filters, metadata, structured data, RSS and market reference pages."""
import atexit, html, json, re, shutil, struct, sys, tempfile, unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
POSTS = engine.load_posts(ROOT / "posts.json")["posts"]
SITE_PAGES = [f for f in ROOT.rglob("*.html") if not {"tests", "assets"} & set(f.relative_to(ROOT).parts) and not f.name.startswith("google")]


def head_of(path):
    return Path(path).read_text(encoding="utf-8").split("</head>")[0]


def jsonld_blocks(path):
    return [json.loads(m) for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', Path(path).read_text(encoding="utf-8"), re.S)]


def tmp_root():
    d = Path(tempfile.mkdtemp())
    atexit.register(shutil.rmtree, d, True)
    shutil.copy2(ROOT / "config.json", d / "config.json")
    (d / "assets").mkdir()
    return d


def png_size(path):
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


class LanguageAndPromoFilters(unittest.TestCase):
    def test_foreign_latin_titles_are_detected(self):
        for title in ("Roma, tutto facile. Con il Monza decidono Malen e Soulè: finisce 4-0",
                      "PSG : Nuno Mendes vers un forfait pour le choc face au Barça",
                      "El Real Madrid y el Barcelona ya están preparados para robarse mutuamente",
                      "Obwohl die Rote draußen war: BVB-Star durfte weiter spielen",
                      "Thomas Reis Bu sebepten ötürü zor bir maç olacak"):
            self.assertTrue(engine.foreign_latin_language(title), title)
            self.assertFalse(engine.language_ok("en", title), title)

    def test_english_titles_are_not_flagged(self):
        for title in ("Sensex jumps 400 points as banks rally", "Real Madrid beat Barcelona 2-1 in El Clasico",
                      "Kevin De Bruyne returns to training after injury", "Paris Saint-Germain face Monaco in Ligue 1 opener",
                      "RBI keeps repo rate unchanged for the fourth time"):
            self.assertEqual(engine.foreign_latin_language(title), "", title)
            self.assertTrue(engine.language_ok("en", title), title)

    def test_summary_can_reveal_wrong_language(self):
        self.assertFalse(engine.language_ok("en", "Virgil van Dijk Liverpool", "Virgil van Dijk reta al Liverpool a seguir ganando ante el Villarreal"))

    def test_hindi_gate_unchanged(self):
        self.assertTrue(engine.language_ok("hi", "संसद का बजट सत्र अगले सप्ताह से शुरू होगा"))
        self.assertFalse(engine.language_ok("hi", "Parliament budget session to begin next week"))

    def test_betting_promotion_is_blocked(self):
        self.assertTrue(engine.promotional_content("New $55 Kalshi referral code unlocked for Hornets-Lakers"))
        self.assertTrue(engine.promotional_content("ATP Stockholm Best Bets including Sonego vs Halys"))
        self.assertFalse(engine.promotional_content("Celtics can strengthen grasp on NBA Cup bid"))
        self.assertFalse(engine.promotional_content("RBI governor speaks on inflation"))

    def test_no_stored_post_is_blocked_and_valid_post_rejects_blocked(self):
        self.assertEqual([p["id"] for p in POSTS if engine.blocked_content(p)], [])
        bad = dict(POSTS[0], title="Roma, tutto facile. Con il Monza decidono Malen e Soulè", lang="en")
        self.assertFalse(engine.valid_post(bad))


class Metadata(unittest.TestCase):
    def test_every_page_has_complete_metadata(self):
        for f in SITE_PAGES:
            h = head_of(f)
            rel = f.relative_to(ROOT)
            for needle in ('<title>', 'name="description"', 'rel="canonical"', 'property="og:title"', 'property="og:image"',
                           'name="twitter:card" content="summary_large_image"', 'name="author"', 'type="application/rss+xml"', 'name="theme-color"'):
                self.assertIn(needle, h, f"{rel} missing {needle}")

    def test_canonical_matches_og_url_and_site_path(self):
        for f in SITE_PAGES:
            h = head_of(f)
            canon = re.search(r'rel="canonical" href="(.*?)"', h).group(1)
            self.assertEqual(canon, re.search(r'property="og:url" content="(.*?)"', h).group(1), f)
            self.assertTrue(canon.startswith(CFG["site_url"] + "/"), f)

    def test_titles_and_descriptions_are_unique_on_indexable_pages(self):
        titles, descs = {}, {}
        for f in SITE_PAGES:
            h = head_of(f)
            if "noindex" in h:
                continue
            t = re.search(r"<title>(.*?)</title>", h, re.S).group(1)
            d = re.search(r'name="description" content="(.*?)"', h, re.S).group(1)
            self.assertNotIn(t, titles, f"duplicate title: {f} / {titles.get(t)}")
            self.assertNotIn(d, descs, f"duplicate description: {f} / {descs.get(d)}")
            titles[t], descs[d] = f, f

    def test_description_lengths(self):
        for f in SITE_PAGES:
            d = html.unescape(re.search(r'name="description" content="(.*?)"', head_of(f), re.S).group(1))
            self.assertLessEqual(len(d), 165, f)
            self.assertGreaterEqual(len(d), 40, f)

    def test_home_pages_have_distinct_branded_metadata(self):
        titles = {p: re.search(r"<title>(.*?)</title>", head_of(ROOT / p)).group(1) for p in ("index.html", "en/index.html", "hi/index.html")}
        self.assertEqual(len(set(titles.values())), 3)
        self.assertNotEqual(titles["index.html"], "TrendPulse India")

    def test_digest_description_is_original_and_bounded(self):
        for p in [x for x in POSTS if engine.indexable(x, CFG)][:60]:
            d = engine.digest_description(CFG, p)
            self.assertLessEqual(len(d), 175)
            teaser = engine.tidy((p.get("source_summary") or "").split("\n\n")[0])[:60]
            self.assertNotIn(teaser, d)

    def test_default_social_image_assets(self):
        self.assertEqual(png_size(ROOT / "assets/og-default.png"), (1200, 630))
        self.assertEqual(png_size(ROOT / "assets/logo.png"), (512, 512))

    def test_article_has_article_meta(self):
        f = next(ROOT.glob("en/posts/*.html"))
        h = head_of(f)
        for needle in ("article:published_time", "article:modified_time", "article:section", 'property="og:type" content="article"'):
            self.assertIn(needle, h)

    def test_targeted_search_metadata_override_preserves_editorial_headline(self):
        post = next(p for p in POSTS if p["url"].endswith("i-feel-such-despair-public-sector-pensions-stopped-without-w-0e94a916ed.html"))
        rendered = engine.article_page(CFG, post, POSTS)
        head = rendered.split("</head>", 1)[0]
        self.assertIn("<title>UK Civil Service Pensions Crisis: Retirees Left Without Payments | TrendPulse India</title>", head)
        self.assertIn('name="description" content="UK civil service pensions crisis: Retired public servants say their payments stopped without warning amid reported administration failures."', head)
        self.assertIn("<h1>‘I feel such despair’: public sector pensions stopped without warning amid admin chaos</h1>", rendered)
        graph_match = re.search(r'<script type="application/ld\+json">(.*?)</script>', rendered, re.S)
        graph = json.loads(graph_match.group(1))["@graph"]
        article = next(node for node in graph if node["@type"] == "Article")
        self.assertEqual(article["headline"], post["title"])
        generated_head = head_of(ROOT / post["url"])
        self.assertIn("<title>UK Civil Service Pensions Crisis: Retirees Left Without Payments | TrendPulse India</title>", generated_head)
        self.assertIn('name="description" content="UK civil service pensions crisis: Retired public servants say their payments stopped without warning amid reported administration failures."', generated_head)


class StructuredData(unittest.TestCase):
    def test_all_jsonld_parses_and_uses_site_urls(self):
        base = CFG["site_url"]
        for f in SITE_PAGES:
            for block in jsonld_blocks(f):
                self.assertEqual(block["@context"], "https://schema.org")
                for node in block.get("@graph", [block]):
                    for key in ("url", "@id"):
                        if isinstance(node.get(key), str) and node[key].startswith("http"):
                            self.assertTrue(node[key].startswith(base), f"{f}: {key}={node[key]}")

    def test_news_article_schema_is_honest_and_complete(self):
        f = next(p for p in sorted(ROOT.glob("en/posts/*.html")) if "noindex" not in head_of(p))
        graph = jsonld_blocks(f)[0]["@graph"]
        types = [n["@type"] for n in graph]
        self.assertNotIn("NewsArticle", types)
        self.assertEqual(sorted(types), ["Article", "BreadcrumbList", "Organization"])
        art = next(n for n in graph if n["@type"] == "Article")
        for key in ("headline", "description", "url", "datePublished", "dateModified", "author", "publisher", "isBasedOn", "inLanguage"):
            self.assertIn(key, art)
        self.assertGreaterEqual(engine.parse_date(art["dateModified"]), engine.parse_date(art["datePublished"]))
        self.assertNotIn(".", art["datePublished"].split("+")[0])  # second precision, no microseconds
        org = next(n for n in graph if n["@type"] == "Organization")
        self.assertTrue(org["logo"]["url"].endswith("assets/logo.png"))
        crumbs = next(n for n in graph if n["@type"] == "BreadcrumbList")["itemListElement"]
        self.assertIn(len(crumbs), (2, 3))                                  # Home > [Category >] Article
        self.assertEqual([c["position"] for c in crumbs], list(range(1, len(crumbs) + 1)))
        self.assertEqual(crumbs[-1]["item"], art["url"])
        if len(crumbs) == 3:
            self.assertIn("/category/", crumbs[1]["item"])
        self.assertTrue(all("#" not in c["item"] for c in crumbs))

    def test_independent_explainer_uses_article_schema(self):
        f = ROOT / "en/explainers/uk-civil-service-pension-crisis.html"
        graph = jsonld_blocks(f)[0]["@graph"]
        types = [n["@type"] for n in graph]
        self.assertIn("Article", types)
        self.assertNotIn("NewsArticle", types)
        art = next(n for n in graph if n["@type"] == "Article")
        self.assertEqual(art["inLanguage"], "en-GB")
        self.assertEqual(art["url"], "https://trendpulseindia.com/en/explainers/uk-civil-service-pension-crisis.html")

    def test_home_pages_declare_website_and_organization(self):
        for p in ("index.html", "en/index.html", "hi/index.html"):
            types = [n["@type"] for n in jsonld_blocks(ROOT / p)[0]["@graph"]]
            self.assertIn("WebSite", types)
            self.assertIn("Organization", types)


class RssFeeds(unittest.TestCase):
    def test_feeds_are_valid_rss_and_use_site_urls(self):
        for lang in ("en", "hi"):
            root = ET.parse(ROOT / f"{lang}/feed.xml").getroot()
            self.assertEqual(root.tag, "rss")
            items = root.findall("./channel/item")
            self.assertLessEqual(len(items), 30)
            for it in items:
                self.assertTrue(it.findtext("link").startswith(CFG["site_url"] + f"/{lang}/posts/"))
                self.assertTrue(it.findtext("pubDate") and it.findtext("description"))

    def test_feed_is_deterministic(self):
        self.assertEqual(engine.rss_xml(CFG, POSTS, "en"), engine.rss_xml(CFG, POSTS, "en"))

    def test_feed_discovery_links_present(self):
        h = head_of(ROOT / "index.html")
        self.assertIn(f'{CFG["site_url"]}/en/feed.xml', h)
        self.assertIn(f'{CFG["site_url"]}/hi/feed.xml', h)


MOCK_PAYLOAD = {"observations": [
    {"instrument_id": "XAU.24K.INR.G", "value": 7500.5, "date": "2026-12-02", "status": "final", "filled_from": None, "change_pct": 0.4},
    {"instrument_id": "XAU.22K.INR.G", "value": 6875.25, "date": "2026-12-02", "status": "final", "filled_from": None, "change_pct": 0.3},
    {"instrument_id": "XAG.INR.KG", "value": 97500, "date": "2026-12-02", "status": "provisional", "filled_from": None, "change_pct": -0.2},
    {"instrument_id": "SENSEX.INR.IDX", "value": 81234.56, "date": "2026-12-02", "status": "final", "filled_from": None},
    {"instrument_id": "NIFTY50.INR.IDX", "value": 24567.8, "date": "2026-12-02", "status": "final", "filled_from": "2026-11-28"},   # carried forward: reject
    {"instrument_id": "NIFTYBANK.INR.IDX", "value": "n/a", "date": "2026-12-02", "status": "final", "filled_from": None},          # invalid value: reject
    {"instrument_id": "UNKNOWN.X", "value": 1, "date": "2026-12-02", "status": "final", "filled_from": None},
]}


def market_fetcher(payload):
    def f(url):
        if url == CFG["market_endpoint"]:
            return json.dumps(payload).encode()
        if url == CFG["market_meta_endpoint"]:
            return b'{"status": "ok"}'
        raise AssertionError(url)
    return f


class MarketPages(unittest.TestCase):
    def test_indian_number_format(self):
        self.assertEqual(engine.fmt_in(1234567.8), "12,34,567.80")
        self.assertEqual(engine.fmt_in(7500.5), "7,500.50")
        self.assertEqual(engine.fmt_in(999), "999.00")
        self.assertEqual(engine.fmt_in(-100000), "-1,00,000.00")

    def test_only_trustworthy_observations_are_kept(self):
        got = engine.market_observations(MOCK_PAYLOAD)
        self.assertEqual(sorted(got), ["SENSEX.INR.IDX", "XAG.INR.KG", "XAU.22K.INR.G", "XAU.24K.INR.G"])

    def test_update_merges_history_and_never_raises(self):
        d = tmp_root()
        self.assertEqual(engine.update_market(d, CFG, market_fetcher(MOCK_PAYLOAD), datetime(2026, 12, 3, tzinfo=timezone.utc)), 4)
        later = json.loads(json.dumps(MOCK_PAYLOAD))
        for row in later["observations"]:
            row["date"] = "2026-12-03"
        engine.update_market(d, CFG, market_fetcher(later))
        engine.update_market(d, CFG, market_fetcher(later))  # same day twice must not duplicate
        doc = json.loads((d / engine.MARKET_FILE).read_text())
        self.assertEqual([r["date"] for r in doc["series"]["XAU.24K.INR.G"]], ["2026-12-02", "2026-12-03"])
        self.assertEqual(doc["provider_status"], "ok")
        def boom(url): raise OSError("network down")
        self.assertEqual(engine.update_market(d, CFG, boom), 0)
        self.assertEqual(engine.update_market(d, CFG, lambda u: b"not json"), 0)
        self.assertEqual(len(json.loads((d / engine.MARKET_FILE).read_text())["series"]["XAU.24K.INR.G"]), 2)

    def test_pages_without_data_are_noindex_hub_only(self):
        files = engine.market_pages(CFG, {"series": {}}, POSTS)
        self.assertEqual(sorted(files), ["en/markets.html", "hi/markets.html"])
        self.assertTrue(all("noindex" in h.split("</head>")[0] for h in files.values()))

    def test_stale_market_data_is_labelled_and_noindexed(self):
        market = {"series": {key: [{"date": "2026-12-02", "value": 100.0, "change_pct": None}]
                             for key in ("XAU.24K.INR.G", "XAU.22K.INR.G", "XAG.INR.KG",
                                         "SENSEX.INR.IDX", "NIFTY50.INR.IDX", "NIFTYBANK.INR.IDX")}}
        files = engine.market_pages(CFG, market, POSTS, now=datetime(2026, 12, 25, tzinfo=timezone.utc))
        for lang in ("en", "hi"):
            hub = files[f"{lang}/markets.html"]
            gold = files[f"{lang}/gold-price-today.html"]
            self.assertIn("noindex", hub.split("</head>")[0])
            self.assertIn("noindex", gold.split("</head>")[0])
            self.assertIn("market-stale-notice", gold)
            if lang == "en":
                self.assertIn("STALE DATA", hub)
                self.assertIn("last available reference values", hub)
            else:
                self.assertIn("पुराना डेटा", hub)
                self.assertIn("अंतिम उपलब्ध संदर्भ दरें", hub)

    def test_freshness_is_evaluated_per_instrument_page(self):
        market = {"series": {
            "XAU.24K.INR.G": [{"date": "2026-12-25", "value": 100.0, "change_pct": None}],
            "XAU.22K.INR.G": [{"date": "2026-12-25", "value": 90.0, "change_pct": None}],
            "XAG.INR.KG": [{"date": "2026-12-02", "value": 200.0, "change_pct": None}],
        }}
        files = engine.market_pages(CFG, market, POSTS, now=datetime(2026, 12, 27, tzinfo=timezone.utc))
        self.assertIn("noindex", files["en/markets.html"].split("</head>")[0])
        self.assertNotIn("noindex", files["en/gold-price-today.html"].split("</head>")[0])
        self.assertNotIn("market-stale-notice", files["en/gold-price-today.html"])
        self.assertIn("noindex", files["en/silver-price-today.html"].split("</head>")[0])
        self.assertIn("market-stale-notice", files["en/silver-price-today.html"])

    def test_pages_with_data_are_complete_unique_and_in_sitemap(self):
        d = tmp_root()
        engine.update_market(d, CFG, market_fetcher(MOCK_PAYLOAD))
        files = engine.render_site(d, CFG, POSTS, write=False, now=datetime(2026, 12, 3, tzinfo=timezone.utc))
        for lang in ("en", "hi"):
            for slug in ("markets", "gold-price-today", "silver-price-today", "sensex-today"):
                self.assertIn(f"{lang}/{slug}.html", files)
            self.assertNotIn(f"{lang}/nifty-today.html", files)  # no trustworthy Nifty observation in the mock
        gold = files["en/gold-price-today.html"]
        self.assertIn("₹7,500.50", gold)
        self.assertIn("2026-12-02", gold)
        self.assertIn("not investment advice", gold)
        self.assertIn('hreflang="hi"', gold)
        titles = [re.search(r"<title>(.*?)</title>", h).group(1) for k, h in files.items() if "markets" in k or "today" in k]
        self.assertEqual(len(titles), len(set(titles)))
        sitemap = files["sitemap.xml"]
        self.assertIn("/en/gold-price-today.html", sitemap)
        self.assertIn("/hi/markets.html", sitemap)
        ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', files["en/markets.html"], re.S).group(1))
        self.assertIn("Dataset", [n["@type"] for n in ld["@graph"]])

    def test_sitemap_omits_market_data_pages_when_there_is_no_data(self):
        d = tmp_root()
        files = engine.render_site(d, CFG, POSTS, write=False, now=datetime(2026, 12, 3, tzinfo=timezone.utc))
        sitemap = files["sitemap.xml"]
        # The news category archive /category/markets.html may remain indexable
        # when it contains eligible market news. Only the empty financial-data
        # hub and instrument pages must be omitted from the sitemap.
        for lang in ("en", "hi"):
            for slug in ("markets.html", "gold-price-today.html", "silver-price-today.html",
                         "sensex-today.html", "nifty-today.html"):
                self.assertNotIn(f"/{lang}/{slug}", sitemap)

    def test_nav_links_to_markets(self):
        self.assertIn("en/markets.html", (ROOT / "index.html").read_text(encoding="utf-8"))



class BusinessFinancePages(unittest.TestCase):
    def test_bilingual_hubs_have_unique_metadata_and_topic_routes(self):
        files = engine.render_site(tmp_root(), CFG, POSTS, write=False,
                                   now=datetime(2026, 12, 25, tzinfo=timezone.utc))
        for lang in ("en", "hi"):
            path = f"{lang}/business-finance.html"
            self.assertIn(path, files)
            html_page = files[path]
            self.assertIn("business-finance.html", html_page)
            self.assertIn("category/business.html", html_page)
            self.assertIn('href="markets.html"', html_page)
            self.assertNotIn('href="../en/category/markets.html"', html_page)
            self.assertIn('rel="canonical"', html_page)
            self.assertIn('hreflang="en"', html_page)
            self.assertIn('hreflang="hi"', html_page)
            self.assertIn("business-finance.html", html_page)
            self.assertIn("aria-current=page", html_page)
            self.assertIn("How to use this hub" if lang == "en" else "इस हब का उपयोग कैसे करें", html_page)
        self.assertIn("Business &amp; Finance Intelligence", files["en/business-finance.html"])
        self.assertIn("बिज़नेस और वित्तीय इंटेलिजेंस", files["hi/business-finance.html"])

    def test_homepages_link_to_the_new_hub(self):
        files = engine.render_site(tmp_root(), CFG, POSTS, write=False,
                                   now=datetime(2026, 12, 25, tzinfo=timezone.utc))
        self.assertIn("business-finance.html", files["index.html"])
        self.assertIn("business-finance.html", files["en/index.html"])
        self.assertIn("business-finance.html", files["hi/index.html"])

    def test_bilingual_hubs_are_in_the_sitemap(self):
        files = engine.render_site(tmp_root(), CFG, POSTS, write=False,
                                   now=datetime(2026, 12, 25, tzinfo=timezone.utc))
        self.assertIn("/en/business-finance.html", files["sitemap.xml"])
        self.assertIn("/hi/business-finance.html", files["sitemap.xml"])


class ExplainerDiscovery(unittest.TestCase):
    def test_bilingual_about_pages_and_homepage_link_to_the_explainer(self):
        self.assertIn('href="explainers/uk-civil-service-pension-crisis.html"',
                      (ROOT / "en/about.html").read_text(encoding="utf-8"))
        self.assertIn('href="../en/explainers/uk-civil-service-pension-crisis.html"',
                      (ROOT / "hi/about.html").read_text(encoding="utf-8"))
        self.assertIn('href="explainers/uk-civil-service-pension-crisis.html"',
                      (ROOT / "en/index.html").read_text(encoding="utf-8"))
        root_home = (ROOT / "index.html").read_text(encoding="utf-8")
        english_home = (ROOT / "en/index.html").read_text(encoding="utf-8")
        self.assertIn(engine.opportunity_radar_section("en", "index.html"), root_home)
        self.assertIn(engine.opportunity_radar_section("en", "en/index.html"), english_home)

    def test_explainer_is_in_the_generated_sitemap(self):
        self.assertIn("/en/explainers/uk-civil-service-pension-crisis.html",
                      (ROOT / "sitemap.xml").read_text(encoding="utf-8"))

    def test_explainer_has_valid_language_and_matching_social_metadata(self):
        html = (ROOT / "en/explainers/uk-civil-service-pension-crisis.html").read_text(encoding="utf-8")
        self.assertIn('<html lang="en">', html)
        description = re.search(r'<meta name="description" content="([^"]+)"', html).group(1)
        self.assertIn(f'<meta property="og:description" content="{description}">', html)
        self.assertIn(f'<meta name="twitter:description" content="{description}">', html)
        self.assertIn('<meta name="twitter:image" content="https://trendpulseindia.com/assets/og-default.png">', html)


class SitemapHygiene(unittest.TestCase):
    def test_sitemap_has_no_noindex_pages(self):
        base = CFG["site_url"] + "/"
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
        for loc in (e.text for e in ET.parse(ROOT / "sitemap.xml").getroot().iter(ns)):
            rel = loc[len(base):] or "index.html"
            rel = rel + "index.html" if rel.endswith("/") else rel
            self.assertTrue((ROOT / rel).exists(), rel)
            self.assertNotIn("noindex", head_of(ROOT / rel), rel)


if __name__ == "__main__":
    unittest.main()


class EditorialTransparency(unittest.TestCase):
    def test_english_editorial_policy_distinguishes_digests_and_original_work(self):
        title, description, parts = engine.INFO["en"]["editorial"]
        text = " ".join(parts)
        self.assertIn("not original reporting", text)
        self.assertIn("Original explainers and analysis", text)
        self.assertIn("Corrections and feedback", text)
        self.assertIn("we do not invent bylines or credentials", text)

    def test_hindi_editorial_policy_covers_corrections_and_authorship(self):
        title, description, parts = engine.INFO["hi"]["editorial"]
        text = " ".join(parts)
        self.assertIn("सुधार और पाठकों की प्रतिक्रिया", text)
        self.assertIn("काल्पनिक लेखक या योग्यता नहीं बनाते", text)
        self.assertIn("ऑटोमेशन", text)

    def test_committed_english_editorial_page_matches_generator(self):
        html = (ROOT / "en/editorial.html").read_text(encoding="utf-8")
        title = "Editorial Standards &amp; Corrections | TrendPulse India"
        description = engine.INFO["en"]["editorial"][1]
        self.assertIn(f"<title>{title}</title>", html)
        self.assertIn(f'<meta name="description" content="{description}">', html)
        self.assertIn(f'<meta property="og:title" content="{title}">', html)
        self.assertIn(f'<meta property="og:description" content="{description}">', html)
        self.assertIn(f'<meta name="twitter:title" content="{title}">', html)
        self.assertIn(f'<meta name="twitter:description" content="{description}">', html)
        self.assertIn(f'<meta property="og:image:alt" content="{title}">', html)
        self.assertIn("<h1>Editorial Standards &amp; Corrections</h1>", html)

    def test_committed_hindi_editorial_page_matches_generator(self):
        html = (ROOT / "hi/editorial.html").read_text(encoding="utf-8")
        title = "संपादकीय मानक और सुधार | TrendPulse India"
        description = engine.INFO["hi"]["editorial"][1]
        self.assertIn(f"<title>{title}</title>", html)
        self.assertIn(f'<meta name="description" content="{description}">', html)
        self.assertIn(f'<meta property="og:title" content="{title}">', html)
        self.assertIn(f'<meta property="og:description" content="{description}">', html)
        self.assertIn(f'<meta name="twitter:title" content="{title}">', html)
        self.assertIn(f'<meta name="twitter:description" content="{description}">', html)
        self.assertIn(f'<meta property="og:image:alt" content="{title}">', html)
        self.assertIn("<h1>संपादकीय मानक और सुधार</h1>", html)
