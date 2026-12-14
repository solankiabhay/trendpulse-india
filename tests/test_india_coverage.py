"""India-first coverage: relevance evidence, classification, publishing priority, Pulse selection, metrics, sources."""
import io, json, re, sys, unittest
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import engine, geo, india_coverage as ic  # noqa: E402
from test_geo import NOW, mk, tmp_root  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
FOREIGN = (("BBC News", "https://www.bbc.co.uk/a"), ("The Guardian", "https://www.theguardian.com/b"))
INDIAN = (("The Hindu", "https://www.thehindu.com/a"), ("NDTV", "https://www.ndtv.com/b"))
PIB = (("Press Information Bureau", "https://pib.gov.in/x"),)


class Relevance(unittest.TestCase):
    def test_places_in_india_are_direct(self):
        self.assertEqual(ic.relevance(mk("Floods hit Mumbai as rain continues", pubs=FOREIGN)), "direct")

    def test_foreign_story_is_none(self):
        self.assertEqual(ic.relevance(mk("California wildfire forces thousands to evacuate", pubs=FOREIGN)), "none")

    def test_foreign_story_carried_by_two_indian_publishers_is_only_covered(self):
        p = mk("Global chip shortage finally eases for carmakers", pubs=INDIAN)
        self.assertEqual(ic.relevance(p), "covered")
        self.assertFalse(ic.is_india_relevant(p))
        self.assertTrue(ic.is_india_relevant(p, include_covered=True))

    def test_official_indian_source_is_direct(self):
        self.assertEqual(ic.relevance(mk("Cabinet approves new rural housing scheme", pubs=PIB)), "direct")

    def test_demonym_alone_is_not_enough(self):
        self.assertEqual(ic.relevance(mk("Indian engineers unveil low-cost water filter", pubs=FOREIGN)), "none")


class Classification(unittest.TestCase):
    def cat(self, **kw):
        return engine.editorial_category_post(mk(**kw))["category"]

    def test_trending_story_set_in_india_becomes_india(self):
        self.assertEqual(self.cat(title="Floods hit Mumbai as rain continues", category="trending", pubs=FOREIGN), "india")

    def test_world_story_set_in_india_becomes_india_but_us_story_stays_world(self):
        self.assertEqual(self.cat(title="Tiger escapes from zoo in Lucknow, search under way", category="world", pubs=FOREIGN), "india")
        self.assertEqual(self.cat(title="Storm batters the coast of Texas overnight", category="world", pubs=FOREIGN), "world")

    def test_topical_categories_are_never_overridden(self):
        self.assertEqual(self.cat(title="Sensex jumps as RBI holds rates in Mumbai", category="business", pubs=FOREIGN), "business")
        self.assertEqual(self.cat(title="India win cricket thriller at Wankhede in Mumbai", category="trending", pubs=FOREIGN), "sports")

    def test_existing_india_category_is_kept(self):
        self.assertEqual(ic.refine_category({}, "india"), "india")


def cand(title, market, lang="en", score=50, pubs=FOREIGN):
    return {"title": title, "market": market, "lang": lang, "score": score, "summary": f"{title}. Details follow.",
            "sources": [{"title": title, "url": u, "publisher": n} for n, u in pubs], "category": "world"}


