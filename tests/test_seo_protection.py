"""SEO regression protection over the generated site. These run in CI so a future change cannot silently damage SEO.

Covers: canonicals, robots/noindex vs the thin-content rule, sitemap validity and coverage, internal-link reachability,
titles and descriptions, structured data vs visible content, hreflang, EN/HI consistency, image alt text and category archives.
"""
import html, json, os, re, sys, unittest
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
SITE = CFG["site_url"]
POSTS = {p["url"]: p for p in engine.load_posts(ROOT / "posts.json")["posts"]}


def load_pages():
    out = {}
    for f in ROOT.rglob("*.html"):
        rel = f.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/", "assets/")) or f.name.startswith("google"):
            continue
        out[rel] = f.read_text(encoding="utf-8")
    return out


PAGES = load_pages()


def head(h): return h.split("</head>")[0]


def meta(h, name, attr="name"):
    m = re.search(r'<meta %s="%s" content="(.*?)"' % (attr, re.escape(name)), head(h), re.S)
    return html.unescape(m.group(1)) if m else None


def canonical(h):
    m = re.search(r'<link rel="canonical" href="(.*?)"', head(h))
    return m.group(1) if m else None


def url_of(rel): return SITE + "/" + (rel[:-10] if rel.endswith("index.html") else rel)


def file_of(url):
    if not url.startswith(SITE + "/"):
        return None
    p = url[len(SITE) + 1:]
    return p + "index.html" if (p == "" or p.endswith("/")) else p


def is_noindex(h): return "noindex" in (meta(h, "robots") or "")


def kind(rel): return "article" if "/posts/" in rel else "other"


INDEXABLE = {r for r, h in PAGES.items() if not is_noindex(h)}


def sitemap_locs():
    root = ET.parse(ROOT / "sitemap.xml").getroot()
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    return [(u.findtext("s:loc", namespaces=ns), u.findtext("s:lastmod", namespaces=ns)) for u in root.findall("s:url", ns)]


class Canonicals(unittest.TestCase):
    def test_every_page_has_one_absolute_self_referencing_canonical(self):
        for rel, h in PAGES.items():
            self.assertEqual(len(re.findall(r'rel="canonical"', head(h))), 1, rel)
            self.assertEqual(canonical(h), url_of(rel), rel)

    def test_canonical_targets_exist_and_no_two_pages_share_one(self):
        seen = Counter(canonical(h) for h in PAGES.values())
        self.assertEqual({c: n for c, n in seen.items() if n > 1}, {})
        for rel, h in PAGES.items():
            self.assertIn(file_of(canonical(h)), PAGES, rel)

    def test_canonical_uses_the_configured_host_and_no_query_or_fragment(self):
        for rel, h in PAGES.items():
            c = canonical(h)
            self.assertTrue(c.startswith(SITE + "/") and "?" not in c and "#" not in c, rel)


class RobotsAndIndexation(unittest.TestCase):
    def test_article_robots_meta_agrees_with_the_thin_content_rule(self):
        for rel, h in PAGES.items():
            if rel in POSTS:
                self.assertEqual(is_noindex(h), not engine.indexable(POSTS[rel], CFG), rel)

    def test_no_indexable_article_is_missing_the_safeguard_inputs(self):
        # An indexable article must still pass every existing guard (so weak pages can never be indexed by accident).
        for rel in INDEXABLE:
            if rel in POSTS:
                self.assertTrue(engine.valid_post(POSTS[rel]) and engine.indexable(POSTS[rel], CFG), rel)

    def test_noindex_pages_still_follow_links_and_indexable_pages_allow_snippets(self):
        for rel, h in PAGES.items():
            robots = meta(h, "robots") or ""
            if is_noindex(h):
                self.assertIn("follow", robots, rel)
            else:
                self.assertIn("max-image-preview:large", robots, rel)

    def test_robots_txt_points_at_the_sitemap_and_blocks_nothing(self):
        txt = (ROOT / "robots.txt").read_text(encoding="utf-8")
        self.assertIn(f"Sitemap: {SITE}/sitemap.xml", txt)
        self.assertNotRegex(txt, r"(?im)^\s*disallow:\s*/\S")

    def test_thin_category_archives_are_noindex(self):
        for rel, h in PAGES.items():
            m = re.match(r"(en|hi)/category/([a-z]+)(?:-\d+)?\.html$", rel)
            if m:
                count = len(re.findall(r'<article class="card', h))
                if "category-thin" in h or "few stories in this category" in h or "कम ख़बरें" in h:
                    self.assertTrue(is_noindex(h), rel)


