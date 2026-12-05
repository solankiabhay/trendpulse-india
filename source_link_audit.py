#!/usr/bin/env python3
"""Audit publisher URLs in posts.json without treating reachability as truth."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


USER_AGENT = "TrendPulseIndia-LinkAudit/1.0 (+https://solankiabhay.github.io/trendpulse-india/)"
BROKEN_CODES = {404, 410}


def normalise_url(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password:
            return None
        return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))
    except ValueError:
        return None


def collect_sources(data, limit=500):
    """Collect unique source URLs, retaining the first post that references each."""
    found = {}
    posts = data.get("posts", []) if isinstance(data, dict) else []
    for post in posts:
        if not isinstance(post, dict):
            continue
        for source in post.get("sources", []):
            if not isinstance(source, dict):
                continue
            url = normalise_url(source.get("url"))
            if not url:
                continue
            found.setdefault(url, {
                "url": url,
                "publisher": str(source.get("publisher") or ""),
                "title": str(source.get("title") or ""),
                "post_id": str(post.get("id") or ""),
            })
            if len(found) >= limit:
                return list(found.values())
    return list(found.values())


def check_url(item, timeout=8, opener=None):
    """Use a small ranged GET; 404/410 are broken, access blocks are not."""
    url = item["url"]
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Range": "bytes=0-1023", "Accept": "text/html,*/*;q=0.8"},
        method="GET",
    )
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            code = getattr(response, "status", None) or response.getcode()
            final_url = response.geturl()
            response.read(1024)
        status = "reachable" if 200 <= code < 400 else ("broken" if code in BROKEN_CODES else "blocked")
        return {**item, "status": status, "http_status": code, "final_url": final_url, "error": ""}
    except urllib.error.HTTPError as exc:
        code = exc.code
        status = "broken" if code in BROKEN_CODES else ("blocked" if code in {401, 403, 405, 429} else "error")
        return {**item, "status": status, "http_status": code, "final_url": exc.geturl(), "error": str(exc)[:240]}
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ValueError) as exc:
        return {**item, "status": "error", "http_status": None, "final_url": "", "error": str(exc)[:240]}


def run_audit(posts_path, output_path, limit=500, timeout=8, workers=8):
    data = json.loads(Path(posts_path).read_text(encoding="utf-8"))
    sources = collect_sources(data, limit=limit)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(lambda item: check_url(item, timeout=timeout), sources))
    counts = {key: sum(row["status"] == key for row in results)
              for key in ("reachable", "broken", "blocked", "error")}
    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "scope": "Unique publisher source URLs referenced by posts.json",
        "note": "Reachability is not verification of authenticity, accuracy, independence, or editorial quality. 401/403/405/429 are not labelled broken.",
        "total": len(results),
        "counts": counts,
        "results": results,
    }
    Path(output_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"total": len(results), "counts": counts, "output": str(output_path)}))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--posts", default="posts.json")
    parser.add_argument("--output", default="source-link-health.json")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--timeout", type=float, default=8)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    run_audit(args.posts, args.output, max(0, args.limit), max(1, args.timeout), max(1, args.workers))


if __name__ == "__main__":
    main()
