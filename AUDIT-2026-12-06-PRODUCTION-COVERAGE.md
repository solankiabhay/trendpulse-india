# TrendPulse India — Production & India Coverage Audit

**Audit date:** 2026-12-06  
**Repository:** https://github.com/solankiabhay/trendpulse-india  
**Audited main snapshot:** `445edb79ac908389d824ec8c548b0a52e681f65c`  
**Scope:** repository data, RSS configuration, publication/indexability logic, generated HTML/sitemap, GitHub Actions and repository settings. This is not a live-device, browser, Lighthouse, or Search Console certification.

## Executive assessment

**Task 1 is complete as an evidence-based repository and production-pipeline audit.** The most important issue is not simply the number of Hindi feeds: the current pipeline's Hindi editorial safeguards prevent most Hindi aggregator and machine-translated candidates from being auto-published, while English candidates continue filling the publishing quota. The result is a severe English/Hindi publication and indexability gap.

No production code or content was changed during this audit. This report is documentation only.

## 1. Verified content snapshot

From `posts.json` at the audited main snapshot:

| Measure | English | Hindi |
|---|---:|---:|
| Stored posts | 630 | 33 |
| Posts published in the last 72 hours | 280 | 4 |
| Latest stored publication timestamp | 2026-12-06 16:10 UTC | 2026-12-04 11:16 UTC |

The current content store contains **663 posts**. Its category counts include 373 `trending`, 212 `world`, 27 `business`, 28 `technology`, and only 9 `india` records (4 English, 5 Hindi). Category alone is not a complete measure of India relevance: India-related stories can also be classified as business, sports, technology, or trending.

The 72-hour publication window contains 280 English posts versus 4 Hindi posts. This is a **70:1 current-volume gap** in the stored snapshot.

## 2. Search-index eligibility and sitemap

The generated `sitemap.xml` contains:

- 382 English article URLs
- 6 Hindi article URLs
- English India country page included
- Hindi India country page excluded

That is a **382:6 (about 64:1) gap** in sitemap-listed article URLs.

A diagnostic reproduction of the current `engine.indexable()` rules against the 33 stored Hindi records found:

- 6 pass the current article indexability checks.
- 27 fail because their source-summary paragraphs substantially repeat source headlines and they do not have an `article_body`.

This is an intentional content-quality safeguard, not a language-script failure. The safeguard is correctly preventing headline rollups from being treated as substantive article content. However, the Hindi pipeline currently has too little alternative source-backed article context to produce indexable pages at scale.

The generated Hindi India country page has `noindex,follow`; the English India country page is indexable. The country-page code applies noindex when the page has fewer than four distinct stories or fewer than two fresh India-attributed stories. The generated result therefore indicates insufficient qualifying Hindi India coverage under this rule; the exact failing sub-condition was not independently recalculated from the complete geo-attribution algorithm.

## 3. RSS source configuration

The current `config.json` defines 58 feeds:

- 55 enabled
- 3 disabled
- 42 English feeds
- 13 Hindi feeds

Of the 13 enabled Hindi feeds, 12 are Google News localized/topic/search aggregator feeds and one is the direct PIB Hindi RSS feed. The code explicitly sends Hindi Google News aggregator candidates to editorial review when the review safeguard is enabled. English-to-Hindi machine-translated candidates are also routed to review rather than automatically published. The workflow additionally purges unreviewed translations before rendering.

This is the primary structural explanation for the Hindi output gap: the Hindi candidate pool is mostly review-only, while the English pool continues to publish automatically. The current Hindi setup effectively has only one direct native Hindi publisher feed configured for automatic eligibility (PIB Hindi); Google News localized feeds are discovery/aggregation feeds, not independent direct publisher feeds.

The configuration also contains international publisher feeds and regional Google News/Trends feeds. That breadth helps international coverage, but it does not substitute for a balanced set of direct, credible Indian publisher feeds in both languages.

**Important distinction:** The audit verified feed configuration and pipeline policy. The current Auto Blog run was still in progress during the audit, and the repository does not persist a per-feed health report as a committed data artifact. Therefore, this report does not claim that every RSS endpoint was reachable or healthy at audit time.

## 4. Pipeline and publishing constraints

Verified from `config.json`, `engine.py`, and `.github/workflows/auto-blog.yml`:

- Scheduled publishing is configured every two hours.
- The freshness window is 72 hours.
- The maximum is 8 new posts per run.
- The translation shortlist is bounded at 24 candidates per run.
- Hindi aggregator and machine-translation safeguards route candidates to human review.
- The pipeline uses source-backed digests and does not claim that these are original reporting.
- The content workflow runs the test suite, renders pages, then runs the publishing pipeline.

