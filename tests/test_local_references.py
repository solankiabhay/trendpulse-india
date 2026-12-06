"""Every local file a generated page points to must exist (images, stylesheets, scripts, internal pages)."""
import re, sys, unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ATTR = re.compile(r'<(?:img|script|source)\b[^>]*?\bsrc="([^"]+)"|<link\b[^>]*?\bhref="([^"]+)"|<a\b[^>]*?\bhref="([^"]+)"', re.I)


def pages():
    skip = {"tests", "assets"}
    for f in sorted(ROOT.rglob("*.html")):
        rel = f.relative_to(ROOT)
        if skip & set(rel.parts) or rel.name.startswith("google"):
            continue
        yield f


def local_targets(html):
    for m in ATTR.finditer(html):
        ref = next(g for g in m.groups() if g)
        if ref.startswith(("http://", "https://", "mailto:", "tel:", "data:", "#", "javascript:", "//")):
            continue
        yield urlsplit(ref).path


class LocalReferences(unittest.TestCase):
    def test_no_generated_page_references_a_missing_local_file(self):
        missing = {}
        for f in pages():
            for target in local_targets(f.read_text(encoding="utf-8")):
                resolved = (f.parent / unquote(target)).resolve() if target else f
                if resolved.is_dir():
                    resolved = resolved / "index.html"
                if not resolved.exists():
                    missing.setdefault(str(f.relative_to(ROOT)), []).append(target)
        sample = {k: v[:2] for k, v in list(missing.items())[:5]}
        self.assertEqual(len(missing), 0, f"{len(missing)} pages reference missing files, e.g. {sample}")

    def test_article_hero_images_resolve_from_two_levels_deep(self):
        checked = 0
        for f in list(ROOT.glob("*/posts/*.html"))[:400]:
            for src in re.findall(r'<figure class="post-hero"><img src="([^"]+)"', f.read_text(encoding="utf-8")):
                checked += 1
                self.assertTrue((f.parent / src).resolve().exists(), f"{f.name}: {src}")
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
