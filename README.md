# TrendPulse India

Bilingual (English / हिंदी) trending-topics site. A Python pipeline reads public RSS feeds, applies a
content-quality gate, and writes **source-linked digests** as static HTML. Hosted on GitHub Pages;
GitHub Actions runs a lightweight breaking-news publisher every five minutes against a bounded set of Google Trends, publisher and official market/regulator feeds. Eligible English stories publish automatically only after the existing source, freshness, duplicate and editorial quality checks. The full bilingual content refresh runs every six hours; the optional Trend Radar remains a manual review-queue scanner. The workflow can use a free offline Argos English→Hindi
model to prepare Hindi editions of stories discovered in India and international feeds. Because machine
translation can distort names, context or meaning, translated editions are now held in the manual review
queue and are never auto-published. Native Hindi feed stories continue through the normal publication
quality gate. Reviewers see the original English headline and source links alongside the translated draft.
No paid translation API or database is required. For local runs, install requirements-translation.txt
to enable the same offline translation.

**What the articles are:** automatic digests of headlines and feed summaries, each linking to the original
publishers. They are not original reporting and are labelled as unverified on every page. The pipeline never
invents sources, dates, quotes, statistics or authors. Thin digests without a substantive summary are kept out of the public home/language listings, marked `noindex,follow`, and excluded from the XML sitemap. Their direct URLs remain accessible and can reappear in listings after a later refresh adds a substantive summary.

## Layout
| Path | Purpose |
|---|---|
| `engine.py` | feed fetch/parse, quality gate, dedupe, safe JSON writes, HTML/sitemap/robots rendering |
| `config.json` | site URL, contact email, thresholds, feed list |
| `posts.json` / `published.json` / `review.json` | article store / publication history / thin topics waiting for your review (committed by the workflow) |
| `index.html`, `en/`, `hi/` | **generated** pages (do not hand-edit; edit `engine.py`) |
| `assets/style.css`, `assets/app.js` | hand-written styles; search + category filter (no network requests) |
| `tests/` | Unit/integration tests plus shared static HTML checks (mocked network) |
| `intelligence/` | India-first competitor metadata audit and Search Console CSV opportunity analysis |
| `data/competitor_snapshots.json` | Daily public homepage metadata snapshots; not audience estimates |
| `.github/workflows/ci.yml`, `auto-blog.yml` | CI; scheduled pipeline + Pages deploy |

## Before first deploy (required edits)
1. `config.json` → `site_url`: `https://trendpulseindia.com` (no trailing slash). Canonicals, hreflang, feeds and both XML sitemaps use this production origin.
2. `config.json` → `contact_email`: a real address (shown on the Contact pages).
3. Run `python engine.py --render-only` and commit the regenerated files (CI fails if generated files are stale).

## Local use
The core pipeline and tests use Python's standard library. To enable optional offline English→Hindi translation locally, install `requirements-translation.txt` as well:
```bash
pip install -r requirements.txt -r requirements-translation.txt
```

```
python -m unittest discover -s tests -v     # all tests, no internet needed
python engine.py --dry-run                   # fetch live feeds, evaluate, write nothing
python engine.py                             # fetch, publish, regenerate pages
python engine.py --render-only               # regenerate pages from posts.json
python engine.py --check                     # fail if generated files are out of date
python -m http.server 8000                   # preview at http://localhost:8000/
```
Exit codes: `0` ok · `2` every feed failed (nothing written; workflow fails visibly) · `3` bad config.

## Deploy (GitHub Pages)
1. Create a GitHub repo, push this folder to branch `main`.
2. Settings → Pages → **Source: GitHub Actions**.
3. Settings → Actions → General → Workflow permissions: allow **Read and write** (the workflow also declares its own minimal permissions).
4. Actions → **Auto Blog** → *Run workflow*. This runs tests, the pipeline, commits any new posts, and deploys.
5. After the run, check the GitHub Pages `pages build and deployment` workflow. If no digest from the last 72 hours passes the quality gate, the page explains that and shows older qualifying coverage separately.

Schedule: `fast-publish.yml` checks selected breaking-news feeds every five minutes and publishes eligible English stories. `auto-blog.yml` runs the full bilingual refresh every six hours. `trend-radar.yml` is an optional manual queue-only scanner; it does not publish. GitHub may delay or coalesce scheduled runs, so neither cadence is a guaranteed delivery SLA.
GitHub may delay scheduled runs, and disables schedules on repos with no activity for 60 days (re-enable under Actions).
A normal push to `main` refreshes stored summaries; the fast publisher checks selected feeds every five minutes, while the full bilingual refresh runs every six hours. Generated content is committed to `main`, and GitHub Pages' built-in deployment workflow publishes it. Workflow-bot commits use `[skip ci]` to avoid CI loops. The home and language listings show only items published in the last 72 hours. Older qualifying digests remain under a separately labelled “Earlier coverage” archive, rather than being presented as current news.

