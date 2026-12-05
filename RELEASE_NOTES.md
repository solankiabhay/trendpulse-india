# Release notes

## Global news intelligence (December 2026)
- New `geo.py`: separate Source country / Event country / Trending in attribution with evidence; publisher registry; place-name inference.
- New country hub and six country pages (English and Hindi), card labels, homepage "Explore by country" strip, stories trending in several countries.
- New story-intelligence panel on articles (evidence-only) and `trends.html` (week-over-week, real data, honest "not enough data").
- Pipeline: cross-feed clustering, Trends-market signals kept on duplicates, direct publisher feeds with per-feed `publisher`/`country`/`market`.
- 22 new feeds in `config.json` (BBC disabled by default; none verified from the build sandbox).
- 39 new tests (237 total).

## SEO overhaul (December 2026)
- Fixed: `INFO["en"]["about"]` held the Hindi About text and `INFO["hi"]["about"]` the old short text (swapped by the "Refresh Hindi About page" commit). The next scheduled run would have published Hindi on the English About page. Both pages now regenerate to exactly the previously committed content.
- Fixed: 35 English-labelled digests written in Spanish, French, Italian, German, Dutch, Portuguese or Turkish and 5 betting-promotion digests were unpublished (copies kept in `unpublished.json`); new intake and render gates prevent them from returning.
- New: unique home/language metadata, original article descriptions, `summary_large_image` with a branded fallback image, author and RSS discovery metadata.
- New: `Organization`/`WebSite` schema, `Article` (instead of `NewsArticle`) with author, publisher logo, url, second-precision dates and a real two-level breadcrumb.
- New: `en/feed.xml`, `hi/feed.xml`; sitemap `lastmod` on listing pages.
- New: static market reference-rate pages and `en/market-data.json` (free provider, fetched during the normal run; stored under `en/` so the existing workflow commits it).
- Tests: 28 new SEO tests; the test helper no longer leaks a full copy of `assets/` per test into `/tmp`.

# Release 1.2.0
- Thin digests (fewer than 3 publishers and under 160 chars of summary) are now `noindex` and left out of the sitemap.
- Feed teaser debris ("Read more at: ...", URLs, mid-word cuts) is cleaned, including in already-stored posts.
- Fixed: the language check only detected Devanagari, so Telugu/Malayalam/Gujarati titles were accepted as English. Now enforced per script.
- New: `--unpublish ID` and an `unpublish_ids` input on the Auto Blog workflow; removed posts are backed up in `unpublished.json`.
- Auto Blog now regenerates pages from stored posts before running tests.
- Tests: 68 -> 74.

# Release 1.1.0 (previous)
- Article pages restructured: What happened / What each source reports (publisher + link) / What is not confirmed, in English and Hindi.
- Thin topics now go to `review.json` (7-day expiry) instead of being dropped; `--list-review` and `--approve ID` added.
- No invented background or facts: sections only contain what feeds actually provide.
- Tests: 61 -> 68.

# Release 1.0.0 (previous)
Initial from-scratch build (no prior project files were provided).
- Pipeline: RSS/Atom + Google Trends parsing, XXE/entity-bomb rejection, retries with timeouts, quality gate, dedupe, atomic writes.
- Site: bilingual home/English/Hindi pages, search + category filter, About/Contact/Privacy/Editorial pages, sitemap, robots, canonicals, hreflang, JSON-LD Article.
- Automation: `auto-blog.yml` (4x daily IST, concurrency-safe, minimal permissions, Pages deploy), `ci.yml`.
- Fixed during build: temp-file permissions (0600 → 0644) on generated files; JSON-LD now escapes `<`, `>`, `&`.
- Placeholders you must replace: `site_url`, `contact_email` in `config.json`.
