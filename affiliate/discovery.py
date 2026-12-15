#!/usr/bin/env python3
"""Rank permitted product-feed exports into an unapproved human-review queue."""
from __future__ import annotations
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

CATEGORY_TERMS = {
    "technology": {"laptop", "phone", "smartphone", "tablet", "monitor", "headphone", "camera", "router", "smartwatch", "ssd", "keyboard"},
    "software": {"software", "saas", "ai", "api", "hosting", "cloud", "automation", "crm", "editor", "subscription"},
    "finance": {"accounting", "gst", "invoicing", "billing", "business banking", "payment", "tax", "finance", "trading", "investment"},
    "home": {"refrigerator", "washing machine", "air conditioner", "vacuum", "mixer", "microwave", "appliance", "furniture"},
    "education": {"course", "certification", "learning", "training", "interview", "coding bootcamp", "exam", "education"},
    "travel": {"hotel", "flight", "travel", "luggage", "booking", "holiday", "suitcase", "tour"},
}
BUYER_INTENT = {"buy", "price", "deal", "compare", "review", "best", "offer", "discount", "subscription", "plan"}


def https_url(value):
    if not isinstance(value, str):
        return None
    parsed = urlparse(value.strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    return value.strip()


def classify(record):
    text = " ".join(str(record.get(k, "")) for k in ("title", "description", "brand")).lower()
    scores = {category: sum(term in text for term in terms) for category, terms in CATEGORY_TERMS.items()}
    category, score = max(scores.items(), key=lambda item: item[1])
    return (category, score) if score else (None, 0)


def rank(record, category_score):
    text = " ".join(str(record.get(k, "")) for k in ("title", "description")).lower()
    intent_score = sum(bool(re.search(r"\\b" + re.escape(term) + r"\\b", text)) for term in BUYER_INTENT)
    rate = record.get("commission_rate")
    commission_score = min(20, max(0, int(float(rate) * 2))) if isinstance(rate, (int, float)) else 0
    return min(100, category_score * 15 + min(intent_score, 4) * 10 + commission_score)


def build_queue(records):
    queue, seen = [], set()
    for source in records:
        if not isinstance(source, dict):
            continue
        product_url = https_url(source.get("product_url"))
        if not product_url:
            continue
        key = product_url.rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        category, category_score = classify(source)
        if category is None:
            continue
        queue.append({
            "id": str(source.get("id") or re.sub(r"[^a-z0-9]+", "-", str(source.get("title", "product")).lower()).strip("-")[:64]),
            "name": str(source.get("title", "")).strip(),
            "category": category,
            "merchant": str(source.get("merchant", "")).strip(),
            "product_url": product_url,
            "affiliate_url": None,
            "price": source.get("price") if isinstance(source.get("price"), (int, float)) else None,
            "price_checked_at": source.get("price_checked_at"),
            "availability": source.get("availability") if source.get("availability") in {"in_stock", "out_of_stock", "unknown"} else "unknown",
            "commission_rate": source.get("commission_rate") if isinstance(source.get("commission_rate"), (int, float)) else None,
            "discovery_score": rank(source, category_score),
            "source_reference": str(source.get("source_reference", "")),
            "approved": False,
            "review_status": "needs_human_review",
            "discovered_at": datetime.now(timezone.utc).isoformat(),
        })
    return sorted(queue, key=lambda item: item["discovery_score"], reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="JSON array from approved feed/API export")
    parser.add_argument("--output", required=True, help="Review queue JSON destination")
    args = parser.parse_args()
    records = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if not isinstance(records, list):
        parser.error("Input must be a JSON array")
    queue = build_queue(records)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema_version": 1, "queue_status": "review_required",
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "candidate_count": len(queue), "candidates": queue}
    Path(args.output).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    print(f"Created {len(queue)} review candidates; none are approved or published.")


if __name__ == "__main__":
    main()
