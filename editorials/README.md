# Original explainer workflow

This directory is for separately authored explainers. It is not an RSS digest store and is not connected to the Hindi publishing pipeline.

## Create a draft

1. Copy `editorials/templates/explainer.example.json` to `editorials/drafts/<slug>.json`.
2. Replace all sample text and source placeholders with editor-written content and real source records.
3. Add a source ID to every factual claim in each section's `claims` array.
4. Keep `editorial_status` as `draft` while writing.

## Validate

```bash
python scripts/editorial_explainer.py validate --file editorials/drafts/<slug>.json
```

Before marking it reviewed, fill `editor.reviewer`, `editor.reviewed_at`, and every review checklist item. Set `editorial_status` to `reviewed` and validate again.

## Publish a reviewed explainer

Set `editorial_status` to `published`, fill `published_at` and `last_reviewed_at`, and run:

```bash
python scripts/editorial_explainer.py validate --file editorials/drafts/<slug>.json --for-publish
python scripts/editorial_explainer.py render --file editorials/drafts/<slug>.json --output editorials/<slug>.html
```

The renderer defaults to `noindex,follow`. A separate SEO review is required before setting `search_index_approved: true` and explicitly passing `--allow-index`. Rendering never edits the sitemap; sitemap inclusion is a separate manual release step.

## Non-negotiable safeguards

- No model or script can set the human editor/reviewer fields or check off the review checklist.
- Every factual claim must cite a source ID whose URL is HTTPS.
- Never invent sources, facts, quotes, statistics or India impact.
- Do not paste publisher excerpts as original context.
- The first implementation accepts English only. Hindi feeds, translation, review and publication remain unchanged.
- Existing RSS digests are never relabelled, rewritten or migrated by this tool.
