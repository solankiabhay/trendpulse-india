#!/usr/bin/env python3
"""Check the health of source article links in the published TrendPulse corpus."""
from __future__ import annotations
import argparse
import concurrent.futures
import json
import logging
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("link_health")
USER_AGENT = "TrendPulseIndia-LinkHealth/1.0 (+https://solankiabhay.github.io/trendpulse-india/)"
RESTRICTED_CODES = {401, 403, 429}
BROKEN_CODES = {404, 410}
HEAD_FALLBACK_CODES = {403, 405, 501}


def normalize_url(value: str) -> str | None:
    """Return a safe, stable HTTP(S) URL, or None for invalid input."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urllib.parse.urlsplit(value.strip())
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return None
        port = parts.port
        host = parts.hostname.encode("idna").decode("ascii").lower()
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{port}" if port is not None else host
        if parts.username or parts.password:
            return None
        return urllib.parse.urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))
    except (ValueError, UnicodeError):
        return None


def _request(url: str, method: str, timeout: float) -> int:
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Range": "bytes=0-0",
    }, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.getcode() or 0)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def check_url(url: str, timeout: float = 8.0) -> dict:
    """Check a source URL using HEAD, with GET fallback for common HEAD blocks."""
    normalized = normalize_url(url)
    if not normalized:
        return {"url": url, "status": "invalid_url", "http_status": None}
    try:
        code = _request(normalized, "HEAD", timeout)
        if code in HEAD_FALLBACK_CODES:
            code = _request(normalized, "GET", timeout)
        if 200 <= code < 400:
            status = "healthy"
        elif code in BROKEN_CODES:
            status = "broken"
        elif code in RESTRICTED_CODES:
            status = "restricted"
        elif code == 0:
            status = "unknown"
        elif 500 <= code < 600:
            status = "server_error"
        else:
            status = "http_error"
        return {"url": normalized, "status": status, "http_status": code}
    except (TimeoutError, socket.timeout) as exc:
        return {"url": normalized, "status": "timeout", "http_status": None, "error": type(exc).__name__}
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        status = "timeout" if isinstance(reason, (TimeoutError, socket.timeout)) else "connection_error"
        return {"url": normalized, "status": status, "http_status": None, "error": str(reason or exc)[:180]}
    except (OSError, ValueError) as exc:
        return {"url": normalized, "status": "connection_error", "http_status": None, "error": str(exc)[:180]}


def load_source_urls(posts_path: Path, published_path: Path,
                     limit_posts: int = 200, max_links: int = 600) -> tuple[list[dict], dict]:
    """Collect unique source URLs from the newest published posts only."""
    posts_doc = json.loads(posts_path.read_text(encoding="utf-8"))
    published_doc = json.loads(published_path.read_text(encoding="utf-8"))
    published_ids = {
        item.get("id") for item in published_doc.get("items", [])
        if isinstance(item, dict) and item.get("id")
    }
    by_id = {
        post.get("id"): post for post in posts_doc.get("posts", [])
        if isinstance(post, dict) and post.get("id") in published_ids
    }
    ordered = sorted(by_id.values(), key=lambda post: str(post.get("published_at", "")), reverse=True)
    ordered = ordered[:max(1, limit_posts)]
    seen: set[str] = set()
    records: list[dict] = []
    for post in ordered:
        for source in post.get("sources", []):
            if not isinstance(source, dict):
                continue
            normalized = normalize_url(source.get("url", ""))
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            records.append({
                "url": normalized, "post_id": post.get("id", ""),
                "post_title": post.get("title", ""), "publisher": source.get("publisher", ""),
                "source_title": source.get("title", ""), "published_at": post.get("published_at", ""),
            })
            if len(records) >= max_links:
                break
        if len(records) >= max_links:
            break
    return records, {
        "published_posts_available": len(published_ids),
        "published_posts_checked_for_links": len(ordered),
        "unique_source_links_selected": len(records),
    }


def build_report(records: list[dict], workers: int = 8, timeout: float = 8.0) -> dict:
    """Check unique URLs concurrently and attach source attribution."""
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(check_url, record["url"], timeout): record for record in records}
        for future in concurrent.futures.as_completed(futures):
            record = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {"url": record["url"], "status": "check_error", "http_status": None,
                          "error": str(exc)[:180]}
            results.append({**record, **result})
    results.sort(key=lambda item: (item.get("status") == "healthy", item["url"]))
    counts: dict[str, int] = {}
    for item in results:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checker_version": 1, "checked_count": len(results),
        "counts": counts, "results": results,
    }


def markdown_summary(report: dict, scope: dict) -> str:
    counts = report.get("counts", {})
    lines = [
        "## TrendPulse source link health", "",
        f"- Generated: {report.get('generated_at', '')}",
        f"- Published posts in corpus: {scope.get('published_posts_available', 0)}",
        f"- Recent published posts sampled: {scope.get('published_posts_checked_for_links', 0)}",
        f"- Unique source links checked: {report.get('checked_count', 0)}", "",
        "| Result | Links |", "|---|---:|",
    ]
    statuses = ("healthy", "broken", "restricted", "timeout", "server_error",
                "connection_error", "http_error", "invalid_url", "check_error", "unknown")
    for status in statuses:
        if counts.get(status, 0):
            lines.append(f"| {status.replace('_', ' ').title()} | {counts[status]} |")
    failures = [item for item in report.get("results", [])
                if item.get("status") not in {"healthy", "restricted"}]
    if failures:
        lines.extend(["", "### Links needing review", ""])
        for item in failures[:25]:
            label = item.get("publisher") or item.get("url")
            lines.append(f"- **{label}** — {item.get('status')} "
                         f"(HTTP {item.get('http_status') or 'n/a'}): {item.get('url')}")
        if len(failures) > 25:
            lines.append(f"- …and {len(failures) - 25} more.")
    lines.extend([
        "", "> Restricted means the publisher denied automated access or rate-limited the checker; "
        "it is not classified as a broken link. A successful HTTP response does not verify "
        "the article's editorial accuracy or authenticity.",
    ])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--posts-file", default="posts.json")
    parser.add_argument("--published-file", default="published.json")
    parser.add_argument("--limit-posts", type=int, default=200)
    parser.add_argument("--max-links", type=int, default=600)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--output", default="link-health-report.json")
    parser.add_argument("--summary-file", default=os.environ.get("GITHUB_STEP_SUMMARY", ""))
    args = parser.parse_args(argv)
    records, scope = load_source_urls(Path(args.posts_file), Path(args.published_file),
                                      args.limit_posts, args.max_links)
    report = build_report(records, args.workers, args.timeout)
    report["scope"] = scope
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = markdown_summary(report, scope)
    if args.summary_file:
        summary_path = Path(args.summary_file)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(summary)
    else:
        print(summary)
    log.info("Wrote %d source link results to %s", report["checked_count"], output)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    raise SystemExit(main())
