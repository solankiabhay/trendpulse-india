#!/usr/bin/env python3
"""Read-only quality signals for generated TrendPulse article pages.

This is a triage aid, not a fact-checker or a substitute for editorial review.
It evaluates visible context, source-link breadth, basic metadata and repetition.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import engine


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.canonical = ""
        self.title = []
        self.h1 = []
        self.heading = ""
        self._capture = None
        self._paragraph = []
        self.context_paragraphs = []
        self.source_urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("name") or attrs.get("property") or "").lower()
            if key:
                self.meta[key] = attrs.get("content", "")
        elif tag == "link" and attrs.get("rel", "").lower() == "canonical":
            self.canonical = attrs.get("href", "")
        elif tag == "title":
            self._capture = "title"
        elif tag == "h1":
            self._capture = "h1"
        elif tag == "h2":
            self._capture = "heading"
            self._heading_buffer = []
        elif tag == "p" and self.heading.casefold() in {"what happened", "क्या हुआ"}:
            self._capture = "paragraph"
            self._paragraph = []
        elif tag == "a":
            href = attrs.get("href", "")
            host = (urlsplit(href).hostname or "").lower().removeprefix("www.")
            if href.startswith(("https://", "http://")) and host and host != "news.google.com" and not host.endswith("github.io"):
                self.source_urls.append(href)

    def handle_endtag(self, tag):
        if tag == "title" and self._capture == "title":
            self._capture = None
        elif tag == "h1" and self._capture == "h1":
            self._capture = None
        elif tag == "h2" and self._capture == "heading":
            self.heading = " ".join(self._heading_buffer).strip()
            self._capture = None
        elif tag == "p" and self._capture == "paragraph":
            value = " ".join("".join(self._paragraph).split()).strip()
            if value:
                self.context_paragraphs.append(value)
            self._capture = None

    def handle_data(self, data):
        if self._capture == "title":
            self.title.append(data)
        elif self._capture == "h1":
            self.h1.append(data)
        elif self._capture == "heading":
            self._heading_buffer.append(data)
        elif self._capture == "paragraph":
            self._paragraph.append(data)


def audit_article(path: Path, now=None, post=None, cfg=None, sitemap_urls=None):
    now = now or datetime.now(timezone.utc)
    parser = ArticleParser()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    title = " ".join("".join(parser.h1 or parser.title).split()).strip()
    context = "\\n\\n".join(parser.context_paragraphs).strip()
    words = re.findall(r"\b[\w’'-]+\b", context, flags=re.UNICODE)
    domains = sorted({(urlsplit(url).hostname or "").lower().removeprefix("www.")
                      for url in parser.source_urls if urlsplit(url).hostname})
    robots = parser.meta.get("robots", "").lower()
    published = parser.meta.get("article:published_time", "")
    age_days = None
    if published:
        try:
            published_dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
            if published_dt.tzinfo is None:
                published_dt = published_dt.replace(tzinfo=timezone.utc)
            age_days = max(0, (now - published_dt.astimezone(timezone.utc)).days)
        except ValueError:
            pass

    flags = []
    score = 100
    if len(words) < 60:
        flags.append("thin_context_under_60_words")
        score -= 35
    if engine.source_excerpt_rollup_needs_refresh(context):
        flags.append("source_excerpt_rollup")
        score -= 25
    if len(domains) < 2:
        flags.append("fewer_than_2_distinct_source_domains")
        score -= 20
    if not parser.meta.get("description"):
        flags.append("missing_meta_description")
        score -= 10
    if not parser.canonical:
        flags.append("missing_canonical_url")
        score -= 10
    if not published or age_days is None:
        flags.append("missing_or_invalid_publish_time")
        score -= 5
    if len(parser.context_paragraphs) > 1:
        normalized = [re.sub(r"[^\w]+", " ", p.casefold()).strip()
                      for p in parser.context_paragraphs]
        if len(set(normalized)) < len(normalized):
            flags.append("repeated_context_paragraph")
            score -= 15
    if "noindex" in robots:
        flags.append("page_is_noindex")
    if age_days is not None and age_days > 7:
        flags.append("published_over_7_days_ago")

    index_reasons = engine.indexability_reasons(post, cfg) if post is not None and cfg is not None else []
    return {
        "path": path.as_posix(),
        "language": path.parent.parent.name if path.parent.parent.name in {"en", "hi"} else "unknown",
        "title": title,
        "quality_score": max(0, score),
        "context_word_count": len(words),
        "context_paragraph_count": len(parser.context_paragraphs),
        "source_link_count": len(parser.source_urls),
        "distinct_source_domains": domains,
        "published_age_days": age_days,
        "robots": robots,
        "is_indexable_by_pipeline": (not index_reasons) if post is not None and cfg is not None else None,
        "indexability_reasons": index_reasons,
        "in_sitemap": (path.as_posix() in (sitemap_urls or set())) if sitemap_urls is not None else None,
        "flags": flags,
    }


def build_report(root: Path, now=None):
    articles = []
    posts_path = root / "posts.json"
    posts_doc = json.loads(posts_path.read_text(encoding="utf-8")) if posts_path.exists() else {}
    posts = posts_doc.get("posts", []) if isinstance(posts_doc, dict) else []
    post_by_url = {str(item.get("url")): item for item in posts if isinstance(item, dict) and item.get("url")}
    config_path = root / "config.json"
    cfg = engine.load_config(config_path) if config_path.exists() else dict(engine.DEFAULTS)
    sitemap_path = root / "sitemap.xml"
    sitemap_urls = set()
    if sitemap_path.exists():
        try:
            sitemap_root = __import__("xml.etree.ElementTree", fromlist=["ElementTree"]).parse(sitemap_path).getroot()
            site_base_path = urlsplit(str(cfg.get("site_url", ""))).path.strip("/")
            for node in sitemap_root.iter():
                if node.tag.rsplit("}", 1)[-1] != "loc":
                    continue
                url_path = urlsplit(node.text or "").path.strip("/")
                if site_base_path and (url_path == site_base_path or url_path.startswith(site_base_path + "/")):
                    url_path = url_path[len(site_base_path):].lstrip("/")
                if url_path:
                    sitemap_urls.add((root / url_path).as_posix())
        except (ValueError, OSError):
            sitemap_urls = set()
    for language in ("en", "hi"):
        directory = root / language / "posts"
        if directory.exists():
            for path in sorted(directory.glob("*.html")):
                rel_path = path.relative_to(root).as_posix()
                post = post_by_url.get(rel_path)
                articles.append(audit_article(path, now=now, post=post, cfg=cfg,
                                              sitemap_urls=sitemap_urls if sitemap_path.exists() else None))
    by_language = {}
    for language in ("en", "hi"):
        rows = [item for item in articles if item["language"] == language]
        reasons = Counter(reason for item in rows for reason in item["indexability_reasons"])
        by_language[language] = {
            "articles": len(rows),
            "average_quality_score": round(sum(x["quality_score"] for x in rows) / len(rows), 1) if rows else None,
            "thin_context": sum("thin_context_under_60_words" in x["flags"] for x in rows),
            "single_or_zero_source_domain": sum("fewer_than_2_distinct_source_domains" in x["flags"] for x in rows),
            "noindex": sum("page_is_noindex" in x["flags"] for x in rows),
            "pipeline_indexable": sum(x["is_indexable_by_pipeline"] is True for x in rows),
            "pipeline_blocked": sum(x["is_indexable_by_pipeline"] is False for x in rows),
            "in_sitemap": sum(x["in_sitemap"] is True for x in rows),
            "indexability_reasons": dict(sorted(reasons.items())),
        }
    flag_counts = Counter(flag for item in articles for flag in item["flags"])
    return {
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "methodology": {
            "purpose": "Mechanical triage signals for editorial review; not a fact-check or quality certification.",
            "context_threshold_words": 60,
            "source_diversity_threshold_domains": 2,
            "score": "Starts at 100 and deducts for thin context, low source-domain breadth, missing metadata and repeated context.",
            "limitations": [
                "Publisher count and domain diversity do not prove independent reporting or factual agreement.",
                "Word count does not measure accuracy, originality, fairness, usefulness or Hindi fluency.",
                "A noindex flag is reported as a status, not treated as a content-quality failure.",
                "Automated signals require human editorial review before publication or indexing decisions."
            ],
        },
        "summary": {
            "total_articles": len(articles),
            "by_language": by_language,
            "flag_counts": dict(sorted(flag_counts.items())),
        },
        "articles": articles,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent,
                        help="Repository root containing en/posts and hi/posts")
    parser.add_argument("--output", type=Path, help="Optional JSON report destination")
    args = parser.parse_args()
    report = build_report(args.root)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")


if __name__ == "__main__":
    main()
