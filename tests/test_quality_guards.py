"""Same-event detection, opinion/live filtering, ingest history and optional analytics."""
import io, json, sys, unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import engine, story_events as se, story_kind as sk  # noqa: E402
import test_engine as te  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
FILLER = ["Quarterly coffee prices climb after harvest", "Museum reopens restored medieval wing", "Council debates bicycle lane budget", "Marathon route changes announced",
          "Telescope captures distant galaxy cluster", "Orchestra premieres new symphony tonight", "Farmers report early wheat harvest", "Airline adds winter routes to Lisbon",
          "Library launches robotics workshops", "Researchers map ocean floor volcano", "Bakery chain recalls sesame loaves", "Stadium roof repairs finish ahead of schedule",
          "University unveils solar canopy campus", "Fishing fleet returns after storm delays", "Chess prodigy wins regional title", "Hospital opens pediatric night clinic",
          "Rail operator tests hydrogen trains", "Tennis academy expands junior programme", "Glacier survey finds rapid retreat", "Theatre festival announces autumn lineup"] * 3


def corpus():
    return se.EventIndex(FILLER + [f"{w} {i} filler headline entry" for i, w in enumerate(["alpha", "beta", "gamma", "delta"] * 10)])


class SameEvent(unittest.TestCase):
    def setUp(self):
        self.idx = corpus()
        for t in ("Iran-backed Houthi rebels strike skyscraper in Saudi capital", "Houthi missile attack on Riyadh Kingdom Tower injures 13",
                  "Houthis hit Saudi Arabia's landmark Kingdom Tower in latest attack on Riyadh"):
            self.idx.df.update(se.salient_tokens(t))
            self.idx.n += 1

    def test_the_same_event_in_different_words_is_detected(self):
        self.assertTrue(self.idx.same_event("Houthi missile attack on Riyadh Kingdom Tower injures 13", "Houthis hit Saudi Arabia's landmark Kingdom Tower in latest attack on Riyadh"))

    def test_unrelated_stories_are_not_merged(self):
        self.assertFalse(self.idx.same_event("Houthi missile attack on Riyadh Kingdom Tower injures 13", "Telescope captures distant galaxy cluster"))

    def test_generic_words_alone_never_merge_two_stories(self):
        self.assertFalse(self.idx.same_event("Minister says government plan will be announced", "Minister says new government policy is expected today"))

    def test_plural_and_possessive_forms_are_normalised(self):
        self.assertEqual(se.salient_tokens("Houthis' attacks"), se.salient_tokens("Houthi attack"))

    def test_similarity_is_symmetric_and_deterministic(self):
        a, b = "Houthi missile attack on Riyadh Kingdom Tower injures 13", "Houthis hit Saudi Arabia's landmark Kingdom Tower"
        self.assertEqual(self.idx.similarity(a, b), self.idx.similarity(b, a))
        self.assertEqual(self.idx.similarity(a, b), self.idx.similarity(a, b))

    def test_cluster_groups_only_matching_items(self):
        items = ["Houthi missile attack on Riyadh Kingdom Tower injures 13", "Houthis hit Saudi Arabia's landmark Kingdom Tower in latest attack on Riyadh",
                 "Telescope captures distant galaxy cluster"]
        groups = se.cluster(items, lambda x: x, self.idx)
        self.assertEqual(sorted(len(g) for g in groups), [1, 2])

    def test_tiny_corpus_fails_safe(self):
        tiny = se.EventIndex(["a b", "c d"])
        self.assertFalse(tiny.same_event("Houthi missile attack Riyadh tower", "Houthis hit Riyadh Kingdom Tower"))


