#!/usr/bin/env python3
"""Build a private, read-only editorial triage report from review.json.

This tool never approves, edits, publishes, or deletes review items. It groups
items for a human editor and exposes mechanical warning signals only.
"""
from __future__ import annotations

import argparse
import html
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


PRIORITY = {
    "hindi_text_encoding_issue": 0,
    "hindi_title_script_mismatch": 0,
    "hindi_summary_script_mismatch": 0,
    "machine_translation_review": 1,
    "hindi_aggregator_editorial_review": 2,
    "insufficient_value": 3,
}


def script_ratio(text: str, script: str) -> float:
    letters = [c for c in str(text or "") if c.isalpha()]
    if not letters:
        return 0.0
    if script == "devanagari":
        count = sum("\u0900" <= c <= "\u097f" for c in letters)
    else:
        count = sum("A" <= c <= "Z" or "a" <= c <= "z" for c in letters)
    return round(count / len(letters), 3)


def age_days(item, now):
    raw = item.get("queued_at") or item.get("published_at")
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return max(0, (now - value.astimezone(timezone.utc)).days)
    except (TypeError, ValueError):
        return None


def source_domains(item):
    domains = set()
    for source in item.get("sources", []) or []:
        if not isinstance(source, dict):
            continue
        host = (urlsplit(str(source.get("url") or "")).hostname or "").lower()
        if host:
            domains.add(host.removeprefix("www."))
    return sorted(domains)


def classify(item):
    reasons = [str(x) for x in item.get("reasons", [])]
    if any(x in PRIORITY and PRIORITY[x] == 0 for x in reasons):
        return "script_or_encoding_check"
    # Mixed-script Hindi titles need human review even when the queue reason
    # is machine translation. This is a triage signal, not a quality verdict:
    # names, brands and technical terms can legitimately use Latin characters.
    if str(item.get("lang", "")).lower() == "hi":
        title = str(item.get("title", ""))
        devanagari = script_ratio(title, "devanagari")
        latin = script_ratio(title, "latin")
        if devanagari >= 0.2 and latin >= 0.2:
            return "script_or_encoding_check"
    if item.get("machine_translated") or "machine_translation_review" in reasons:
        return "machine_translation_check"
    if "hindi_aggregator_editorial_review" in reasons:
        return "aggregator_language_check"
    if "insufficient_value" in reasons:
        return "context_and_value_check"
    return "other_editorial_check"


def enrich(item, now):
    row = dict(item)
    row["age_days"] = age_days(item, now)
    row["source_domains"] = source_domains(item)
    row["source_domain_count"] = len(row["source_domains"])
    row["devanagari_title_ratio"] = script_ratio(item.get("title", ""), "devanagari")
    row["latin_title_ratio"] = script_ratio(item.get("title", ""), "latin")
    row["devanagari_summary_ratio"] = script_ratio(item.get("summary", ""), "devanagari")
    row["latin_summary_ratio"] = script_ratio(item.get("summary", ""), "latin")
    row["triage_group"] = classify(item)
    row["reasons"] = [str(x) for x in item.get("reasons", [])]
    return row


def build_report(review_path, now=None):
    now = now or datetime.now(timezone.utc)
    doc = json.loads(Path(review_path).read_text(encoding="utf-8"))
    items = doc.get("items", []) if isinstance(doc, dict) else []
    rows = [enrich(item, now) for item in items if isinstance(item, dict)]
    rows.sort(key=lambda x: (
        PRIORITY.get(next((r for r in x["reasons"] if r in PRIORITY), ""), 4),
        -(x["age_days"] if x["age_days"] is not None else -1),
        x.get("published_at", ""),
        x.get("id", ""),
    ))
    groups = Counter(row["triage_group"] for row in rows)
    by_language = Counter(str(row.get("lang") or "unknown") for row in rows)
    return {
        "generated_at": now.isoformat(),
        "total_items": len(rows),
        "by_language": dict(sorted(by_language.items())),
        "by_triage_group": dict(sorted(groups.items())),
        "items_older_than_7_days": sum(row["age_days"] is not None and row["age_days"] > 7 for row in rows),
        "items": rows,
        "limitations": [
            "This report is uploaded as a GitHub Actions artifact and is accessible to people with repository read access. It is not a fact-check, translation-quality certification, or publish recommendation.",
            "Script ratios can flag unusual text but cannot judge Hindi grammar, meaning, context, or nuance.",
            "Source-domain count does not prove independent reporting or factual agreement.",
            "No item is approved, modified, published, or deleted by this report.",
        ],
    }


