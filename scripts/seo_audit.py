#!/usr/bin/env python3
"""Offline SEO integrity audit for the generated static TrendPulse site."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title_parts = []
        self.in_title = False
        self.meta = {}
        self.canonicals = []
        self.alternates = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            key = (values.get("name") or values.get("property") or "").lower()
            if key:
                self.meta[key] = values.get("content", "")
        if tag == "link" and "canonical" in values.get("rel", "").lower().split():
            self.canonicals.append(values.get("href", ""))
        if tag == "link" and "alternate" in values.get("rel", "").lower().split() and values.get("hreflang"):
            self.alternates.append((values["hreflang"], values.get("href", "")))
        if tag in {"a", "img", "script", "link", "source"}:
            key = "href" if tag in {"a", "link"} else "src"
            if values.get(key):
                self.links.append((tag, values[key]))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)

    @property
    def title(self):
        return "".join(self.title_parts).strip()


def local_target(root: Path, current: Path, raw_url: str, site_url: str):
    parsed = urlsplit(raw_url)
    if parsed.scheme in {"mailto", "tel", "javascript", "data"}:
        return None, parsed.fragment
    site = urlsplit(site_url)
    if parsed.netloc and parsed.netloc.lower() != site.netloc.lower():
        return None, parsed.fragment
    path = unquote(parsed.path)
    prefix = site.path.rstrip("/")
    if prefix and (path == prefix or path.startswith(prefix + "/")):
        path = path[len(prefix):] or "/"
    if not path:
        target = current
    elif path.startswith("/"):
        target = root / path.lstrip("/")
    else:
        target = current.parent / path
    if str(target).endswith("/"):
        target = target / "index.html"
    elif not target.suffix:
        target = target / "index.html"
    target = target.resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return target, parsed.fragment
    return target, parsed.fragment


def canonical_expected(site_url: str, rel: Path) -> str:
    path = rel.as_posix()
    if path == "index.html":
        suffix = ""
    elif path.endswith("/index.html"):
        suffix = path[:-10]
    else:
        suffix = path
    return site_url.rstrip("/") + "/" + suffix


def audit(root: Path, site_url: str):
    root = root.resolve()
    errors, warnings = [], []
    pages = sorted(root.rglob("*.html"))
    parsed_pages = {}
    canonical_owners = {}
    for page in pages:
        rel = page.relative_to(root)
        parser = PageParser()
        try:
            parser.feed(page.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"{rel}: cannot read HTML ({exc})")
            continue
        parsed_pages[page.resolve()] = parser
        if not parser.title:
            errors.append(f"{rel}: missing title")
        if not parser.meta.get("description"):
            errors.append(f"{rel}: missing meta description")
        if not parser.meta.get("viewport"):
            errors.append(f"{rel}: missing mobile viewport")
        if len(parser.canonicals) != 1:
            errors.append(f"{rel}: expected exactly one canonical, found {len(parser.canonicals)}")
        elif parser.canonicals[0] != canonical_expected(site_url, rel):
            errors.append(f"{rel}: canonical mismatch ({parser.canonicals[0]})")
        if parser.canonicals:
            canonical_owners.setdefault(parser.canonicals[0], []).append(rel.as_posix())
        for lang, href in parser.alternates:
            target, _ = local_target(root, page, href, site_url)
            if target is not None and not target.is_file():
                errors.append(f"{rel}: hreflang {lang} target missing ({href})")
        for tag, href in parser.links:
            target, _ = local_target(root, page, href, site_url)
            if target is not None and not target.is_file():
                errors.append(f"{rel}: broken internal {tag} URL ({href})")
    for canonical, owners in canonical_owners.items():
        if len(owners) > 1:
            errors.append(f"duplicate canonical {canonical}: {', '.join(owners)}")

    sitemap_targets = set()
    for sitemap_name in ("sitemap.xml", "news-sitemap.xml"):
        sitemap = root / sitemap_name
        if not sitemap.is_file():
            errors.append(f"missing {sitemap_name}")
            continue
        try:
            doc = ET.parse(sitemap)
        except ET.ParseError as exc:
            errors.append(f"{sitemap_name}: invalid XML ({exc})")
            continue
        locs = [node.text for node in doc.getroot().iter() if node.tag.endswith("loc") and node.text]
        if sitemap_name == "news-sitemap.xml" and len(locs) > 1000:
            errors.append("news-sitemap.xml: exceeds Google's 1,000 URL limit")
        for loc in locs:
            target, _ = local_target(root, root / "index.html", loc, site_url)
            if target is not None:
                if not target.is_file():
                    errors.append(f"{sitemap_name}: URL points to missing file ({loc})")
                else:
                    sitemap_targets.add(target.resolve())
        if sitemap_name == "news-sitemap.xml":
            news_ns = "{http://www.google.com/schemas/sitemap-news/0.9}"
            for item in doc.getroot().iter(news_ns + "news"):
                publication = item.find(news_ns + "publication")
                date_node = item.find(news_ns + "publication_date")
                title_node = item.find(news_ns + "title")
                if publication is None or publication.find(news_ns + "name") is None or publication.find(news_ns + "language") is None:
                    errors.append("news-sitemap.xml: incomplete publication name/language")
                if date_node is None or not date_node.text or title_node is None or not (title_node.text or "").strip():
                    errors.append("news-sitemap.xml: missing publication date or title")
                    continue
                try:
                    published = datetime.fromisoformat(date_node.text.replace("Z", "+00:00"))
                    if published.tzinfo is None:
                        published = published.replace(tzinfo=timezone.utc)
                    age = datetime.now(timezone.utc) - published.astimezone(timezone.utc)
                    if age < timedelta(0) or age > timedelta(hours=48):
                        errors.append("news-sitemap.xml: publication date outside the last 48 hours")
                except ValueError:
                    errors.append("news-sitemap.xml: invalid publication date")

    for target in sitemap_targets:
        page_data = parsed_pages.get(target)
        if page_data and "noindex" in page_data.meta.get("robots", "").lower():
            errors.append(f"sitemap includes a noindex page ({target.relative_to(root)})")

    robots = root / "robots.txt"
    if not robots.is_file():
        errors.append("missing robots.txt")
    else:
        text = robots.read_text(encoding="utf-8")
        for name in ("sitemap.xml", "news-sitemap.xml"):
            if site_url.rstrip("/") + "/" + name not in text:
                errors.append(f"robots.txt does not advertise {name}")

    return errors, warnings, len(pages)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--site-url", default="https://solankiabhay.github.io/trendpulse-india")
    args = parser.parse_args()
    errors, warnings, page_count = audit(Path(args.root), args.site_url)
    print(f"SEO audit: {page_count} HTML pages checked; {len(errors)} errors; {len(warnings)} warnings")
    for item in errors:
        print("ERROR:", item)
    for item in warnings:
        print("WARNING:", item)
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()