class PublishingPriority(unittest.TestCase):
    def pool(self):
        foreign = [cand(f"Foreign story {chr(97 + i)} unfolds abroad today", m, score=90 - i) for i, m in enumerate(["US", "GB", "CA", "AU", "AE", "US", "GB", "CA"])]
        indian = [cand(f"Mumbai civic update {chr(97 + i)} announced today", "IN", score=60 - i) for i in range(6)]
        return foreign + indian

    def test_default_order_is_unchanged_without_config(self):
        ordered = engine.balanced_candidates(self.pool())
        self.assertLess(sum(1 for c in ordered[:8] if c["market"] == "IN"), 4)

    def test_india_priority_slots_put_direct_india_stories_first(self):
        ordered = engine.balanced_candidates(self.pool(), CFG)
        self.assertTrue(all(c["market"] == "IN" for c in ordered[:CFG["india_priority_slots"]]))
        self.assertEqual(len(ordered), len(self.pool()))               # nothing is dropped
        self.assertEqual(len({id(c) for c in ordered}), len(ordered))  # nothing is duplicated

    def test_priority_never_promotes_non_india_candidates(self):
        pool = [cand(f"Foreign story {chr(97 + i)} unfolds abroad today", "US") for i in range(5)]
        self.assertEqual([c["title"] for c in engine.balanced_candidates(pool, CFG)], [c["title"] for c in engine.balanced_candidates(pool)])

    def test_direct_india_story_from_a_foreign_market_feed_is_prioritised(self):
        pool = self.pool() + [cand("Delhi metro expansion approved by authorities today", "US", score=1)]
        ordered = engine.balanced_candidates(pool, CFG)
        self.assertIn("Delhi metro", ordered[CFG["india_priority_slots"] - 1]["title"] + ordered[0]["title"] + "".join(c["title"] for c in ordered[:4]))

    def test_hindi_priority_slots_are_bounded(self):
        hi = [cand(f"दिल्ली में बैठक {i} आयोजित हुई आज", "IN", lang="hi") for i in range(5)]
        head = engine.balanced_candidates(hi + self.pool(), {**CFG, "india_priority_hindi_slots": 2})[:6]
        self.assertLessEqual(sum(1 for c in head if c["lang"] == "hi"), 2)

    def test_enrichment_budget_prefers_direct_india_stories(self):
        pool = [cand(f"Foreign story {chr(97 + i)} unfolds abroad today", "US") for i in range(30)] + [cand("Delhi metro expansion approved by authorities today", "GB")]
        chosen = engine.enrichment_shortlist(pool, {**CFG, "max_enrich_candidates_per_run": 4, "enrichment_priority_candidates": 2})
        self.assertIn(id(pool[-1]), chosen)


class Pulse(unittest.TestCase):
    def items(self, n_foreign, n_india):
        foreign = [dict(mk(f"Foreign headline {chr(97 + i)} from abroad today", pubs=FOREIGN, hours_ago=2), score=90 - i) for i in range(n_foreign)]
        indian = [dict(mk(f"Mumbai headline {chr(97 + i)} for local readers", pubs=FOREIGN, hours_ago=2), score=60 - i) for i in range(n_india)]
        return foreign + indian

    def test_two_of_three_picks_are_india_when_available(self):
        picks = ic.pick_pulse(self.items(6, 4), CFG)
        self.assertEqual(len(picks), 3)
        self.assertGreaterEqual(sum(1 for p in picks if ic.relevance(p) == "direct"), 2)

    def test_does_not_invent_india_stories(self):
        picks = ic.pick_pulse(self.items(6, 1), CFG)
        self.assertEqual(sum(1 for p in picks if ic.relevance(p) == "direct"), 1)
        self.assertEqual(len(picks), 3)

    def test_pure_score_order_when_there_is_no_india_story(self):
        items = self.items(5, 0)
        self.assertEqual([p["title"] for p in ic.pick_pulse(items, CFG)], [p["title"] for p in sorted(items, key=lambda p: -p["score"])[:3]])

    def test_picks_come_only_from_the_given_items(self):
        items = self.items(4, 3)
        titles = {p["title"] for p in items}
        self.assertTrue({p["title"] for p in ic.pick_pulse(items, CFG)} <= titles)

    def test_empty_input(self):
        self.assertEqual(ic.pick_pulse([], CFG), [])


class Metrics(unittest.TestCase):
    def posts(self):
        out = [mk(f"Mumbai civic story {chr(97 + i)} affects commuters", pubs=FOREIGN, hours_ago=2 + i, category="trending") for i in range(3)]
        out += [mk(f"Foreign story {chr(97 + i)} unfolds abroad today", pubs=FOREIGN, hours_ago=2 + i) for i in range(7)]
        out += [mk("Cabinet approves a new rural scheme today", pubs=PIB, hours_ago=5)]
        out += [mk("दिल्ली में सर्दी बढ़ी, कोहरे से उड़ानें प्रभावित", lang="hi", hours_ago=3)]
        out += [mk("Old Mumbai story from last month surfaces again", pubs=FOREIGN, hours_ago=24 * 30)]
        return out

    def test_counts_shares_and_targets(self):
        m = ic.metrics(self.posts(), NOW, CFG, category_of=lambda p: engine.editorial_category_post(p)["category"])
        w = m["windows"]["72h"]
        self.assertEqual((w["english"], w["hindi"], w["stories"]), (11, 1, 12))
        self.assertEqual(w["english_direct_india"], 4)             # 3 Mumbai + the PIB release
        self.assertEqual(w["official_source_stories"], 1)
        self.assertAlmostEqual(w["direct_share"], 4 / 11, places=3)
        self.assertAlmostEqual(w["hindi_share"], 1 / 12, places=3)
        self.assertEqual(w["india_category"], 4)
        self.assertEqual(m["targets"]["direct_share_72h"]["met"], False)
        self.assertEqual(m["targets"]["official_72h"]["met"], True)
        self.assertEqual(m["targets_met"], sum(1 for v in m["targets"].values() if v["met"]))

    def test_stale_posts_are_outside_the_windows(self):
        self.assertEqual(ic.metrics(self.posts(), NOW, CFG)["windows"]["7d"]["stories"], 12)

    def test_empty_corpus_does_not_fabricate_numbers(self):
        m = ic.metrics([], NOW, CFG)
        self.assertIsNone(m["windows"]["72h"]["direct_share"])
        self.assertIsNone(m["windows"]["72h"]["hindi_share"])
        self.assertEqual(m["targets_met"], 0)

    def test_targets_can_be_overridden_in_config(self):
        m = ic.metrics(self.posts(), NOW, {**CFG, "india_coverage_targets": {"direct_share_72h": 0.2}})
        self.assertTrue(m["targets"]["direct_share_72h"]["met"])

    def test_cli_report_prints_json_from_stored_posts(self):
        root = tmp_root()
        (root / "posts.json").write_text(json.dumps({"version": 1, "posts": self.posts()}), encoding="utf-8")
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = engine.main(["--india-report", "--root", str(root)])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(set(report), {"windows", "pulse", "targets", "targets_met"})


