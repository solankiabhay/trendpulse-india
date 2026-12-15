# Affiliate Automation Implementation Plan

This plan is intentionally separate from the news/RSS engine and Hindi publishing pipeline.

## Workflow

`permitted provider source -> normalized product record -> deduplication -> verification -> AI research brief -> editorial review -> approved affiliate URL -> scheduled publish -> analytics/report reconciliation`

## Gates

- Provider gate: official feed/API or manual source permitted by programme terms.
- Product gate: supported category, canonical URL, current price/availability timestamp, approved tracked URL.
- Editorial gate: factual claims have sources; no invented testing, ratings, savings, scarcity or commissions.
- Compliance gate: finance, investment, credit, insurance and regulated claims require human review.
- Publishing gate: only approved content and links can be published. No automatic publication of unreviewed drafts.
- Measurement gate: consent-aware click analytics; sales and commissions reconciled against network reports.

## Initial launch order

1. Technology and gadgets
2. Software and AI tools
3. Finance and business tools (education first; regulated promotions held for compliance review)
4. Home and appliances
5. Education and career
6. Travel and lifestyle

## Provider adapter contract (future implementation)

Each adapter should expose:
- `provider_id`
- `fetch_products(cursor)` using only permitted provider data
- `normalize(raw_product)` returning the shared catalogue schema
- `build_tracking_url(product)` only where provider documentation permits it
- `reporting_period(start, end)` where a supported reporting API exists

Adapters must not log secrets or personal account data. API credentials belong in GitHub Actions
Secrets or a dedicated secret manager, never in source files or catalogue JSON.

## Current implementation boundary

The current PR provides the empty registry, catalogue preview, disclosure, safe HTTPS link rendering,
and a dataLayer click-event hook. It does not yet connect affiliate accounts, ingest product feeds,
call AI models, schedule posts, track purchases, or report commission. Those capabilities require
provider-specific approvals, adapters, credentials and tests.
