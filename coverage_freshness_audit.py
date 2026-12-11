#!/usr/bin/env python3
"""Read-only TrendPulse language, category, publication and RSS freshness audit."""
from __future__ import annotations

import argparse
import concurrent.futures
import email.utils
import json
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

USER_AGENT = "TrendPulseIndia-CoverageAudit/1.0 (+https://solankiabhay.github.io/trendpulse-india/)"
BLOCKED_CODES = {401, 403, 405, 429}
BROKEN_CODES = {404, 410}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def items_from(value, *keys):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in keys:
            if isinstance(value.get(key), list):
                return value[key]
    return []


def language_of(item):
    if not isinstance(item, dict):
        return "unknown"
    raw = item.get("lang") or item.get("language") or item.get("locale")
    if raw:
        lang = str(raw).lower().split("-")[0]
        if lang in {"en", "hi"}:
            return lang
    identity = str(item.get("id") or item.get("url") or "")
    prefix = identity.split("-",  1)[0].lower()
    if prefix in {"en", "hi"}:
        return prefix
    path = str(item.get("url") or "")
    for lang in ("en", "hi"):
        if path.startswith(lang + "/"):
            return lang
    return "unknown"


def parse_datetime(value):
    if not value:
        return None
    raw = str(value).strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        try:
            parsed = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def freshness_summary(posts, now):
    counts, categories, latest = {}, {}, {}
    for post in posts:
        if not isinstance(post, dict):
            continue
        lang = language_of(post)
        counts[lang] = counts.get(lang, 0) + 1
        category = str(post.get("category") or "uncategorized").lower()
        categories.setdefault(lang, {})
        categories[lang][category] = categories[lang].get(category, 0) + 1
        published = parse_datetime(post.get("published_at") or post.get("published") or post.get("date"))
        if not published:
            continue
        if lang not in latest or published > latest[lang]["_dt"]:
            latest[lang] = {"_dt": published, "published_at": published.isoformat(),
                            "title": str(post.get("title") or "")[:240]}
        age = now - published
        counts.setdefault(lang + "_freshness", {})
        for days in (1, 3, 7, 30):
            if age <= timedelta(days=days):
                key = f"{days}d"
                values = counts[lang + "_freshness"]
                values[key] = values.get(key, 0) + 1
    for row in latest.values():
        row.pop("_dt", None)
    return {"by_language": counts, "by_language_category": categories, "latest_by_language": latest}


def ledger_summary(path, *keys):
    if not path or not Path(path).exists():
        return {"available": False, "total": 0, "by_language": {}, "reasons": {}}
    entries = items_from(read_json(path), *keys)
    languages, reasons = {}, {}
    for item in entries:
        lang = language_of(item)
        languages[lang] = languages.get(lang, 0) + 1
        for reason in item.get("reasons", []) if isinstance(item, dict) else []:
            reasons[str(reason)] = reasons.get(str(reason), 0) + 1
    return {"available": True, "total": len(entries), "by_language": languages, "reasons": reasons}


def sitemap_summary(path):
    if not path or not Path(path).exists():
        return {"available": False, "total_urls": 0, "article_urls": {"en": 0, "hi": 0}}
    root = ET.parse(path).getroot()
    urls = [node.text or "" for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "loc"]
    return {"available": True, "total_urls": len(urls),
            "article_urls": {lang: sum(f"/{lang}/posts/" in url for url in urls) for lang in ("en", "hi")}}


def feed_date(element):
    for node in element.iter():
        if node.tag.rsplit("}", 1)[-1].lower() in {"pubdate", "published", "updated", "date"} and node.text:
            parsed = parse_datetime(node.text)
            if parsed:
                return parsed
    return None