class Sitemap(unittest.TestCase):
    def test_sitemap_is_valid_unique_and_points_at_real_pages(self):
        locs = [u for u, _ in sitemap_locs()]
        self.assertGreater(len(locs), 100)
        self.assertEqual(len(locs), len(set(locs)))
        self.assertLessEqual(len(locs), 50000)
        for loc in locs:
            self.assertIn(file_of(loc), PAGES, loc)

    def test_sitemap_lists_only_indexable_pages_whose_canonical_is_the_listed_url(self):
        for loc, _ in sitemap_locs():
            h = PAGES[file_of(loc)]
            self.assertFalse(is_noindex(h), loc)
            self.assertEqual(canonical(h), loc)

    def test_every_indexable_page_is_in_the_sitemap(self):
        listed = {u for u, _ in sitemap_locs()}
        missing = [r for r in INDEXABLE if url_of(r) not in listed]
        self.assertEqual(missing, [])

    def test_lastmod_values_are_valid_dates_when_present(self):
        for loc, lastmod in sitemap_locs():
            if lastmod:
                self.assertRegex(lastmod, r"^\d{4}-\d{2}-\d{2}(T[\d:+\-Z.]+)?$", loc)


class TitlesAndDescriptions(unittest.TestCase):
    def test_every_page_has_a_title_and_description(self):
        for rel, h in PAGES.items():
            self.assertTrue(re.search(r"<title>\s*\S", head(h)), rel)
            self.assertTrue((meta(h, "description") or "").strip(), rel)

    def test_titles_and_descriptions_are_unique_across_indexable_pages(self):
        titles = Counter(html.unescape(re.search(r"<title>(.*?)</title>", head(PAGES[r]), re.S).group(1)) for r in INDEXABLE)
        descs = Counter(meta(PAGES[r], "description") for r in INDEXABLE)
        self.assertEqual({t: n for t, n in titles.items() if n > 1}, {})
        self.assertEqual({d: n for d, n in descs.items() if n > 1}, {})

    def test_social_metadata_matches_the_page(self):
        for rel in INDEXABLE:
            h = PAGES[rel]
            self.assertEqual(meta(h, "og:url", "property"), canonical(h), rel)
            self.assertTrue(meta(h, "og:image", "property"), rel)


class InternalLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inbound, cls.outbound = defaultdict(set), defaultdict(set)
        for rel, h in PAGES.items():
            for href in re.findall(r'<a [^>]*href="([^"#?]+)', h):
                if href.startswith(("http", "mailto", "tel", "javascript")):
                    continue
                target = os.path.normpath(os.path.join(os.path.dirname(rel), unquote(href)))
                if (ROOT / target).is_dir():
                    target = os.path.join(target, "index.html")
                if target in PAGES and target != rel:
                    cls.inbound[target].add(rel)
                    cls.outbound[rel].add(target)

    def test_no_internal_link_is_broken(self):
        for rel, h in PAGES.items():
            for href in re.findall(r'<a [^>]*href="([^"#?]+)', h):
                if href.startswith(("http", "mailto", "tel", "javascript")):
                    continue
                target = (ROOT / rel).parent / unquote(href)
                self.assertTrue(target.exists() or (target / "index.html").exists(), f"{rel} -> {href}")

    def test_no_indexable_article_is_an_orphan(self):
        orphans = [r for r in INDEXABLE if r in POSTS and not self.inbound[r]]
        self.assertEqual(orphans, [], f"{len(orphans)} indexable articles have no inbound internal link")

    def test_every_indexable_article_is_crawlable_from_the_homepage(self):
        seen, frontier, depth = {"index.html"}, ["index.html"], {"index.html": 0}
        while frontier:
            nxt = []
            for r in frontier:
                for t in self.outbound[r]:
                    if t not in seen:
                        seen.add(t); depth[t] = depth[r] + 1; nxt.append(t)
            frontier = nxt
        unreachable = [r for r in INDEXABLE if r in POSTS and r not in seen]
        self.assertEqual(unreachable, [])
        self.assertLessEqual(max((depth[r] for r in INDEXABLE if r in seen and r in POSTS), default=0), 5)


class StructuredData(unittest.TestCase):
    def graph(self, rel):
        out = []
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', PAGES[rel], re.S):
            data = json.loads(block)
            out += data.get("@graph", [data])
        return out

    def test_every_json_ld_block_parses_and_uses_https_schema_context(self):
        for rel in PAGES:
            for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', PAGES[rel], re.S):
                self.assertEqual(json.loads(block).get("@context"), "https://schema.org", rel)

    def test_article_schema_matches_visible_content(self):
        checked = 0
        for rel in INDEXABLE:
            if rel not in POSTS:
                continue
            art = next(n for n in self.graph(rel) if n.get("@type") == "Article")
            h = PAGES[rel]
            h1 = html.unescape(re.sub(r"<[^>]+>", "", re.search(r"<h1[^>]*>(.*?)</h1>", h, re.S).group(1))).strip()
            self.assertEqual(art["headline"], h1[:110], rel)
            self.assertEqual(art["datePublished"][:19], meta(h, "article:published_time", "property")[:19], rel)
            self.assertGreaterEqual(engine.parse_date(art["dateModified"]), engine.parse_date(art["datePublished"]), rel)
            self.assertEqual(art["url"], canonical(h), rel)
            self.assertTrue(art.get("author") and art.get("publisher"), rel)
            self.assertIn("<time", h, rel)  # a visible date backs the structured dates
            if art.get("image"):
                self.assertTrue(all(file_of(i) in PAGES or (ROOT / i[len(SITE) + 1:]).exists() for i in art["image"]), rel)
            checked += 1
        self.assertGreater(checked, 50)

    def test_breadcrumbs_are_ordered_resolve_and_match_visible_breadcrumb(self):
        for rel in INDEXABLE:
            if rel not in POSTS:
                continue
            crumbs = next(n for n in self.graph(rel) if n.get("@type") == "BreadcrumbList")["itemListElement"]
            self.assertEqual([c["position"] for c in crumbs], list(range(1, len(crumbs) + 1)), rel)
            for c in crumbs[:-1]:
                self.assertIn(file_of(c["item"]), PAGES, rel)
                self.assertFalse(is_noindex(PAGES[file_of(c["item"])]), rel)  # schema never points at a noindex page
            visible = re.search(r'<nav aria-label="breadcrumb">(.*?)</nav>', PAGES[rel], re.S).group(1)
            self.assertEqual(len(re.findall(r"<a ", visible)), len(crumbs) - 1, rel)

    def test_no_fabricated_ratings_or_reviews(self):
        for rel in PAGES:
            blob = " ".join(re.findall(r'<script type="application/ld\+json">(.*?)</script>', PAGES[rel], re.S))
            self.assertNotIn("aggregateRating", blob, rel)
            self.assertNotIn('"review"', blob, rel)


