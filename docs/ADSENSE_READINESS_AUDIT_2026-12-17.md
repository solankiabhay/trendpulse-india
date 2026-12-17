# AdSense readiness audit — 17 December 2026

## Decision

**Do not submit the AdSense application yet.** This is an evidence-based content-quality hold, not a claim that Google requires a particular traffic level or article count.

## Repository snapshot inspected

- Sitemap: 717 URLs; 0 duplicate `<loc>` values.
- Sitemap article URLs: 652 English and 15 Hindi.
- Sitemap category archive URLs: 20.
- Sitemap `lastmod` range: 2026-10-17 through 2026-12-17.
- Stored `posts.json`: 1,060 records (982 English, 78 Hindi).
- Stored records without `article_body`: 161.
- Stored source summaries under 60 words: 354.
- Stored source summaries under 160 characters: 25.

Counts are a point-in-time repository snapshot, not a guarantee that all listed URLs are currently live or indexed.

## Verified technical positives

- Sitemap contains no duplicate URL entries.
- Paginated category archives have distinct titles and self-referencing canonical URLs (checked business, sports and trending page 1/page 2).
- Article pages expose canonical URLs, robots metadata, source links and Article/BreadcrumbList structured data.
- The project has existing quality/indexability logic, generated-page checks and SEO protection tests.
- Thin content is intended to be excluded from listings and sitemap when it fails the existing summary gate.

## Material risks

1. **Digest content is not original reporting.** A sampled article's “What happened” section repeats publisher excerpts, including repeated snippets from the same publisher. Source attribution is useful, but it does not itself create original editorial value.
2. **Existing indexability checks are not an originality check.** A generated `article_body` can exist while repeating the same source excerpts. The current headline-rollup check is bypassed when `article_body` exists, so the presence of a body must not be treated as proof of original analysis.
3. **Hindi coverage is much smaller in the sitemap than English coverage.** This audit does not authorize changes to the Hindi publishing pipeline or lowering its quality thresholds.
4. **Privacy policy must be updated before analytics or advertising is actually enabled.** It currently says no cookies/analytics are used and that the policy will be updated if those features are added.
5. **Sitemap age is not itself a defect.** Older URLs may be valid archives; assess usefulness and indexability per page rather than deleting pages solely due to age.

## Work required before applying

- [x] Introduce a separately authored explainer/editorial format, distinct from RSS digests (workflow, template and validation/render gate added in PR #172).
- Require each explainer to contain editor-written context, what is known, what remains uncertain, why it matters to the Indian reader, and source links. Never generate missing facts or analysis from headlines alone.
- [x] Add a read-only structural content audit and a distinct original-explainer record contract. The audit is a warning tool, not an originality verdict.
- Keep low-value digests out of search listings/sitemaps unless they pass explicit quality rules; do not mass-delete historic pages.
- Review representative English and Hindi pages for originality, language quality, accuracy, attribution and reader usefulness. Hindi workflow remains unchanged until separately authorized.
- Reconcile Privacy Policy with the actual analytics/ad vendors before enabling either.
- Re-run unit/integration/site tests, generated-file consistency, sitemap/canonical/orphan checks and manual desktop/mobile review.

## Guardrails

- Do not fabricate reporting, sources, quotes, statistics, expert opinions or “India impact”.
- Do not rewrite publisher excerpts as if they were independent reporting.
- Do not bulk-convert existing digests into explainers.
- Do not enable ad scripts, analytics, affiliate link rewriting or cookies as part of this work.
- Do not change Hindi feed selection, translation, review or publishing behavior in this workstream.

## Acceptance criteria

- A digest and an original explainer have visibly different page labels and content contracts.
- An explainer cannot be published without human-authored original context and traceable sources.
- [ ] Expand tests and editorial review to ensure repeated excerpts cannot be treated as original analysis. The workflow requires human review and claim-to-source references; it cannot prove originality automatically.
- Thin/duplicate pages are handled conservatively, with no destructive bulk cleanup.
- Privacy disclosures accurately describe the live configuration.
- CI and generated-file checks pass before a PR is considered ready to merge.