Custom domain: `trendpulseindia.com` is the production domain. The repository root `CNAME` file must contain `trendpulseindia.com`; configure the apex A/AAAA records and optional `www` CNAME at your domain registrar using GitHub Pages' current DNS instructions, then verify the domain in GitHub → Settings → Pages. DNS changes must be completed at the registrar.
Search Console: add the property, submit `<site_url>/sitemap.xml`. Indexing and ranking are not guaranteed.

## Article structure and manual review
Each article page has: **What happened** (headline plus the feed's own summary, if it has one) → **What each source reports**
(publisher name + link to the original report) → **What is not confirmed** (states that only headlines/short summaries were
available, flags single-publisher topics, and flags sources whose wording differs). There is deliberately **no "Background" or
"Key facts" section**: feeds do not supply them, and the pipeline will not invent them. Real background needs full-text sources
or an optional LLM/human step, which this release does not include.

Topics rejected *only* for being too thin (fewer than 2 publishers and little summary text) are saved in `review.json`
instead of being dropped. Machine-translated Hindi drafts are also saved there with the reason
`machine_translation_review`; they are not published until a person checks the Hindi wording against the
original headline and source reports. The review record retains the original English headline, market and
translation disclosure when approved. Entries expire after 7 days; the pipeline adds at most 20 new review
items per run and caps the saved queue at 100 items, so noisy feeds cannot grow it without bound. To publish
one after checking its sources yourself. Locally:
```
python engine.py --list-review
python engine.py --approve en-1234567890
git add -A && git commit -m "Approve reviewed topic" && git push
```
Or use the one-step approval issue: comment on [TrendPulse approvals](https://github.com/solankiabhay/trendpulse-india/issues/231) with `/approve id-one id-two`. Only the repository owner can trigger it. The workflow rechecks each candidate, generates the pages and sitemaps, commits the result, and starts deployment. The older Auto Blog workflow-dispatch method remains available as a fallback. Check the original English headline and linked sources in `review.json` before approving a machine-translated Hindi draft.

## Search-engine hygiene
- **Discovery and indexing rule:** a digest appears in public home/language listings and is offered to search engines only if its source summary is substantive (160+ characters and not generic boilerplate). Thin digests are hidden from public listings, marked `noindex,follow`, and excluded from `sitemap.xml`; their direct URLs remain accessible and may reappear after enrichment. Machine-translated Hindi editions also remain `noindex` and out of listings/sitemaps until a person approves the translation. Publisher count alone does not qualify a thin digest.
  Listing pages are always indexable. This lowers the risk of the site being judged as thin auto-generated content. It does not promise rankings.
- **Teaser clean-up:** "Read more at: <url>" lines, tracking URLs and mid-word cuts (`..`) are removed from feed text, including text stored earlier.
- **Language gate:** English posts must be mostly Latin script and Hindi posts mostly Devanagari. Other scripts (Telugu, Gujarati, ...) are rejected. English posts that are written in another Latin-script language (Spanish, French, Italian, German, Dutch, Portuguese, Turkish) are also rejected, based on common function words in the title and the first 300 characters of the summary. The check is deliberately conservative: it does not flag English text that merely contains foreign names.
- **Promotion gate:** betting/affiliate promotion (referral or promo codes, sportsbook and "best bets" pages) is rejected at intake and never rendered.
- **Metadata:** every page has a unique title and description, canonical URL, Open Graph and Twitter tags (`summary_large_image`, with `assets/og-default.png` as the fallback image), author, theme colour and RSS discovery links. Article descriptions are built from our own wording (headline, publishers, date), not from a copied publisher teaser.
- **Structured data (JSON-LD):** `Organization` (with logo) and `WebSite` on listing pages, `Article` + `BreadcrumbList` on digests, `Dataset` on the market hub. Digests are labelled `Article`, not `NewsArticle`, because they are automated source-linked digests and not original reporting. `dateModified` is the last regeneration time, never earlier than `datePublished`.
- **RSS:** `en/feed.xml` and `hi/feed.xml` list the 30 newest indexable digests (deterministic output, no wall-clock values).

## Country intelligence (India, USA, UK, Canada, Australia, UAE)
Every story carries three **separate** country labels (`geo.py`), derived from evidence and never merged:

| Label | Question | How it is determined |
|---|---|---|
| **Source country** | Where is the publisher based? | Curated publisher registry (`geo.PUBLISHER_COUNTRY`) or a country-specific domain. Aggregator links never decide it; unknown publishers stay unknown (about 60% of current publisher mentions are classified). |
| **Event country** | Where did it happen? | Place names (countries, cities, institutions) in the headline and summary, with extra weight for "in/at <place>". Inference, shown as such; may be empty. It never falls back to the source country. |
| **Trending in** | Where is attention measurable? | Only with evidence: the story came from that country's Google Trends feed (`trend_markets`), or at least two publishers based there reported it. The evidence is listed on the article. |

Pages: `en|hi/countries.html` (hub), `en|hi/country/<slug>.html` (trending / events / local publishers / earlier coverage) and a labelled `geo-line` on every card. Country pages with fewer than 2 fresh stories (or `country_page_min_items` stories in total) are `noindex` and left out of the sitemap.

**Sources.** `config.json` lists direct publisher feeds (Guardian, Sky News, NPR, CBC, Global News, ABC Australia; BBC is disabled by default because its RSS terms are non-commercial), plus Google News country editions for the US, UK, Canada, Australia and UAE. These regional editions widen discovery; their `market` value is a feed-selection label, not proof that a story is trending in that country. Only Google Trends feeds add the explicit `trend_markets` evidence used for the “Trending in” label. Feeds carry `publisher`, `country` and `market`. Check the first Auto Blog run's `feeds_failed`, review each publisher's RSS terms before monetising, and disable any feed with `"enabled": false`.

**Corroboration.** `cluster_candidates` merges the same story arriving from different feeds (same language, Jaccard >= `cluster_similarity` and >= `cluster_min_shared_tokens` shared words), unions the sources and Trends markets, and keeps the longest summary. A duplicate of an already published story still records any new Trends market (`attach_geo_signals`). Note: `min_sources` in the config is declared but not enforced; single-source digests are still allowed when flagged (existing, tested behaviour).

**Story intelligence panel** (article pages) is built only from the collected sources: cross-border reach, details shared by two or more publishers, figures reported by one publisher only, cautious wording, and next steps *only if a source states them*. It adds no facts or analysis of its own, and says so. Genuine "why it matters / global impact" analysis needs an editorial or grounded-LLM layer that does not exist yet.

## Trend intelligence
`en|hi/trends.html` compares the last 7 days with the 7 days before, by country, category and recurring keyword, from real publication timestamps in `posts.json`. States (Emerging / Rising / Declining / Steady / Not enough data) follow documented thresholds (`trend_state`); with fewer than 10 stories in the windows the page is `noindex` and shows no states. It measures TrendPulse's own published coverage, not search volume.

## Category archives and SEO protection
`{lang}/category/<category>.html` (paginated `-2`, `-3`, ...) list the indexable stories of one category so every indexable article has a
crawlable internal link. Categories with fewer than `category_page_min_items` (default 5) stories are generated as `noindex,follow` and are not in
the sitemap; `category_page_size` (default 40) sets the page size. `tests/test_seo_protection.py` guards canonicals, robots/noindex,
the sitemap, orphans, structured data, hreflang and these archives in CI. Details and measured before/after: `docs/SEO_AUDIT_2026-12-09.md`.

## Market reference-rate pages
`en/market-data.json` stores up to 90 days (it lives under `en/` because the Auto Blog job already commits that folder, so history persists between runs) of daily reference values (gold 24K/22K, silver, Sensex, Nifty 50, Bank Nifty) fetched from the same free provider used by the homepage ticker. The fetch runs inside the normal pipeline run (`market_enabled`, `market_endpoint`, `market_meta_endpoint` in `config.json`), accepts only final/provisional/estimated observations that were not carried forward, and never fails the run: if the provider is down the previous data stays. From it the build renders static, crawlable pages (`en|hi/markets.html`, `gold-price-today`, `silver-price-today`, `sensex-today`, `nifty-today`) with a history table, related digests and a clear "reference values, not live quotes, not investment advice" notice. With no data, only a `noindex` hub exists and nothing market-related enters the sitemap. History accumulates daily, so these pages gain unique content over time.
- **Remove a post on purpose:** Actions → Auto Blog → Run workflow → paste IDs (e.g. `en-0123456789`) into *unpublish_ids*. Or locally:
  `python engine.py --unpublish en-0123456789`. A copy is kept in `unpublished.json` and the pipeline will not recreate it.

## How selection works
- Score = recency (0–40) + 10 per distinct publisher (max 4) + 10 if the feed gives distinct summary text + feed `weight`. No traffic or search-volume numbers are used or claimed.
- Rejected: misleading/clickbait titles, rumours/unconfirmed wording, no valid source URL, missing or old (>72 h) date, wrong language, fewer than 2 publishers *and* thin summary, near-duplicates (title similarity ≥ 0.6, or same id).
- At most 12 new posts per run (`max_new_posts_per_run` in the current `config.json`). The pipeline checks up to 10 candidates against their original sources (`max_enrich_candidates_per_run`) to find enough substantive stories without relaxing the quality gate. Existing summaries are refreshed for at most 10 posts per run (`max_refresh_attempts_per_run`) so source checks cannot monopolize a scheduled run. Skipping beats publishing weak content.
- Write order: pages → `posts.json` → `published.json`. A crash never marks content published that isn't saved; rerunning is idempotent.
- Hindi pages prefer native Hindi feeds (`hl=hi`). The optional Argos model may prepare English-to-Hindi drafts, but those drafts are held for human review because language-script checks alone cannot verify translation accuracy. Reviewers must compare names, numbers, claims and context with the original sources before approval. English and Hindi news articles remain separate (no hreflang between them); only section/info pages are paired.

## Status: what is verified where
- **A. Automated tests:** CI checks Python compilation, JavaScript syntax, unit/integration tests, static HTML/link checks, and generated-file consistency. Test counts change as coverage grows; use the latest GitHub Actions run to confirm the current revision.
- **B. Hindi translation:** optional local Argos English→Hindi drafts are held for human review, not auto-published. Existing unreviewed machine translations are noindex until approved. This is intentional: a Devanagari-script check cannot guarantee that a translation preserves the original meaning. Native Hindi RSS stories remain eligible for publication under the normal quality checks.
- **C. Deployment:** check the latest [GitHub Pages deployment run](https://github.com/solankiabhay/trendpulse-india/actions/workflows/pages-build-deployment) after content-refresh commits to confirm the live site has the newest generated files.
- **D. Needs domain/DNS:** only if you use a custom domain.
- **E. Needs external credentials:** none. (AdSense later needs your own account; update the Privacy Policy before enabling ads or analytics.)
- **F. Post-deployment verification:** live Google News / Trends feed responses (Google may change or rate-limit them; the Trends URL is unverified), Lighthouse / PageSpeed / Core Web Vitals, real-device mobile layout, Search Console sitemap acceptance, structured-data validation.

## Troubleshooting
- *Workflow fails "every enabled feed failed":* feeds blocked or URLs changed; run `python engine.py --dry-run -v` locally; edit `config.json`.
- *CI fails "generated file out of date":* run `python engine.py --render-only` and commit.
- *Refresh existing thin articles without adding new headlines:* run `python engine.py --refresh-only`.
- *`posts.json.corrupt-*` appears:* a file was invalid JSON and was backed up, not deleted. Restore the backup, fix, rerun.
- *Pages show stale content:* check the deploy job ran; Pages source must be "GitHub Actions".
- *No new posts for days:* normal if feeds fail the quality gate; see `rejected:` log lines in the run.

## Rollback
`git revert <commit>` for a bad content commit (or restore `posts.json`/`published.json` from history) then `python engine.py --render-only`, push. Published article files are never deleted by the pipeline.

## Known limitations
The homepage ticker is still client-side JS (the new market pages are the crawlable version); no Google News eligibility (aggregated, not original reporting; no news sitemap); `assets/news-images` is large and not yet compressed; digests are headline-level, not full articles; relevance is heuristic; Hindi quality depends on source feeds; no browser-automation tests were run; no Lighthouse numbers exist yet.


## India audience intelligence
TrendPulse is being developed as an India-first, niche-first news product. The initial editorial pillars are:
1. India decisions and public impact
2. India economy and markets
3. India technology and digital change

The daily **Competitor Intelligence** workflow records public homepage metadata for six benchmark publishers. It does not scrape article bodies or claim to measure competitor visits, unique users, CTR, retention or revenue. These private audience metrics are unavailable from public homepage HTML.

For TrendPulse's own search performance, export a Google Search Console Search results report with the **Country**, **Query**, and optionally **Page** dimensions, filter Country to India, and import the CSV with `intelligence/search_console.py`. The importer requires a country dimension so non-India data is never labelled as India performance. Its opportunity score prioritizes existing impressions and CTR/ranking improvement potential; it is not a search-volume estimate or ranking prediction.

See [intelligence/README.md](intelligence/README.md) for scope, usage and data limitations. The Search Console importer currently uses a manual CSV export; API/OAuth integration is a separate phase and requires the site's verified Search Console property and approved credentials.