def render_html(report):
    esc = lambda value: html.escape(str(value or ""), quote=True)
    summary = (
        f"<p><b>{report['total_items']}</b> queued items · "
        f"Languages: {esc(json.dumps(report['by_language'], ensure_ascii=False))} · "
        f"Groups: {esc(json.dumps(report['by_triage_group'], ensure_ascii=False))}</p>"
        f"<p>Older than 7 days: {report['items_older_than_7_days']}</p>"
    )
    cards = []
    for item in report["items"]:
        links = []
        for source in item.get("sources", []) or []:
            if not isinstance(source, dict):
                continue
            url = str(source.get("url") or "")
            if url.startswith(("https://", "http://")):
                links.append(
                    f'<li><a rel="noreferrer noopener" target="_blank" href="{esc(url)}">'
                    f'{esc(source.get("publisher") or source.get("title") or url)}</a>'
                    f' — {esc(source.get("title") or "")}</li>'
                )
        cards.append(
            '<article class="item">'
            f'<p class="meta">{esc(item.get("id"))} · {esc(item.get("lang"))} · '
            f'{esc(item.get("category"))} · {esc(item.get("triage_group"))} · '
            f'Queued age: {esc(item.get("age_days"))} days</p>'
            f'<h2>{esc(item.get("title"))}</h2>'
            f'<p><b>Original title:</b> {esc(item.get("source_title"))}</p>'
            f'<p><b>Feed:</b> {esc(item.get("feed"))} · <b>Reasons:</b> {esc(", ".join(item.get("reasons", [])))}</p>'
            f'<p><b>Text signal:</b> Devanagari title {item.get("devanagari_title_ratio", 0):.0%}, '
            f'Latin title {item.get("latin_title_ratio", 0):.0%}, '
            f'Devanagari summary {item.get("devanagari_summary_ratio", 0):.0%}, '
            f'Latin summary {item.get("latin_summary_ratio", 0):.0%}</p>'
            f'<p><b>Source domains ({item.get("source_domain_count", 0)}):</b> '
            f'{esc(", ".join(item.get("source_domains", [])))}</p>'
            f'<details><summary>Review source summary</summary><p>{esc(item.get("summary"))}</p></details>'
            f'<ul>{"".join(links)}</ul>'
            '</article>'
        )
    notes = "".join(f"<li>{esc(note)}</li>" for note in report["limitations"])
    return (
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>TrendPulse Hindi editorial review queue</title>"
        "<style>body{font:16px/1.55 system-ui,sans-serif;max-width:980px;margin:32px auto;padding:0 16px;color:#202124}"
        ".item{border:1px solid #ddd;border-radius:12px;padding:18px;margin:16px 0}"
        ".meta{color:#5f6368;font-size:13px}h1{font-size:28px}h2{font-size:20px}"
        "a{overflow-wrap:anywhere}summary{cursor:pointer}</style><body>"
        "<h1>TrendPulse — Hindi editorial review queue</h1>"
        f"<p>Generated {esc(report['generated_at'])}. Workflow artifact; accessible to repository readers, not published as a website page.</p>"
        f"{summary}<h2>Items for human review</h2>{''.join(cards)}"
        f"<h2>Limitations</h2><ul>{notes}</ul></body></html>"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", default="review.json")
    parser.add_argument("--json", default="hindi-review-triage.json")
    parser.add_argument("--html", default="hindi-review-triage.html")
    args = parser.parse_args()
    report = build_report(args.review)
    Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    Path(args.html).write_text(render_html(report), encoding="utf-8")
    print(json.dumps({
        "total_items": report["total_items"],
        "by_language": report["by_language"],
        "by_triage_group": report["by_triage_group"],
        "items_older_than_7_days": report["items_older_than_7_days"],
        "json": args.json,
        "html": args.html,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
