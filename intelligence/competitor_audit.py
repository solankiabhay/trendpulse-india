#!/usr/bin/env python3
"""Collect a small, respectful daily snapshot of public competitor homepage metadata.

This deliberately does not estimate visits, scrape article bodies, or infer audience
size. Those metrics require a trustworthy third-party panel or first-party access.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

USER_AGENT = "TrendPulseIndia-CompetitorMetadataBot/1.0 (+https://solankiabhay.github.io/trendpulse-india/)"
MAX_BYTES = 1_000_000
DEFAULT_TIMEOUT = 12


class MetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.in_title = False
        self.description = ""
        self.og_title = ""
        self.canonical = ""
        self.language = ""
        self.h1_count = 0
        self.article_count = 0
        self.jsonld_types = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.h1_count += 1
        elif tag == "article":
            self.article_count += 1
        elif tag == "html":
            self.language = attrs.get("lang", "")
        elif tag == "meta":
            name = (attrs.get("name") or "").lower()
            prop = (attrs.get("property") or "").lower()
            content = (attrs.get("content") or "").strip()
            if name == "description":
                self.description = content[:500]
            elif prop == "og:title":
                self.og_title = content[:300]
        elif tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            self.canonical = attrs.get("href", "")[:1000]
        elif tag == "script" and (attrs.get("type") or "").lower() == "application/ld+json":
            self._in_jsonld = True
            self._jsonld_parts = []
        elif getattr(self, "_in_jsonld", False) and tag not in ("script",):
            pass

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "script" and getattr(self, "_in_jsonld", False):
            raw = "".join(getattr(self, "_jsonld_parts", []))
            try:
                self._collect_types(json.loads(raw))
            except (ValueError, TypeError):
                pass
            self._in_jsonld = False
            self._jsonld_parts = []

    def handle_data(self, data):
        if self.in_title and len("".join(self.title_parts)) < 500:
            self.title_parts.append(data)
        if getattr(self, "_in_jsonld", False):
            self._jsonld_parts.append(data)

    def _collect_types(self, value):
        if isinstance(value, dict):
            kind = value.get("@type")
            if isinstance(kind, str):
                self.jsonld_types.add(kind)
            elif isinstance(kind, list):
                self.jsonld_types.update(x for x in kind if isinstance(x, str))
            for child in value.values():
                self._collect_types(child)
        elif isinstance(value, list):
            for child in value:
                self._collect_types(child)

    def result(self):
        return {
            "title": " ".join("".join(self.title_parts).split())[:300],
            "description": self.description,
            "og_title": self.og_title,
            "canonical": self.canonical,
            "html_language": self.language,
            "h1_count": self.h1_count,
            "article_element_count": self.article_count,
            "jsonld_types": sorted(self.jsonld_types),
        }


def fetch_homepage(url: str, timeout: int = DEFAULT_TIMEOUT, opener=None) -> dict:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        return {"status": "invalid_url", "error": "Only absolute HTTPS URLs are accepted."}
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "")
            if "html" not in content_type.lower():
                return {"status": "skipped", "error": "Homepage did not return HTML.", "http_status": response.status}
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                body = body[:MAX_BYTES]
            encoding = "utf-8"
            try:
                charset = content_type.split("charset=", 1)[1].split(";", 1)[0].strip()
                if charset:
                    encoding = charset
            except IndexError:
                pass
            parser = MetadataParser()
            parser.feed(body.decode(encoding, errors="replace"))
            metadata = parser.result()
            canonical = metadata.get("canonical", "")
            if canonical:
                absolute = urllib.parse.urljoin(url, canonical)
                if urllib.parse.urlparse(absolute).scheme not in ("http", "https"):
                    metadata["canonical"] = ""
                else:
                    metadata["canonical"] = absolute
            return {"status": "ok", "http_status": response.status, **metadata}
    except urllib.error.HTTPError as exc:
        return {"status": "http_error", "http_status": exc.code, "error": str(exc)[:300]}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"status": "fetch_error", "error": str(exc)[:300]}


def collect(config_path: Path, output_path: Path, now=None, opener=None, delay=1.0):
    config = json.loads(config_path.read_text(encoding="utf-8"))
    checked_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    previous = {}
    if output_path.exists():
        try:
            old = json.loads(output_path.read_text(encoding="utf-8"))
            previous = {item.get("id"): item for item in old.get("competitors", [])}
        except (OSError, ValueError, AttributeError):
            previous = {}
    snapshots = []
    for index, competitor in enumerate(config.get("competitors", [])):
        if index and delay:
            time.sleep(delay)
        result = fetch_homepage(competitor["url"], opener=opener)
        snapshots.append({
            "id": competitor["id"],
            "name": competitor["name"],
            "url": competitor["url"],
            "checked_at": checked_at,
            "previous_checked_at": previous.get(competitor["id"], {}).get("checked_at"),
            "metrics_scope": "public_homepage_metadata_only",
            **result,
        })
    output = {
        "schema_version": 1,
        "market": config.get("market", "IN"),
        "generated_at": checked_at,
        "notice": "This snapshot measures public homepage metadata only. It does not measure visits, unique users, search rankings, or social reach.",
        "competitors": snapshots,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("intelligence/competitors.json"))
    parser.add_argument("--output", type=Path, default=Path("data/competitor_snapshots.json"))
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()
    result = collect(args.config, args.output, delay=max(0.0, args.delay))
    ok = sum(item["status"] == "ok" for item in result["competitors"])
    print(f"Competitor metadata snapshots: {ok}/{len(result['competitors'])} successful; audience metrics were not collected.")


if __name__ == "__main__":
    main()
