"""Header, mobile side menu and search/filter bar: markup, accessibility contract and JavaScript helpers."""
import json, re, subprocess, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
PAGES = ["index.html", "en/index.html", "hi/index.html", "en/markets.html", "en/countries.html", "en/about.html", "hi/about.html"]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def node(code, *args):
    out = subprocess.run(["node", "-e", code, *args], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


class SideMenuMarkup(unittest.TestCase):
    def test_every_page_has_a_wired_menu_toggle(self):
        for rel in PAGES:
            h = read(rel)
            self.assertIn('<script>document.documentElement.classList.add("js")</script>', h, rel)
            self.assertRegex(h, r'<script src="(?:\.\./)*assets/nav\.js" defer></script>', rel)
            toggle = re.search(r'<button type="button" class="nav-toggle"[^>]*>', h)
            self.assertIsNotNone(toggle, rel)
            self.assertIn('aria-expanded="false"', toggle.group(0))
            target = re.search(r'aria-controls="([^"]+)"', toggle.group(0)).group(1)
            self.assertEqual(h.count(f'id="{target}"'), 1, rel)  # the controlled drawer exists exactly once
            self.assertIn('class="drawer-overlay" hidden', h)

    def test_drawer_contains_every_primary_link_language_switch_and_close_button(self):
        h = read("en/index.html")
        drawer = re.search(r'<nav class="primary-nav" id="site-drawer".*?</nav>', h, re.S).group(0)
        for label in ("Home", "English", "Countries", "Markets", "About"):
            self.assertIn(f">{label}</a>", drawer)
        self.assertIn('class="drawer-close"', drawer)
        self.assertIn('class="drawer-lang"', drawer)
        self.assertIn("Contact", drawer)

    def test_hindi_page_uses_hindi_menu_labels(self):
        h = read("hi/index.html")
        self.assertIn("मेन्यू", h)
        self.assertIn("मेन्यू बंद करें", h)
        self.assertIn('aria-label="भाषा"', h)

    def test_language_links_are_real_links_with_current_state(self):
        en, hi = read("en/index.html"), read("hi/index.html")
        self.assertRegex(en, r'class="utility-lang"><a href="\.\./en/index\.html|class="utility-lang"><a href="en/index\.html|class="utility-lang"><a href="[^"]*en/index\.html"[^>]*aria-current="true"')
        self.assertRegex(en, r'hreflang="en" lang="en" aria-current="true">ENGLISH')
        self.assertRegex(hi, r'hreflang="hi" lang="hi" aria-current="true">हिंदी')

    def test_active_nav_item_matches_the_current_section(self):
        for rel, label in (("en/index.html", "English"), ("hi/index.html", "हिंदी"), ("en/markets.html", "Markets"), ("en/countries.html", "Countries")):
            nav = re.search(r'<nav class="primary-nav".*?<ul>(.*?)</ul>', read(rel), re.S).group(1)
            current = re.findall(r'<a [^>]*aria-current=page[^>]*>([^<]+)</a>', nav)
            self.assertEqual(current, [label], rel)

    def test_search_shortcut_link_targets_the_search_field(self):
        h = read("en/markets.html")
        self.assertIn('href="../en/index.html#story-search"', h)
        self.assertIn('id="story-search"', read("en/index.html"))


class SearchBarMarkup(unittest.TestCase):
    def setUp(self):
        self.h = read("en/index.html")
        self.bar = re.search(r'<div class="category-search">.*?</div>', self.h, re.S).group(0)

    def test_field_is_labelled_and_has_clear_button_and_shortcut_hint(self):
        self.assertIn('<label class="sr" for="story-search">', self.bar)
        self.assertIn('id="story-search" type="search"', self.bar)
        self.assertIn('class="search-clear"', self.bar)
        self.assertIn('<kbd class="search-hint" aria-hidden="true">/</kbd>', self.bar)

    def test_no_interactive_control_is_nested_inside_a_label(self):
        for label in re.findall(r"<label.*?</label>", self.h, re.S):
            self.assertNotIn("<button", label)

    def test_status_region_is_live_and_categories_keep_their_contract(self):
        self.assertRegex(self.h, r'<p id="search-status"[^>]*role="status"[^>]*aria-live="polite"')
        self.assertIn('id="categories"', self.h)
        self.assertIn('data-cat="all"', self.h)


class JavaScriptHelpers(unittest.TestCase):
    def test_both_scripts_parse(self):
        for f in ("assets/nav.js", "assets/app.js"):
            self.assertEqual(subprocess.run(["node", "--check", str(ROOT / f)], capture_output=True).returncode, 0, f)

    def test_counts_deduplicate_stories_that_appear_in_two_sections(self):
        r = node("const a=require(process.argv[1]);const i=[{id:'1',cat:'india',text:'Budget session'},{id:'1',cat:'india',text:'Budget session'},"
                 "{id:'2',cat:'world',text:'Budget talks abroad'},{id:'3',cat:'india',text:'Cricket'}];"
                 "console.log(JSON.stringify([a.counts(i,''),a.counts(i,'budget')]))", str(ROOT / "assets/app.js"))
        self.assertEqual(r, [{"all": 3, "india": 2, "world": 1}, {"all": 2, "india": 1, "world": 1}])

    def test_matches_contract_is_unchanged(self):
        r = node("const a=require(process.argv[1]);console.log(JSON.stringify([a.matches({cat:'india',text:'x'},'world',''),"
                 "a.matches({cat:'india',text:'Budget'},'all','bud'),a.matches({cat:'india',text:'Budget'},'india','xyz')]))", str(ROOT / "assets/app.js"))
        self.assertEqual(r, [False, True, False])

    def test_drawer_script_handles_escape_focus_trap_and_inert(self):
        js = read("assets/nav.js")
        for needle in ("Escape", "'Tab'", "inert", "aria-expanded", "returnFocus"):
            self.assertIn(needle, js)


class StylesheetContract(unittest.TestCase):
    def test_drawer_is_progressive_enhancement_and_respects_reduced_motion(self):
        css = read("assets/style.css")
        self.assertIn("html.js .primary-nav {", css)
        self.assertIn("html.js .nav-toggle { display: inline-flex; }", css)  # without JS the plain link list stays
        self.assertIn("prefers-reduced-motion: reduce", css)
        self.assertIn(".cat-btn[aria-current=true] { background: var(--orange-dark)", css)  # pre-existing contract


if __name__ == "__main__":
    unittest.main()