class StoryKind(unittest.TestCase):
    def src(self, *paths):
        return [{"url": "https://example.com" + p, "publisher": "P", "title": "t"} for p in paths]

    def test_opinion_and_live_are_detected_from_majority_of_source_paths(self):
        self.assertEqual(sk.kind("Why the vote matters", self.src("/commentisfree/2026/dec/04/x", "/commentisfree/2026/dec/05/y")), "opinion")
        self.assertEqual(sk.kind("Fed meeting", self.src("/live/2026/dec/04/fed", "/live/2026/dec/04/fed2")), "live")

    def test_one_live_page_among_several_sources_is_still_news(self):
        self.assertEqual(sk.kind("Storm hits coast", self.src("/news/live/storm", "/news/world/storm-report", "/news/uk/storm-damage")), "news")

    def test_title_patterns(self):
        self.assertEqual(sk.kind("Opinion: The budget is a gamble", []), "opinion")
        self.assertEqual(sk.kind("Fed decision – live", []), "live")
        self.assertEqual(sk.kind("India vs Australia Live Score, 2nd ODI", []), "live")
        self.assertEqual(sk.kind("Q2 results LIVE: Company posts profit", []), "live")

    def test_ordinary_news_and_previews_are_not_flagged(self):
        for t in ("Everton vs Chelsea: Premier League preview, team news, stats", "Detroit Pistons vs New York Knicks Prediction, Picks & Odds | NBA Tuesday",
                  "Parliament budget session to begin next week", "RBI keeps repo rate unchanged"):
            self.assertEqual(sk.kind(t, []), "news", t)

    def test_all_stored_posts_flagged_are_few_and_never_cover_the_normal_majority(self):
        posts = engine.load_posts(ROOT / "posts.json")["posts"]
        flagged = [p for p in posts if sk.kind(p["title"], p["sources"]) != "news"]
        self.assertLess(len(flagged) / len(posts), 0.10)


class Gates(unittest.TestCase):
    def cand(self, title, paths=()):
        return {"title": title, "lang": "en", "summary": "x " * 120, "sources": [{"title": title, "url": "https://example.com" + p, "publisher": "P"} for p in (paths or ["/news/a", "/news/b"])] ,
                "category": "world", "published": datetime(2026, 12, 9, tzinfo=timezone.utc)}

    def test_quality_gate_rejects_opinion_and_live_but_can_be_switched_off(self):
        opinion = self.cand("Why the vote matters for everyone", ["/commentisfree/a", "/commentisfree/b"])
        self.assertIn("opinion_or_live", engine.check_quality(opinion, CFG, datetime(2026, 12, 9, tzinfo=timezone.utc)))
        self.assertNotIn("opinion_or_live", engine.check_quality(opinion, {**CFG, "reject_opinion_live": False}, datetime(2026, 12, 9, tzinfo=timezone.utc)))
        self.assertNotIn("opinion_or_live", engine.check_quality(self.cand("Parliament budget session to begin next week"), CFG, datetime(2026, 12, 9, tzinfo=timezone.utc)))

    def test_existing_opinion_and_live_posts_are_not_indexable(self):
        posts = engine.load_posts(ROOT / "posts.json")["posts"]
        bad = [p for p in posts if sk.kind(p["title"], p["sources"]) != "news"]
        self.assertTrue(bad)
        self.assertTrue(all(not engine.indexable(p, CFG) for p in bad))


class PublishingGuard(unittest.TestCase):
    def test_same_event_is_published_once_and_counted(self):
        root = te.make_root()
        def story(title, pub, key):
            return te.item(title, pub=pub, link=f"https://n.example/{key}", related=[
                (title, f"https://n.example/{key}", "The Hindu"), (title + " reported", f"https://m.example/{key}", "Mint")])
        items = [story("Houthi missile attack on Riyadh Kingdom Tower injures 13", "Wed, 09 Dec 2026 11:00:00 GMT", "h1"),
                 story("Houthis hit Saudi Arabia's landmark Kingdom Tower in latest attack on Riyadh", "Wed, 09 Dec 2026 10:30:00 GMT", "h2")]
        items += [story(t + f" {chr(97 + i)}", "Tue, 08 Dec 2026 09:00:00 GMT", f"f{i}") for i, t in enumerate(FILLER[:24])]
        fx = te.fetcher_for({te.FEED_EN["url"]: te.rss(items), te.FEED_HI["url"]: te.rss([])})
        stats = engine.run(root, fetcher=fx, now=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc))
        posts = json.loads((root / "posts.json").read_text(encoding="utf-8"))["posts"]
        houthi = [p for p in posts if "Kingdom Tower" in p["title"]]
        self.assertLessEqual(len(houthi), 1)
        self.assertEqual(len(houthi), 1)                                   # published once, not twice
        self.assertEqual(stats.get("same_event_duplicates", 0), 1)          # and the second one was counted as the same event
        self.assertGreater(len(posts), 1)                                   # unrelated stories still publish