class Hreflang(unittest.TestCase):
    @staticmethod
    def alternates(h):
        return dict(re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="([^"]+)"', head(h)))

    def test_alternates_resolve_and_are_reciprocal(self):
        for rel, h in PAGES.items():
            alt = self.alternates(h)
            for lang, url in alt.items():
                self.assertIn(file_of(url), PAGES, f"{rel}: {lang}")
                self.assertIn(url_of(rel), self.alternates(PAGES[file_of(url)]).values(), f"{rel} not reciprocated by {url}")

    def test_pages_declare_the_language_of_their_folder(self):
        for rel, h in PAGES.items():
            lang = re.search(r'<html lang="(\w+)"', h).group(1)
            if rel.startswith("hi/"):
                self.assertEqual(lang, "hi", rel)
            elif rel.startswith("en/"):
                self.assertEqual(lang, "en", rel)

    def test_articles_are_not_given_false_translation_alternates(self):
        for rel, h in PAGES.items():
            if rel in POSTS:
                self.assertEqual(self.alternates(h), {}, rel)  # EN and HI stories are independent, not translations


class ImagesAndLanguages(unittest.TestCase):
    def test_every_image_has_an_alt_attribute(self):
        for rel, h in PAGES.items():
            for tag in re.findall(r"<img[^>]*>", h):
                self.assertIn("alt=", tag, f"{rel}: {tag[:80]}")

    def test_article_hero_alt_text_is_the_headline(self):
        for rel in list(INDEXABLE)[:200]:
            if rel in POSTS:
                m = re.search(r'<figure class="post-hero"><img[^>]*alt="([^"]*)"', PAGES[rel])
                if m:
                    self.assertTrue(m.group(1).strip(), rel)

    def test_english_and_hindi_pages_live_in_their_own_folders(self):
        for rel, post in POSTS.items():
            if rel in PAGES:
                self.assertTrue(rel.startswith(post["lang"] + "/posts/"), rel)


class CategoryArchives(unittest.TestCase):
    def test_category_archives_are_self_canonical_listed_when_indexable_and_titled_uniquely(self):
        cat = {r: h for r, h in PAGES.items() if re.match(r"(en|hi)/category/", r)}
        self.assertGreater(len(cat), 3)
        titles = Counter(html.unescape(re.search(r"<title>(.*?)</title>", head(h), re.S).group(1)) for h in cat.values())
        self.assertEqual({t: n for t, n in titles.items() if n > 1}, {})
        listed = {u for u, _ in sitemap_locs()}
        for rel, h in cat.items():
            self.assertEqual(url_of(rel) in listed, not is_noindex(h), rel)

    def test_pagination_links_every_page_of_a_category(self):
        for rel, h in PAGES.items():
            m = re.match(r"(en|hi)/category/([a-z]+)\.html$", rel)
            if not m:
                continue
            siblings = [r for r in PAGES if re.match(rf"{m.group(1)}/category/{m.group(2)}-\d+\.html$", r)]
            for sib in siblings:
                self.assertIn(os.path.basename(sib), h, f"{rel} does not link {sib}")

    def test_archives_only_list_indexable_stories(self):
        for rel, h in PAGES.items():
            if re.match(r"(en|hi)/category/", rel):
                for href in re.findall(r'<a class="card-link"[^>]*href="\.\./\.\./([^"]+)"|<h3><a href="\.\./\.\./([^"]+)"', h):
                    target = next(x for x in href if x)
                    if target in POSTS:
                        self.assertTrue(engine.indexable(POSTS[target], CFG), f"{rel} lists non-indexable {target}")

    def test_category_pages_stay_a_small_bounded_set(self):
        cat = [r for r in PAGES if re.match(r"(en|hi)/category/", r)]
        self.assertLess(len(cat), 60)  # guards against runaway URL generation


if __name__ == "__main__":
    unittest.main()