def check_feed(feed, timeout=10, opener=None, now=None):
    now = now or datetime.now(timezone.utc)
    url = str(feed.get("url") or "")
    row = {"name": str(feed.get("name") or url), "url": url, "language": language_of(feed),
           "category": str(feed.get("category") or "uncategorized"),
           "enabled": feed.get("enabled", True) is not False, "status": "error",
           "http_status": None, "item_count": 0, "newest_item_at": None, "age_hours": None, "error": ""}
    if not url.startswith(("http://", "https://")):
        row.update(status="invalid_url", error="Feed URL must use HTTP or HTTPS.")
        return row
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            status = getattr(response, "status", None) or response.getcode()
            payload = response.read(2_000_000)
        row["http_status"] = status
        if status in BROKEN_CODES:
            row["status"] = "broken"
            return row
        if status in BLOCKED_CODES:
            row["status"] = "blocked"
            return row
        if not 200 <= status < 400:
            row.update(status="http_error", error=f"HTTP {status}")
            return row
        try:
            root = ET.fromstring(payload)
        except ET.ParseError as exc:
            row.update(status="invalid_feed", error=str(exc)[:200])
            return row
        entries = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1].lower() in {"item", "entry"}]
        dates = [value for value in (feed_date(node) for node in entries) if value]
        newest = max(dates) if dates else None
        row["item_count"] = len(entries)
        if newest:
            row["newest_item_at"] = newest.isoformat()
            row["age_hours"] = round(max(0.0, (now - newest).total_seconds() / 3600), 1)
        row["status"] = "empty" if not entries else (
            "stale" if newest and now - newest > timedelta(hours=72) else "healthy")
    except urllib.error.HTTPError as exc:
        row["http_status"] = exc.code
        row["status"] = "broken" if exc.code in BROKEN_CODES else (
            "blocked" if exc.code in BLOCKED_CODES else "http_error")
        row["error"] = str(exc)[:200]
    except Exception as exc:
        row.update(status="error", error=str(exc)[:200])
    return row


def build_markdown(report):
    summary = report["summary"]
    posts = summary["posts"]
    lines = ["# TrendPulse India — Coverage & Freshness Audit", "",
             f"Generated: {report['generated_at']}", "",
             "## Content snapshot", "",
             f"- Stored posts: **{posts['total']}**",
             f"- English / Hindi: **{posts['by_language'].get('en', 0)} / {posts['by_language'].get('hi', 0)}**",
             "", "| Language | 24h | 72h | 7d | 30d | Latest published story |",
             "|---|---:|---:|---:|---:|---|"]
    fresh = posts["freshness"]["by_language"]
    for lang in ("en", "hi", "unknown"):
        counts = fresh.get(lang + "_freshness", {})
        newest = posts["freshness"]["latest_by_language"].get(lang, {}).get("published_at", "No timestamp")
        lines.append(f"| {lang} | {counts.get('1d', 0)} | {counts.get('3d', 0)} | {counts.get('7d', 0)} | {counts.get('30d', 0)} | {newest} |")
    lines += ["", "## Category coverage by language", ""]
    for lang, categories in sorted(posts["freshness"]["by_language_category"].items()):
        lines += [f"### {lang}", "", "| Category | Stored stories |", "|---|---:|"]
        for category, count in sorted(categories.items(), key=lambda pair: (-pair[1], pair[0])):
            lines.append(f"| {category} | {count} |")
        lines.append("")
    for title, key in (("Published ledger", "published_ledger"), ("Review queue", "review_queue")):
        value = summary[key]
        lines += [f"## {title}", "", f"- Items: {value['total']}",
                  f"- By language: {json.dumps(value['by_language'], ensure_ascii=False, sort_keys=True)}"]
        if value["reasons"]:
            lines.append(f"- Reasons: {json.dumps(value['reasons'], ensure_ascii=False, sort_keys=True)}")
        lines.append("")
    sitemap = summary["sitemap"]
    lines += ["## Sitemap", "", f"- Total URLs: {sitemap['total_urls']}",
              f"- English article URLs: {sitemap['article_urls']['en']}",
              f"- Hindi article URLs: {sitemap['article_urls']['hi']}", "",
              "## RSS feed operations", "",
              f"- Configured: {summary['feeds']['total']}; enabled: {summary['feeds']['enabled']}; disabled: {summary['feeds']['disabled']}",
              "", "| Status | Count |", "|---|---:|"]
    for status, count in sorted(summary["feeds"]["status_counts"].items()):
        lines.append(f"| {status} | {count} |")
    lines += ["", "## Methodology and limitations", ""]
    lines.extend("- " + note for note in report["notes"])
    lines.append("")
    return "\n".join(lines)


