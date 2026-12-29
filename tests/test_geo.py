"""Country attribution, clustering, country pages and trend intelligence."""
import atexit, copy, json, re, shutil, sys, tempfile, unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine, geo  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
TEMPLATE = engine.load_posts(ROOT / "posts.json")["posts"][0]


def tmp_root():
    d = Path(tempfile.mkdtemp())
    atexit.register(shutil.rmtree, d, True)
    shutil.copy2(ROOT / "config.json", d / "config.json")
    (d / "assets").mkdir()
    return d


def mk(title, lang="en", pubs=(("BBC News", "https://www.bbc.co.uk/a"), ("The Guardian", "https://www.theguardian.com/b")), trend=(),
       hours_ago=3, category="world", keyword="", summary=None):
    p = copy.deepcopy(TEMPLATE)
    summary = summary or (f"{title}. Local officials described the situation to reporters on Friday morning and said response teams had been deployed to the worst affected "
                          "neighbourhoods. Residents were asked to avoid unnecessary travel while crews cleared roads, restored power lines and checked damaged buildings. "
                          "Emergency services said they had received hundreds of calls overnight, and a spokesperson added that shelters remained open for anyone who needed "
                          "one while assessments continued across the wider region through the afternoon.")
    p.update({"id": engine.make_id(lang, title), "lang": lang, "slug": engine.make_slug(lang, title), "title": title, "category": category,
              "url": f"{lang}/posts/{engine.make_slug(lang, title)}.html", "summary": summary, "source_summary": summary,
              "article_body": "", "keyword": keyword or title, "published_at": (NOW - timedelta(hours=hours_ago)).isoformat(),
              "generated_at": (NOW - timedelta(hours=hours_ago)).isoformat(), "image_path": "", "image_url": "",
              "trend_markets": [{"country": c, "feed": f"Google Trends {c}"} for c in trend],
              "sources": [{"title": title, "url": u, "publisher": n} for n, u in pubs]})
    p.pop("image_kind", None)
    return p


class SourceCountry(unittest.TestCase):
    def test_registry_and_domains(self):
        self.assertEqual(geo.publisher_country("BBC News"), "GB")
        self.assertEqual(geo.publisher_country("The Hindu"), "IN")
        self.assertEqual(geo.publisher_country("CBC News"), "CA")
        self.assertEqual(geo.publisher_country("DW.com"), "DE")
        self.assertEqual(geo.publisher_country("News18 Hindi"), "IN")
        self.assertEqual(geo.publisher_country("Navbharat Times"), "IN")
        self.assertEqual(geo.publisher_country("ABC News Australia"), "AU")
        self.assertEqual(geo.publisher_country("Unknown Blog", "https://example.com.au/story"), "AU")
        self.assertEqual(geo.publisher_country("", "https://www.thenationalnews.com/x"), "AE")

    def test_ambiguous_or_unknown_publishers_stay_unknown(self):
        for name in ("The National", "ABC News", "Reuters", "Some Local Blog"):
            self.assertEqual(geo.publisher_country(name), "", name)

    def test_aggregator_urls_never_decide_the_country(self):
        self.assertEqual(geo.publisher_country("Mystery Daily", "https://news.google.com/articles/abc"), "")

    def test_every_configured_direct_feed_matches_the_registry(self):
        direct = [f for f in CFG["feeds"] if f.get("publisher")]
        self.assertGreaterEqual(len(direct), 15)
        for f in direct:
            self.assertEqual(geo.publisher_country(f["publisher"]), f["country"], f["name"])
            self.assertIn(f["market"], geo.FOCUS, f["name"])


