#!/usr/bin/env python3
"""Read-only editorial quality audit for TrendPulse posts.json.

This tool reports structural warning signals. It cannot decide whether an
article is original, accurate, useful, or AdSense-eligible; human review is
required. It never edits or republishes content.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path


def words(value: str) -> list[str]:
    return re.findall(r"\b[\w'-]+\b", value or "", flags=re.UNICODE)


def normalized_paragraphs(value: str) -> list[str]:
    return [
        re.sub(r"\s+", " ", part).strip().casefold()
        for part in re.split(r"\n\s*\n|(?<=[.!?])\s+", value or "")
        if len(words(part)) >= 8
    ]


def audit(posts: list[dict]) -> dict:
    by_language: dict[str, Counter] = {}
    flagged = []
    for post in posts:
        lang = post.get("lang") if post.get("lang") in {"en", "hi"} else "unknown"
        stats = by_language.setdefault(lang, Counter())
        stats["posts"] += 1
        summary = post.get("source_summary") or post.get("summary") or ""
        body = post.get("article_body") or ""
        summary_words = len(words(summary))
        body_words = len(words(body))
        if not body:
            stats["missing_article_body"] += 1
        if summary_words < 60:
            stats["summary_under_60_words"] += 1
        if len(summary) < 160:
            stats["summary_under_160_chars"] += 1
        paragraphs = normalized_paragraphs(body)
        duplicates = len(paragraphs) - len(set(paragraphs))
        if duplicates:
            stats["repeated_body_paragraphs"] += duplicates
        reasons = []
        if not body:
            reasons.append("missing_article_body")
        if summary_words < 60:
            reasons.append("source_summary_under_60_words")
        if duplicates:
            reasons.append("repeated_body_paragraphs")
        if reasons:
            flagged.append({
                "id": post.get("id", ""),
                "lang": lang,
                "title": post.get("title", ""),
                "reasons": reasons,
                "summary_words": summary_words,
                "body_words": body_words,
            })
    return {
        "scope": "structural warning signals only; not an originality or AdSense verdict",
        "total_posts": len(posts),
        "by_language": {key: dict(value) for key, value in sorted(by_language.items())},
        "flagged_count": len(flagged),
        "flagged": flagged,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="posts.json", help="Path to posts.json")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args()
    path = Path(args.input)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Cannot read {path}: {exc}", file=sys.stderr)
        return 2
    posts = payload.get("posts", []) if isinstance(payload, dict) else payload
    if not isinstance(posts, list) or any(not isinstance(item, dict) for item in posts):
        print("Expected a JSON object with a 'posts' array of objects (or an array).", file=sys.stderr)
        return 2
    report = audit(posts)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Editorial structure audit: {report['total_posts']} posts")
        print("Warning signals only; human review is required.")
        for lang, metrics in report["by_language"].items():
            print(f"  {lang}: {metrics}")
        print(f"Flagged records: {report['flagged_count']}")
        for item in report["flagged"][:25]:
            print(f"  {item['id']} [{item['lang']}] {', '.join(item['reasons'])}: {item['title']}")
        if report["flagged_count"] > 25:
            print(f"  ... and {report['flagged_count'] - 25} more (use --json)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