At 12 scheduled slots per day, the configured ceiling is 96 new posts/day (288 per 72 hours). The observed 280 English posts in the 72-hour window is close to that theoretical ceiling, while Hindi has only four. This is consistent with the English side filling the available publication capacity while Hindi candidates are held for review; it is a strong diagnostic signal, not proof that every individual run reached the cap.

## 5. Generated-site and SEO observations

Verified from generated files in the audited main snapshot:

- English and Hindi homepages and India country pages exist.
- The sitemap currently lists 382 English and 6 Hindi article pages.
- The English India country page is in the sitemap; the Hindi India country page is not.
- The generator includes canonical, hreflang, Open Graph/Twitter metadata, structured data, sitemap, and robots generation.
- The generated homepage files contain substantially more English story links than Hindi story links.

The repository's own earlier audit also states that live browser/device, Lighthouse, Core Web Vitals, and Search Console validation must be performed separately. This audit does not claim those checks have now been completed.

## 6. CI, deployment and repository operations

At the time of checking:

- The CI workflow for the latest product merge commit completed successfully.
- GitHub Pages build/deployment for the audited bot-updated main snapshot completed successfully.
- The Auto Blog push workflow was still in progress when checked; it must be rechecked after this audit.
- There were zero open pull requests.
- The `main` branch reports `protected: false`; required status checks are not enforced by branch protection.

CI includes Python compilation, JavaScript syntax validation, unit/integration/site tests, generated-file freshness validation. A green CI run is positive evidence for repository checks, but it does not prove live RSS feed availability, Google indexing, or real-device rendering.

## 7. Root causes and priority order

### P0 — Hindi supply and editorial throughput
1. Add a curated set of direct, reputable native Hindi publisher feeds with clear licensing/usage review.
2. Keep aggregator material in editorial review unless it passes a documented source and content policy.
3. Design a review queue with manageable daily throughput and clear approve/reject reasons.
4. Do not remove the review gate just to inflate Hindi volume.

### P0 — Indexable Hindi story quality
1. Preserve the headline-rollup rejection rule.
2. Improve source extraction so Hindi digests contain attributed reporting context, not a list of repeated headlines.
3. Require meaningful context and source agreement before allowing a Hindi page into the sitemap.
4. Add regression tests for Hindi summaries that are genuinely contextual versus headline-only.

### P0 — India-first coverage depth
1. Expand direct Indian publisher coverage across public affairs, economy, technology, business, science, sports and regional reporting.
2. Track India relevance separately from the feed's category and from the publisher's home country.
3. Report fresh India stories by language, category, publisher and event-country attribution.
4. Keep the English and Hindi India country pages subject to the same freshness/indexability standards.

### P1 — Operational visibility
1. Persist per-feed status, item count, newest item timestamp, parse failures and stale-feed warnings as a workflow artifact.
2. Add per-run published/review/rejected counts split by language and market.
3. Alert when Hindi output or India coverage drops below a defined baseline.
4. Recheck the Auto Blog run and verify the generated Pages deployment after it completes.

### P1 — Production governance
1. Enable branch protection and require CI checks before merge.
2. Keep documentation of source usage/rights and publisher-specific restrictions.
3. Validate actual deployed URLs and mobile rendering with a browser/device test.
4. Connect Search Console data before making claims about indexing or organic search performance.

## 8. Verification limits

The following were not verified in this audit:

- Live site HTTP response and full browser rendering (the browser fetch of the GitHub Pages URLs was unavailable in this audit session).
- Real-device mobile/desktop behavior and accessibility walkthrough.
- Lighthouse/PageSpeed or field Core Web Vitals.
- Live per-feed RSS reachability for all 55 enabled feeds.
- Google Search Console indexing, impressions, clicks, or search queries.
- Actual user traffic, retention, or competitor audience sizes.

## Final conclusion

**The highest-priority blocker is Hindi publication and indexable-content supply, followed by direct Indian source depth and feed-health observability.** The current SEO quality gate should not be weakened to make sitemap counts look better. Fix the upstream Hindi source/review/content pipeline so more genuinely useful Hindi stories qualify naturally.

**Audit outcome:** Repository/data/pipeline audit complete. Production code changes intentionally not made. Next implementation should be a focused India + Hindi coverage root-cause fix on a feature branch, with tests and review before any merge.