class PersistedHindiCountryAttribution(unittest.TestCase):
    def test_hindi_post_persists_event_country_separately_from_market_and_publisher(self):
        title = "दुबई में नई आर्थिक नीति की घोषणा"
        candidate = {
            "lang": "hi", "title": title, "keyword": title,
            "summary": "दुबई में अधिकारियों ने नई आर्थिक नीति की घोषणा की है। " * 5,
            "category": "world", "published": NOW, "market": "IN",
            "feed_country": "IN", "score": 1,
            "sources": [{"title": title, "url": "https://www.bbc.com/news/example",
                         "publisher": "BBC News"}],
            "trend_markets": [{"country": "AE", "feed": "Google Trends AE"}],
        }
        post = engine.build_post(candidate, NOW)
        self.assertEqual(post["market"], "IN")
        self.assertEqual(post["feed_country"], "IN")
        self.assertEqual(post["country"], "AE")
        self.assertEqual(post["event_countries"], ["AE"])
        self.assertEqual(post["event_country_confidence"], "high")
        self.assertEqual(post["source_countries"], {"GB": ["BBC News"]})
        self.assertEqual(post["trending_in"], ["AE"])

    def test_hindi_post_does_not_guess_event_country_from_publisher(self):
        title = "समुद्र के नीचे नई प्रजाति की खोज"
        candidate = {
            "lang": "hi", "title": title, "keyword": title,
            "summary": "वैज्ञानिकों ने समुद्र के नीचे नई प्रजाति की खोज की है। " * 5,
            "category": "science", "published": NOW, "market": "IN",
            "score": 1, "sources": [{"title": title, "url": "https://www.bbc.com/news/example",
                                     "publisher": "BBC News"}],
            "trend_markets": [],
        }
        post = engine.build_post(candidate, NOW)
        self.assertEqual(post["country"], "")
        self.assertEqual(post["event_countries"], [])
        self.assertEqual(post["source_countries"], {"GB": ["BBC News"]})


class EventCountry(unittest.TestCase):
    def test_places_in_headline(self):
        self.assertEqual(geo.infer_event_countries("Floods hit Mumbai as rain continues")["countries"], ["IN"])
        self.assertEqual(geo.infer_event_countries("Wildfire spreads across California")["countries"], ["US"])
        self.assertEqual(geo.infer_event_countries("दिल्ली में प्रदूषण बढ़ा")["countries"], ["IN"])

    def test_hindi_country_and_city_names_map_to_the_correct_country(self):
        cases = {
            "दुबई में नई नीति की घोषणा": "AE",
            "लंदन में संसद की बैठक": "GB",
            "टोरंटो में बर्फबारी": "CA",
            "सिडनी में मौसम का अलर्ट": "AU",
            "न्यूयॉर्क में चुनावी रैली": "US",
            "संयुक्त राज्य अमेरिका में नई नीति": "US",
            "ब्रिटेन में आम चुनाव की तैयारी": "GB",
            "कॅनडा में नई आव्रजन नीति": "CA",
            "ऑस्ट्रेलिया में चुनाव की घोषणा": "AU",
            "यूएई में नई आर्थिक नीति": "AE",
            "दिल्ली में कैबिनेट की बैठक": "IN",
        }
        for headline, expected in cases.items():
            with self.subTest(headline=headline):
                self.assertIn(expected, geo.infer_event_countries(headline)["countries"])

    def test_venue_cue_prefers_the_host_country(self):
        r = geo.infer_event_countries("Australia vs England LIVE: Second ODI at Adelaide Oval")
        self.assertEqual(r["countries"], ["AU"])

    def test_pronoun_us_and_ambiguous_names_are_not_matched(self):
        for t in ("Please tell us what you think about the new phone", "Washington Wizards beat Georgia Tech in exhibition",
                  "Michael Jordan documentary returns", "Victoria Beckham launches new range"):
            self.assertEqual(geo.infer_event_countries(t)["countries"], [], t)

    def test_never_falls_back_to_the_publishers_country(self):
        p = mk("Scientists publish new study on deep sea coral")
        a = geo.attribute(p)
        self.assertEqual(a["event_countries"], [])
        self.assertEqual(sorted(a["source_countries"]), ["GB"])

    def test_demonym_only_is_low_confidence(self):
        r = geo.infer_event_countries("Indian engineers unveil low-cost water filter")
        self.assertEqual((r["countries"], r["confidence"]), (["IN"], "low"))


class TrendingEvidence(unittest.TestCase):
    def test_three_dimensions_stay_separate(self):
        p = mk("Floods hit Mumbai as rain continues", trend=("US",))
        a = geo.attribute(p)
        self.assertEqual(a["trending_in"][0], "US")           # attention signal: US Google Trends
        self.assertEqual(a["event_countries"], ["IN"])        # the event happened in India
        self.assertEqual(sorted(a["source_countries"]), ["GB"])  # reported by UK-based publishers
        self.assertIn("GB", a["trending_in"])                  # two UK publishers = coverage signal

    def test_one_publisher_is_not_a_trend(self):
        p = mk("Local council approves new park", pubs=(("BBC News", "https://www.bbc.co.uk/a"),))
        self.assertEqual(geo.attribute(p)["trending_in"], [])

    def test_trends_feed_is_a_signal_on_its_own(self):
        p = mk("Concert tickets sell out in minutes", pubs=(("Mystery Daily", "https://news.google.com/x"),), trend=("CA",))
        ev = geo.attribute(p)["trending_evidence"]
        self.assertEqual([(e["country"], e["signal"]) for e in ev], [("CA", "google_trends")])


