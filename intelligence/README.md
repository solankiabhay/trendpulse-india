# TrendPulse India audience intelligence

This folder contains first-party analysis helpers for the India-first news product.

## Competitor metadata snapshots

`python intelligence/competitor_audit.py`

The daily GitHub Actions workflow checks the six benchmark homepages and stores a
small metadata snapshot in `data/competitor_snapshots.json`. It records the page
title, meta description, canonical, language, H1/article element counts and JSON-LD
types. It does not scrape article bodies, bypass access controls, estimate visits,
or claim private audience metrics. A failed fetch is recorded as a failure, not
silently treated as zero.

## Google Search Console CSV import

In Search Console, open **Performance → Search results**, select India under
Country, add Query and (optionally) Page, then export CSV. Run:

```bash
python intelligence/search_console.py path/to/export.csv
```

The script writes `data/search_opportunities.json`, filters to India (IND), and
prioritizes queries already producing impressions. Scores are editorial triage
signals, not search-volume estimates or ranking forecasts. Do not commit exports
containing sensitive or unneeded query data.

## Data we do not fabricate

Competitor homepage metadata cannot tell us their monthly visits, unique users,
CTR, retention, revenue or exact keyword rankings. Use a reputable measurement
panel for third-party audience estimates and label the provider, date, geography,
device scope and methodology. TrendPulse's own Search Console data should be the
source of truth for its search performance.
