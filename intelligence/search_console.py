#!/usr/bin/env python3
"""Turn a Google Search Console CSV export into India-focused content opportunities.

Expected columns: Query, Page, Country, Clicks, Impressions, CTR, Position.
Export from Search results > Performance with Country + Query (and optionally Page).
No credentials or private API token are stored by this script.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

ALIASES = {
    "query": ("query", "top queries", "search query"),
    "page": ("page", "top pages", "url"),
    "country": ("country", "countries"),
    "clicks": ("clicks",),
    "impressions": ("impressions",),
    "ctr": ("ctr", "click through rate"),
    "position": ("position", "average position"),
}
INDIA_PILLARS = {
    "india-decisions-public-impact": ("government", "policy", "scheme", "court", "supreme court", "parliament", "lok sabha", "election", "minister", "rbi circular"),
    "india-economy-markets": ("rbi", "repo rate", "inflation", "nifty", "sensex", "gold", "silver", "budget", "tax", "jobs", "economy", "bank"),
    "india-technology-digital-change": ("ai", "artificial intelligence", "technology", "cyber", "digital", "upi", "data breach", "smartphone", "startup"),
}


def _header_map(fieldnames):
    normalized = {str(name or "").strip().lower(): name for name in (fieldnames or [])}
    return {key: next((normalized[a] for a in aliases if a in normalized), None)
            for key, aliases in ALIASES.items()}


def _number(value):
    try:
        return float(str(value or "0").replace(",", "").replace("%", "").strip())
    except ValueError:
        return 0.0


def _pillar(query):
    lowered = query.lower()
    for pillar, terms in INDIA_PILLARS.items():
        if any(term in lowered for term in terms):
            return pillar
    return "unclassified"


def analyze_csv(csv_path: Path, generated_at=None, min_impressions=20):
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = _header_map(reader.fieldnames)
        missing = [key for key in ("query", "country", "clicks", "impressions", "ctr", "position") if not columns[key]]
        if missing:
            raise ValueError("CSV is missing required India performance columns: " + ", ".join(missing))
        rows = []
        for row in reader:
            country = str(row.get(columns["country"], "")).strip().lower()
            if country not in ("ind", "india"):
                continue
            query = str(row.get(columns["query"], "")).strip()
            if not query:
                continue
            impressions = _number(row.get(columns["impressions"]))
            clicks = _number(row.get(columns["clicks"]))
            ctr_text = str(row.get(columns["ctr"]) or "").strip()
            ctr_raw = _number(ctr_text)
            ctr = ctr_raw / 100.0 if "%" in ctr_text or ctr_raw > 1 else ctr_raw
            position = _number(row.get(columns["position"]))
            if impressions < min_impressions:
                continue
            visibility = min(1.0, math.log1p(impressions) / math.log1p(10000))
            ranking_window = 1.0 if 1 <= position <= 20 else (0.45 if position <= 40 else 0.15)
            ctr_gap = min(1.0, max(0.0, (0.08 - ctr) / 0.08))
            score = round(100 * (0.45 * visibility + 0.30 * ranking_window + 0.25 * ctr_gap), 1)
            rows.append({
                "query": query,
                "page": str(row.get(columns["page"], "")).strip() if columns["page"] else "",
                "clicks": int(clicks),
                "impressions": int(impressions),
                "ctr": round(ctr, 4),
                "average_position": round(position, 2),
                "pillar": _pillar(query),
                "opportunity_score": score,
                "reason": "Existing India impressions with ranking or click-through improvement potential.",
            })
    rows.sort(key=lambda item: (item["opportunity_score"], item["impressions"]), reverse=True)
    stamp = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    return {
        "schema_version": 1,
        "generated_at": stamp,
        "source": "Google Search Console CSV export",
        "country_filter": "India (IND)",
        "rows_analyzed": len(rows),
        "notice": "Scores prioritize existing Search Console visibility; they are not search-volume estimates or ranking predictions.",
        "opportunities": rows[:100],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/search_opportunities.json"))
    parser.add_argument("--min-impressions", type=int, default=20)
    args = parser.parse_args()
    result = analyze_csv(args.csv_file, min_impressions=max(0, args.min_impressions))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    print(f"Saved {len(result['opportunities'])} India query opportunities to {args.output}")


if __name__ == "__main__":
    main()