class Clustering(unittest.TestCase):
    def cand(self, title, feed, pub, url, trend=(), lang="en", summary="", published=NOW):
        return {"title": title, "lang": lang, "feed": feed, "category": "world", "summary": summary, "weight": 1, "published": published,
                "sources": [{"title": title, "url": url, "publisher": pub}], "trend_markets": [{"country": c, "feed": feed} for c in trend],
                "image_url": ""}

    def test_same_story_from_two_feeds_merges_sources_and_markets(self):
        a = self.cand("Bank of England holds interest rates at 4 percent", "Guardian", "The Guardian", "https://g.example/1", trend=("GB",))
        b = self.cand("Bank of England holds interest rates at 4 percent again", "Sky", "Sky News", "https://s.example/1", trend=("US",), summary="longer summary text here")
        out = engine.cluster_candidates([a, b], CFG)
        self.assertEqual(len(out), 1)
        self.assertEqual({s["publisher"] for s in out[0]["sources"]}, {"The Guardian", "Sky News"})
        self.assertEqual({t["country"] for t in out[0]["trend_markets"]}, {"GB", "US"})
        self.assertEqual(out[0]["summary"], "longer summary text here")

    def test_different_stories_and_languages_stay_apart(self):
        a = self.cand("Bank of England holds interest rates at 4 percent", "G", "The Guardian", "https://g.example/1")
        b = self.cand("Wildfire forces thousands to flee homes in California", "S", "Sky News", "https://s.example/2")
        c = self.cand("Bank of England holds interest rates at 4 percent", "H", "BBC Hindi", "https://h.example/3", lang="hi")
        self.assertEqual(len(engine.cluster_candidates([a, b, c], CFG)), 3)

    def test_inputs_are_not_mutated(self):
        a = self.cand("Bank of England holds interest rates at 4 percent", "G", "The Guardian", "https://g.example/1")
        b = self.cand("Bank of England holds interest rates at 4 percent again", "S", "Sky News", "https://s.example/1")
        engine.cluster_candidates([a, b], CFG)
        self.assertEqual(len(a["sources"]), 1)

    def test_duplicate_of_published_story_still_records_new_market(self):
        existing = mk("Bank of England holds interest rates at 4 percent", trend=("GB",))
        doc = {"posts": [existing]}
        dup = self.cand("Bank of England holds interest rates at 4 percent", "T", "X", "https://x.example/1", trend=("AU",))
        self.assertTrue(engine.attach_geo_signals(doc, dup, 0.6))
        self.assertEqual({t["country"] for t in existing["trend_markets"]}, {"GB", "AU"})
        self.assertFalse(engine.attach_geo_signals(doc, dup, 0.6))  # idempotent
        self.assertFalse(engine.attach_geo_signals(doc, self.cand("Bank of England holds interest rates at 4 percent", "T", "X", "https://x/2"), 0.6))