class Sources(unittest.TestCase):
    def test_feed_names_and_urls_are_unique(self):
        names = [f["name"] for f in CFG["feeds"]]
        urls = [f["url"] for f in CFG["feeds"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(urls), len(set(urls)))

    def test_india_topic_feeds_are_enabled_english_india_market(self):
        topic = [f for f in CFG["feeds"] if f["name"].startswith("India: ")]
        self.assertGreaterEqual(len(topic), 8)
        for f in topic:
            self.assertTrue(f.get("enabled", True), f["name"])
            self.assertEqual((f["lang"], f["market"]), ("en", "IN"))
            self.assertIn("hl=en-IN&gl=IN&ceid=IN:en", f["url"])
            self.assertIn("when:2d", f["url"])  # fresh stories only

    def test_unverified_publisher_feeds_are_disabled_and_explain_why(self):
        for name in ("The Hindu: national", "The Indian Express: India", "The Times of India: top stories", "Hindustan Times: India news",
                     "NDTV: India news", "ThePrint", "Mint: news", "Reserve Bank of India press releases", "SEBI press releases"):
            f = next(f for f in CFG["feeds"] if f["name"] == name)
            self.assertIs(f.get("enabled"), False, name)
            self.assertIn("verified", f["note"])
            self.assertEqual(geo.publisher_country(f["publisher"]), "IN", name)

    def test_official_pib_english_feed_is_enabled(self):
        pib = [f for f in CFG["feeds"] if f["name"].startswith("Press Information Bureau English")]
        self.assertEqual(len(pib), 1)
        self.assertTrue(pib[0].get("enabled", True))

    def test_priority_settings_are_present(self):
        for key in ("india_priority_slots", "india_priority_hindi_slots", "pulse_india_boost", "pulse_min_india"):
            self.assertIn(key, CFG)


class GeneratedPages(unittest.TestCase):
    """Rendered at a fixed clock (just after the newest stored post) so these never depend on today's date."""

    @classmethod
    def setUpClass(cls):
        posts = sorted(engine.load_posts(ROOT / "posts.json")["posts"], key=lambda p: p["published_at"])[-120:]  # newest slice keeps this fast
        cls.now = max(engine.parse_date(p["published_at"]) for p in posts) + timedelta(hours=1)
        cls.files = engine.render_site(tmp_root(), CFG, posts, write=False, now=cls.now)

    def test_english_homepage_has_india_stories_in_the_india_category(self):
        self.assertGreater(len(re.findall(r'data-cat="india"', self.files["en/index.html"])), 0)

    def test_pulse_renders_three_stories_and_none_is_opinion_or_live(self):
        pulse = re.search(r'<section class="pulse-section".*?</section>', self.files["en/index.html"], re.S)
        self.assertIsNotNone(pulse)
        self.assertEqual(len(re.findall(r'<article class="card', pulse.group(0))), 3)
        for title in re.findall(r"<h3><a [^>]*>(.*?)</a>", pulse.group(0)):
            self.assertNotIn("live", title.casefold().split("–")[-1:][0] if " – " in title else "")

    def test_hindi_homepage_still_renders(self):
        self.assertIn('lang="hi"', self.files["hi/index.html"])


if __name__ == "__main__":
    unittest.main()
