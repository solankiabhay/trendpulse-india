"""Fresh Hindi stories must be visible to readers (home and country pages) without ever becoming indexable."""
import copy, sys, unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import engine, geo  # noqa: E402
from test_geo import tmp_root  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
ALL = engine.load_posts(ROOT / "posts.json")["posts"]
NOW = max(engine.parse_date(p["published_at"]) for p in ALL) + timedelta(hours=1)


def india(p):
    a = geo.attribute(p)
    return "IN" in a["event_countries"] or "IN" in a["source_countries"]


def fresh(p, hours=2):
    q = copy.deepcopy(p)
    q["published_at"] = q["generated_at"] = (NOW - timedelta(hours=hours)).isoformat()
    return q


HI_BAD_ALL = [p for p in ALL if p["lang"] == "hi" and not engine.indexable(p, CFG) and india(p)]
HI_OK = [p for p in ALL if p["lang"] == "hi" and engine.indexable(p, CFG)]
EN_BAD = next(p for p in ALL if p["lang"] == "en" and not engine.indexable(p, CFG) and engine.valid_post(p))
EN_OK = next(p for p in ALL if p["lang"] == "en" and engine.indexable(p, CFG))
HI_BAD = HI_BAD_ALL[0]


def render(posts, cfg=CFG):
    return engine.render_site(tmp_root(), cfg, posts, write=False, now=NOW)


def head(html): return html.split("</head>")[0]
def rel(p): return p["url"].split("/", 1)[1]


class HindiHomepage(unittest.TestCase):
    def test_fresh_limited_detail_hindi_story_is_listed_in_its_own_section(self):
        home = render([fresh(HI_BAD), fresh(EN_OK)])["hi/index.html"]
        self.assertIn('id="limited"', home)
        self.assertIn(rel(HI_BAD), home)
        self.assertIn("ताज़ा अपडेट (कम विवरण)", home)

    def test_english_home_still_hides_fresh_non_indexable_stories(self):
        home = render([fresh(EN_BAD), fresh(EN_OK)])["en/index.html"]
        self.assertNotIn(rel(EN_BAD), home)
        self.assertNotIn('id="limited"', home)

    def test_switching_the_setting_off_restores_the_old_behaviour(self):
        home = render([fresh(HI_BAD)], {**CFG, "limited_detail_languages": []})["hi/index.html"]
        self.assertNotIn('id="limited"', home)
        self.assertNotIn(rel(HI_BAD), home)

    def test_the_story_page_stays_noindex_and_out_of_the_sitemap(self):
        files = render([fresh(HI_BAD)])
        self.assertIn("noindex", head(files[HI_BAD["url"]]))
        self.assertNotIn(HI_BAD["url"], files["sitemap.xml"])


class HindiCountryPages(unittest.TestCase):
    def test_limited_detail_story_appears_on_its_country_page_which_stays_noindex(self):
        files = render([fresh(HI_BAD)])
        page = files["hi/country/india.html"]
        self.assertIn(rel(HI_BAD), page)
        self.assertIn("noindex", head(page))
        self.assertNotIn("/hi/country/india.html", files["sitemap.xml"])

    def test_limited_detail_stories_never_make_a_country_page_indexable(self):
        bads = [fresh(p, hours=2 + i) for i, p in enumerate(HI_BAD_ALL[:8])]
        self.assertGreaterEqual(len(bads), 5)
        self.assertIn("noindex", head(render(bads)["hi/country/india.html"]))

    def test_setting_off_hides_them_from_country_pages_too(self):
        page = render([fresh(HI_BAD)], {**CFG, "limited_detail_languages": []})["hi/country/india.html"]
        self.assertNotIn(rel(HI_BAD), page)

    def test_every_hindi_country_page_links_to_the_english_page(self):
        files = render([fresh(HI_BAD)])
        for code in geo.FOCUS:
            slug = geo.COUNTRIES[code]["slug"]
            self.assertIn(f'href="../../en/country/{slug}.html"', files[f"hi/country/{slug}.html"])

    def test_english_country_pages_are_unchanged_for_non_indexable_stories(self):
        files = render([fresh(EN_BAD), fresh(EN_OK)])
        for code in geo.FOCUS:
            self.assertNotIn(rel(EN_BAD), files[f"en/country/{geo.COUNTRIES[code]['slug']}.html"])


class SeoSafety(unittest.TestCase):
    def test_no_non_indexable_hindi_page_loses_noindex(self):
        files = render([fresh(HI_BAD)] + [fresh(p, hours=3 + i) for i, p in enumerate(HI_OK)])
        by_url = {p["url"]: p for p in ALL}
        for path, html in files.items():
            if path.startswith("hi/posts/") and "noindex" not in head(html):
                self.assertTrue(engine.indexable(by_url[path], CFG), path)


if __name__ == "__main__":
    unittest.main()