GUARDIAN_XML = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>x</title><item><title>Rate decision shocks markets</title>
<link>https://www.theguardian.com/business/2026/dec/04/rate</link><pubDate>Fri, 04 Dec 2026 09:00:00 GMT</pubDate>
<description>The central bank surprised analysts with a decision that moved currencies and bond yields across several markets this morning.</description></item></channel></rss>"""


class FeedParsing(unittest.TestCase):
    def test_direct_feed_names_its_publisher_and_has_no_trend_signal(self):
        feed = next(f for f in CFG["feeds"] if f["name"] == "The Guardian US")
        c = engine.parse_feed(GUARDIAN_XML, feed)[0]
        self.assertEqual(c["sources"][0]["publisher"], "The Guardian")
        self.assertEqual(c["trend_markets"], [])
        self.assertEqual(c["market"], "US")

    def test_trends_feed_marks_its_market_as_attention_signal(self):
        feed = next(f for f in CFG["feeds"] if "trends.google.com" in f["url"] and f["market"] == "GB")
        xml = (b'<?xml version="1.0"?><rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>some topic</title>'
               b'<pubDate>Fri, 04 Dec 2026 09:00:00 GMT</pubDate><ht:news_item><ht:news_item_title>Some topic explained</ht:news_item_title>'
               b'<ht:news_item_url>https://www.bbc.co.uk/news/x</ht:news_item_url><ht:news_item_source>BBC News</ht:news_item_source></ht:news_item></item></channel></rss>')
        c = engine.parse_feed(xml, feed)[0]
        self.assertEqual([t["country"] for t in c["trend_markets"]], ["GB"])

    def test_google_news_edition_is_not_a_trend_signal(self):
        feed = next(f for f in CFG["feeds"] if f["name"].startswith("Google News United Arab Emirates"))
        c = engine.parse_feed(GUARDIAN_XML, feed)[0]
        self.assertEqual(c["trend_markets"], [])

    def test_enabled_flag_and_terms_note_on_bbc(self):
        bbc = [f for f in CFG["feeds"] if f["name"].startswith("BBC")]
        self.assertTrue(bbc and all(f.get("enabled") is False and "non-commercial" in f["note"] for f in bbc))


class CountryPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        india_topics = ["flood waters", "metro closure", "school holiday", "bridge repair", "power outage"]
        posts = [mk(f"Mumbai {india_topics[i]} causes major disruption", trend=("IN",), hours_ago=i + 1,
                    pubs=(("The Hindu", "https://www.thehindu.com/a"), ("NDTV", "https://www.ndtv.com/b")),
                    summary=(f"Verified local reporting on {india_topics[i]}. " + "Officials described the response, public impact and next steps for residents. " * 22)) for i in range(5)]
        us_topics = ["canyon", "coastal", "valley", "foothill"]
        posts += [mk(f"California {us_topics[i]} wildfire: thousands told to evacuate", trend=("US",), hours_ago=i + 1,
                     pubs=(("NPR", "https://www.npr.org/a"), ("CNN", "https://www.cnn.com/b"))) for i in range(4)]
        posts.append(mk("Sydney heatwave breaks records", hours_ago=2, pubs=(("ABC News Australia", "https://www.abc.net.au/a"), ("The Guardian", "https://www.theguardian.com/b"))))
        posts.append(mk("दिल्ली में ठंड बढ़ी, कोहरे से उड़ानें प्रभावित", lang="hi", pubs=(("NDTV", "https://www.ndtv.com/h"), ("Jagran", "https://www.jagran.com/h")), hours_ago=2))
        edition_story = mk("नई सरकारी नीति पर संसद में चर्चा", lang="hi",
                           pubs=(("NDTV", "https://www.ndtv.in/hindi/story"), ("Jagran", "https://www.jagran.com/hindi/story")), hours_ago=1,
                           summary="संसद की समिति ने प्रस्तावित नीति के विभिन्न पहलुओं पर विस्तार से चर्चा की। बैठक में सदस्यों ने नागरिकों पर इसके संभावित प्रभाव, लागू करने की समयसीमा और संबंधित विभागों की जिम्मेदारियों पर सवाल उठाए। अधिकारियों ने बताया कि सभी विभागों से लिखित सुझाव मांगे गए हैं। समिति इन सुझावों की समीक्षा करके अपनी विस्तृत रिपोर्ट अगले सप्ताह सार्वजनिक करेगी। बैठक में नीति के वित्तीय प्रावधानों, पारदर्शिता और निगरानी व्यवस्था पर भी विचार किया गया। संबंधित मंत्रालय ने कहा कि अंतिम निर्णय से पहले विशेषज्ञों और राज्यों से प्रतिक्रिया ली जाएगी।")
        edition_story["feed_country"] = "US"
        posts.append(edition_story)
        cls.posts = posts
        cls.files = engine.render_site(tmp_root(), CFG, posts, write=False, now=NOW)

    def test_hub_and_country_pages_exist_in_both_languages(self):
        for lang in ("en", "hi"):
            self.assertIn(f"{lang}/countries.html", self.files)
            self.assertIn(f"{lang}/trends.html", self.files)
            for c in geo.FOCUS:
                self.assertIn(f"{lang}/country/{geo.COUNTRIES[c]['slug']}.html", self.files)

    def test_thin_pages_are_noindex_and_out_of_the_sitemap(self):
        head = lambda k: self.files[k].split("</head>")[0]
        self.assertNotIn("noindex", head("en/country/india.html"))
        self.assertIn("noindex", head("en/country/canada.html"))
        self.assertIn("noindex", head("en/country/australia.html"))  # one fresh story only
        sm = self.files["sitemap.xml"]
        self.assertIn("/en/country/india.html", sm)
        self.assertNotIn("/en/country/canada.html", sm)
        self.assertNotIn("/hi/country/usa.html", sm)

    def test_reader_visible_briefs_appear_in_country_counts_but_do_not_make_pages_indexable(self):
        brief = "Officials confirmed the development and shared details with residents. " * 6
        posts = [
            mk(f"Market update briefing number {i}", trend=("US",), hours_ago=i + 1,
               pubs=(("NPR", f"https://www.npr.org/story-{i}"), ("CNN", f"https://www.cnn.com/story-{i}")),
               summary=brief)
            for i in range(10)
        ]
        for post in posts:
            self.assertTrue(engine.reader_visible(post, CFG))
            self.assertFalse(engine.indexable(post, CFG))
        files = engine.render_site(tmp_root(), CFG, posts, write=False, now=NOW)
        hub = files["en/countries.html"]
        self.assertIn("10 trending", hub)
        self.assertIn("10 from local publishers", hub)
        usa = files["en/country/usa.html"]
        self.assertIn("Market update briefing number 0", usa)
        self.assertIn("noindex", usa.split("</head>")[0])
        trends = files["en/trends.html"]
        self.assertIn("10 / 0 / 10", trends)
        article = files[posts[0]["url"]]
        self.assertIn("noindex", article.split("</head>")[0])

    def test_titles_and_descriptions_are_unique(self):
        keys = [k for k in self.files if "/country/" in k or k.endswith(("countries.html", "trends.html"))]
        for tag, rx in (("title", r"<title>(.*?)</title>"), ("description", r'name="description" content="(.*?)"')):
            vals = [re.search(rx, self.files[k], re.S).group(1) for k in keys]
            self.assertEqual(len(vals), len(set(vals)), tag)

    def test_sections_keep_trending_event_source_and_feed_edition_separate(self):
        usa = self.files["en/country/usa.html"]
        for sec in ("sec-trending", "sec-event", "sec-source", "sec-edition"):
            self.assertIn(sec, usa)
        hi_usa = self.files["hi/country/usa.html"]
        edition = re.search(r'id="sec-edition">.*?</section>', hi_usa, re.S).group(0)
        event_hi = re.search(r'id="sec-event">.*?</section>', hi_usa, re.S).group(0)
        source_hi = re.search(r'id="sec-source">.*?</section>', hi_usa, re.S).group(0)
        self.assertIn("नई सरकारी नीति", edition)
        self.assertNotIn("नई सरकारी नीति", event_hi)
        self.assertNotIn("नई सरकारी नीति", source_hi)
        trending = re.search(r'id="sec-trending">.*?</section>', usa, re.S).group(0)
        source = re.search(r'id="sec-source">.*?</section>', usa, re.S).group(0)
        self.assertIn("wildfire", trending)
        self.assertIn("wildfire", source)  # NPR/CNN are US publishers
        india = self.files["en/country/india.html"]
        in_source = re.search(r'id="sec-source">.*?</section>', india, re.S).group(0)
        self.assertNotIn("California", in_source)

    def test_jsonld_parses_everywhere_new(self):
        for k, h in self.files.items():
            if "/country/" in k or k.endswith(("countries.html", "trends.html")):
                for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', h, re.S):
                    json.loads(block)

    def test_cards_carry_labelled_geo_line(self):
        home = self.files["en/index.html"]
        self.assertIn('class="geo-line"', home)
        self.assertIn("Event country", home)
        self.assertIn("Source country", home)
        self.assertIn("Feed edition", self.files["en/countries.html"])

    def test_home_has_country_strip_with_links(self):
        home = self.files["en/index.html"]
        self.assertIn("Explore by country", home)
        for c in geo.FOCUS:
            self.assertIn(f"en/country/{geo.COUNTRIES[c]['slug']}.html", home)

    def test_article_keeps_reader_focused_story_and_hides_internal_diagnostics(self):
        art = next(v for k, v in self.files.items() if k.startswith("en/posts/mumbai-flood-waters"))
        self.assertIn("What happened", art)
        self.assertIn("What each source reports", art)
        self.assertIn("The Hindu", art)
        for internal_label in ("Where this story sits", "Story intelligence", "Cross-border reach", "Event country", "Trending in"):
            self.assertNotIn(internal_label, art)
        self.assertNotIn('class="geo-panel"', art)
        self.assertNotIn('class="story-intel"', art)

    def test_hindi_pages_use_hindi_labels(self):
        self.assertIn("देश के अनुसार", self.files["hi/countries.html"])
        self.assertIn("घटना का देश", self.files["hi/countries.html"])

    def test_nav_links_to_countries(self):
        self.assertIn("en/countries.html", self.files["index.html"])


class StoryIntelligence(unittest.TestCase):
    def panel(self, snippets, title="Central bank statement released on Friday"):
        p = mk(title, pubs=tuple((n, f"https://example.com/{i}") for i, n in enumerate(snippets)))
        return engine.story_intel_panel(p, "en", {n.casefold(): s for n, s in snippets.items()})

    def test_shared_figure_is_listed_and_single_source_figure_is_flagged(self):
        html = self.panel({"BBC News": "The bank raised rates by 25 basis points. Inflation is 3.4%.", "Sky News": "A 25 basis points rise was announced."}, title="Central bank raises rate")
        self.assertIn("Details reported by more than one publisher", html)
        self.assertRegex(html, r"<li>25 ")
        self.assertIn("Figures reported by one publisher only", html)
        self.assertIn("3.4%", html)

    def test_nothing_is_invented_when_sources_say_little(self):
        html = self.panel({"BBC News": "Officials spoke on Friday.", "Sky News": "A statement was released."})
        self.assertIn("No specific figure or name is shared", html)
        self.assertIn("do not state a next step", html)
        self.assertNotIn("Figures reported by one publisher only", html)

    def test_next_step_only_from_source_text_and_hedging_is_reported(self):
        html = self.panel({"BBC News": "The vote will be held next week, according to officials. It is reportedly close.", "Sky News": "Details remain unclear."})
        self.assertIn("will be held next week", html)
        self.assertIn("cautious wording", html)


class TrendIntelligence(unittest.TestCase):
    def test_state_rules(self):
        self.assertEqual(engine.trend_state(1, 1), "insufficient")
        self.assertEqual(engine.trend_state(3, 0), "emerging")
        self.assertEqual(engine.trend_state(6, 3), "rising")
        self.assertEqual(engine.trend_state(1, 4), "declining")
        self.assertEqual(engine.trend_state(5, 4), "steady")

    def test_counts_come_from_published_stories_in_each_window(self):
        posts = [mk(f"Texas storm update {i}", pubs=(("NPR", "https://www.npr.org/a"), ("CNN", "https://www.cnn.com/b")), hours_ago=24 * 2 + i) for i in range(6)]
        posts += [mk(f"Texas storm aftermath {chr(97+i)}", pubs=(("NPR", "https://www.npr.org/c"), ("CNN", "https://www.cnn.com/d")), hours_ago=24 * 9 + i) for i in range(2)]
        data = engine.trend_intel(CFG, posts, "en", NOW)
        self.assertEqual((data["country"]["US"]["cur"], data["country"]["US"]["prev"], data["country"]["US"]["state"]), (6, 2, "rising"))
        self.assertEqual(data["country"]["CA"]["state"], "insufficient")

    def test_topic_history_requires_repetition(self):
        posts = [mk("Alpha story about topic one", keyword="Topic One", hours_ago=5), mk("Beta story about topic one again", keyword="topic one", hours_ago=30),
                 mk("Gamma completely different story", keyword="Topic Two", hours_ago=6)]
        topics = engine.trend_intel(CFG, posts, "en", NOW)["topics"]
        self.assertEqual([t["label"] for t in topics], ["Topic One"])
        self.assertEqual(topics[0]["total"], 2)

    def test_sparse_data_shows_no_trend_states_and_is_noindex(self):
        files = engine.trend_pages(CFG, [mk("Only one story here", hours_ago=2)], NOW)
        self.assertIn("Not enough data yet", files["en/trends.html"])
        self.assertIn("noindex", files["en/trends.html"].split("</head>")[0])
        self.assertNotIn("trend-state", files["en/trends.html"])


class RealData(unittest.TestCase):
    def test_every_stored_post_can_be_attributed(self):
        for p in engine.load_posts(ROOT / "posts.json")["posts"]:
            a = geo.attribute(p)
            self.assertEqual(set(a), {"trending_in", "trending_evidence", "event_countries", "event_confidence", "source_countries", "unknown_publishers"})

    def test_generated_country_pages_are_valid_xml_in_sitemap(self):
        ET.parse(ROOT / "sitemap.xml")


if __name__ == "__main__":
    unittest.main()
