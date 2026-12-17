# Original editorial workflow

This is a separately controlled workflow for original explainers. It does not modify RSS digest generation, existing articles, affiliate drafts, or the Hindi publishing pipeline.

## Create a draft

1. Copy `editorials/templates/explainer.example.json` to `editorials/drafts/<slug>.json`.
2. Replace every sample value with editor-written content and real source records.
3. Add source IDs to each factual claim in the section's `claims` array.
4. Keep `editorial_status` set to `draft` while writing.

## Validate and review

```bash
python scripts/editorial_explainer.py validate --file editorials/drafts/<slug>.json
```

A human editor must complete the factual checks, image-rights check and final rendered-page review. Add the reviewer's name and timestamp, mark every checklist item true, then set `editorial_status` to `reviewed`.

## Publish

Set `editorial_status` to `published`, fill `published_at` and `last_reviewed_at`, then run:

```bash
python scripts/editorial_explainer.py validate --file editorials/drafts/<slug>.json --for-publish
python scripts/editorial_explainer.py render --file editorials/drafts/<slug>.json --output editorials/<slug>.html
```

The renderer defaults to `noindex,follow`. Search indexing requires a separate SEO review, `search_index_approved: true`, and the explicit `--allow-index` flag. Rendering never edits the sitemap; sitemap inclusion is a separate release decision.

## Safeguards

- Scripts never generate claims, sources, facts, reviewer identities or approval checkmarks.
- Every structured factual claim must reference one or more known source IDs.
- Source URLs must be public HTTPS URLs.
- Never invent reporting, quotes, statistics, expert opinions or India impact.
- Do not paste publisher excerpts as original context.
- The first release accepts English explainers only. Hindi feed selection, translation, review and publishing remain unchanged.
- Existing RSS digests are never relabelled, rewritten, migrated or bulk-converted.
- A successful structural validation is not proof of accuracy, originality, usefulness or AdSense approval.


## Minimum article length

All newly published English and Hindi news articles must contain at least 1,500 readable characters across the source-backed summary and article body (plain text, excluding HTML markup). The same threshold applies to RSS candidates and manually approved review items. If the available source material cannot support that length, keep the item in editorial review; never pad it with repetition, generic filler, invented facts or unverified specifications. Existing published articles are not bulk-rewritten or automatically unpublished by this rule.