class StaleCategoryPages(unittest.TestCase):
    def test_render_removes_archive_pages_a_shrunken_category_no_longer_produces(self):
        root = te.make_root()
        stale = root / "en" / "category" / "sports-3.html"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("<html><head></head><body>old page</body></html>", encoding="utf-8")
        (root / "posts.json").write_text(json.dumps({"version": 1, "posts": []}), encoding="utf-8")
        self.assertFalse(engine.check_generated(root))           # --check reports the leftover file
        engine.render_site(root, engine.load_config(root / "config.json"), [], write=True)
        self.assertFalse(stale.exists())                          # and a real render deletes it
        self.assertTrue(engine.check_generated(root))


class IngestHistory(unittest.TestCase):
    def stats(self, published, rejected):
        return {"feeds_ok": 3, "feeds_failed": 1, "candidates": 40, "published": ["a"] * published, "duplicates": 2, "same_event_duplicates": 1,
                "market_outcomes": {"IN": {"considered": 20, "published": published, "quality_rejected": rejected, "reasons": {"insufficient_value": rejected}}},
                "india_coverage": {"english_published": published}}

    def test_history_is_rolling_and_reports_reasons_per_market(self):
        root = te.make_root()
        cfg = {**CFG, "ingest_history_runs": 3}
        for i in range(5):
            engine.record_ingest_history(root, cfg, self.stats(i, 10), datetime(2026, 12, 9, i, tzinfo=timezone.utc))
        doc = json.loads((root / engine.INGEST_HISTORY).read_text(encoding="utf-8"))
        self.assertEqual(len(doc["runs"]), 3)
        report = engine.ingest_report(root)
        self.assertEqual(report["runs_recorded"], 3)
        self.assertEqual(report["by_market"]["IN"]["considered"], 60)
        self.assertEqual(report["by_market"]["IN"]["reasons"]["insufficient_value"], 30)

    def test_cli_report_prints_json_and_empty_history_is_safe(self):
        root = te.make_root()
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = engine.main(["--ingest-report", "--root", str(root)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue())["runs_recorded"], 0)


class OptionalAnalytics(unittest.TestCase):
    def test_nothing_is_emitted_by_default(self):
        self.assertEqual(engine.analytics_snippet(CFG), "")
        html = engine.page(CFG, "en", "en/about.html", "T", "D", "<p>x</p>")
        self.assertNotIn("doNotTrack", html)
        self.assertNotIn("google-site-verification", html)

    def test_configured_analytics_loads_only_https_respects_dnt_and_drops_unsafe_attributes(self):
        cfg = {**CFG, "analytics": {"script_url": "https://gc.zgo.at/count.js", "attributes": {"data-goatcounter": "https://x.goatcounter.com/count", "onload": "alert(1)"}},
               "google_site_verification": "abcdefghij_klmnop-123"}
        snippet = engine.analytics_snippet(cfg)
        self.assertIn('navigator.doNotTrack==="1"', snippet)
        self.assertIn("data-goatcounter", snippet)
        self.assertNotIn("onload", snippet)
        self.assertIn('<meta name="google-site-verification" content="abcdefghij_klmnop-123">', snippet)
        self.assertEqual(engine.analytics_snippet({**CFG, "analytics": {"script_url": "http://insecure.example/x.js"}}), "")
        self.assertEqual(engine.analytics_snippet({**CFG, "google_site_verification": "<script>"}), "")


if __name__ == "__main__":
    unittest.main()