def run_audit(config_path="config.json", posts_path="posts.json", published_path="published.json",
              review_path="review.json", sitemap_path="sitemap.xml",
              output_path="coverage-freshness-audit.json", markdown_path="coverage-freshness-audit.md",
              check_feeds=True, now=None, opener=None):
    now = now or datetime.now(timezone.utc)
    config = read_json(config_path)
    posts = items_from(read_json(posts_path), "posts")
    freshness = freshness_summary(posts, now)
    feeds = config.get("feeds", [])
    enabled = [feed for feed in feeds if feed.get("enabled", True) is not False]
    if check_feeds:
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            feed_results = list(pool.map(lambda feed: check_feed(feed, opener=opener, now=now), enabled))
    else:
        feed_results = []
    statuses = {}
    for row in feed_results:
        statuses[row["status"]] = statuses.get(row["status"], 0) + 1
    direct_hindi = [feed for feed in enabled if language_of(feed) == "hi" and
                    (urlsplit(str(feed.get("url") or "")).hostname or "").lower()
                    not in {"news.google.com", "trends.google.com"}]
    report = {
        "generated_at": now.isoformat(),
        "summary": {
            "posts": {"total": len(posts),
                "by_language": {k: v for k, v in freshness["by_language"].items() if not k.endswith("_freshness")},
                "freshness": freshness, "latest_by_language": freshness["latest_by_language"]},
            "published_ledger": ledger_summary(published_path, "items"),
            "review_queue": ledger_summary(review_path, "items"),
            "sitemap": sitemap_summary(sitemap_path),
            "feeds": {"total": len(feeds), "enabled": len(enabled), "disabled": len(feeds)-len(enabled),
                "direct_hindi_enabled": len(direct_hindi), "checked": len(feed_results),
                "status_counts": statuses,
                "by_language": {lang: sum(language_of(feed) == lang for feed in enabled) for lang in ("en", "hi")}},
        },
        "feed_results": feed_results,
        "notes": [
            "This is an operational coverage and freshness diagnostic, not a fact-check or publisher credibility score.",
            "Stored categories do not fully measure India relevance or topical completeness.",
            "posts.json, the published ledger, generated article files and sitemap represent different pipeline stages.",
            "HTTP success does not prove source authenticity, accuracy, independence, licensing rights or editorial quality.",
            "HTTP 401/403/405/429 responses are reported as blocked, not broken; transient failures are separate.",
            "Sitemap counts measure listed URLs, not Google indexing, impressions, clicks or rankings.",
        ],
    }
    Path(output_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    Path(markdown_path).write_text(build_markdown(report), encoding="utf-8")
    print(json.dumps({"posts": len(posts), "by_language": report["summary"]["posts"]["by_language"],
        "review_items": report["summary"]["review_queue"]["total"], "feeds_checked": len(feed_results),
        "feed_status_counts": statuses}, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--posts", default="posts.json")
    parser.add_argument("--published", default="published.json")
    parser.add_argument("--review", default="review.json")
    parser.add_argument("--sitemap", default="sitemap.xml")
    parser.add_argument("--output", default="coverage-freshness-audit.json")
    parser.add_argument("--markdown", default="coverage-freshness-audit.md")
    parser.add_argument("--skip-feed-checks", action="store_true")
    args = parser.parse_args()
    run_audit(args.config, args.posts, args.published, args.review, args.sitemap,
              args.output, args.markdown, check_feeds=not args.skip_feed_checks)


if __name__ == "__main__":
    main()
