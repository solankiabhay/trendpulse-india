#!/usr/bin/env python3
"""Validate and render human-reviewed TrendPulse original explainers.

This workflow is deliberately separate from RSS digests and affiliate drafts.
It never generates facts, sources, claims, or editorial approval.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

REQUIRED_SECTIONS = (
    "what_happened", "established_facts", "context",
    "india_relevance", "uncertainty", "sources_and_further_reading",
)
CHECKLIST = (
    "headline_accurate", "claims_source_checked", "no_excerpt_repackaging",
    "duplicates_removed", "names_dates_numbers_checked", "context_adds_value",
    "india_relevance_evidence_based", "uncertainty_disclosed",
    "image_rights_checked", "final_page_reviewed",
)
STATUSES = {"draft", "reviewed", "published"}
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _timestamp(value: object, field: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not value:
        errors.append(f"{field} is required (ISO-8601 timestamp)")
        return
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{field} must be a valid ISO-8601 timestamp")


def validate(record: object, for_publish: bool = False) -> list[str]:
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]

    required = ("slug", "language", "content_type", "editorial_status", "title",
                "meta_description", "editor", "sections", "sources", "review_checklist")
    for field in required:
        if not record.get(field):
            errors.append(f"{field} is required")

    slug = record.get("slug", "")
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        errors.append("slug must contain lowercase letters, numbers and single hyphens only")
    if record.get("language") != "en":
        errors.append("this first release supports English explainers only; Hindi publishing is unchanged")
    if record.get("content_type") != "original_explainer":
        errors.append("content_type must be original_explainer")
    status = record.get("editorial_status")
    if not isinstance(status, str) or status not in STATUSES:
        errors.append("editorial_status must be draft, reviewed or published")

    for field, limit in (("title", 180), ("meta_description", 160)):
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{field} must be a non-empty string")
        elif len(value.strip()) > limit:
            errors.append(f"{field} must be at most {limit} characters")

    editor = record.get("editor")
    if not isinstance(editor, dict) or not editor.get("name"):
        errors.append("editor.name is required; automated systems cannot approve an article")
    else:
        if isinstance(status, str) and status in {"reviewed", "published"} and not editor.get("reviewer"):
            errors.append("editor.reviewer is required for reviewed/published explainers")
        if isinstance(status, str) and status in {"reviewed", "published"}:
            _timestamp(editor.get("reviewed_at"), "editor.reviewed_at", errors)
    if status == "published":
        _timestamp(record.get("published_at"), "published_at", errors)
        _timestamp(record.get("last_reviewed_at"), "last_reviewed_at", errors)

    sources = record.get("sources")
    source_ids: set[str] = set()
    if not isinstance(sources, list) or not sources:
        errors.append("at least one source record is required")
        sources = []
    for index, source in enumerate(sources):
        label = f"sources[{index}]"
        if not isinstance(source, dict):
            errors.append(f"{label} must be an object")
            continue
        sid = source.get("id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"{label}.id is required")
        elif sid in source_ids:
            errors.append(f"duplicate source id: {sid}")
        else:
            source_ids.add(sid)
        for field in ("publisher", "title", "published_at", "accessed_at"):
            if not isinstance(source.get(field), str) or not source[field].strip():
                errors.append(f"{label}.{field} is required")
        url = source.get("url")
        parsed = urlsplit(url if isinstance(url, str) else "")
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            errors.append(f"{label}.url must be a public HTTPS URL")

    sections = record.get("sections")
    if not isinstance(sections, dict):
        errors.append("sections must be an object")
        sections = {}
    for key in REQUIRED_SECTIONS:
        section = sections.get(key)
        if not isinstance(section, dict):
            errors.append(f"sections.{key} is required")
            continue
        if not isinstance(section.get("heading"), str) or not section["heading"].strip():
            errors.append(f"sections.{key}.heading is required")
        if not isinstance(section.get("body"), str) or not section["body"].strip():
            errors.append(f"sections.{key}.body must contain editor-written text")
        claims = section.get("claims")
        if not isinstance(claims, list):
            errors.append(f"sections.{key}.claims must be a list (use [] when no factual claims)")
            continue
        for claim_index, claim in enumerate(claims):
            c_label = f"sections.{key}.claims[{claim_index}]"
            if not isinstance(claim, dict) or not isinstance(claim.get("text"), str) or not claim["text"].strip():
                errors.append(f"{c_label}.text is required")
                continue
            refs = claim.get("source_ids")
            if not isinstance(refs, list) or not refs:
                errors.append(f"{c_label} must cite one or more source_ids")
            else:
                for ref in refs:
                    if not isinstance(ref, str) or ref not in source_ids:
                        errors.append(f"{c_label} references unknown source id: {ref}")

    checklist = record.get("review_checklist")
    if not isinstance(checklist, dict):
        errors.append("review_checklist must be an object")
        checklist = {}
    if (isinstance(status, str) and status in {"reviewed", "published"}) or for_publish:
        for item in CHECKLIST:
            if checklist.get(item) is not True:
                errors.append(f"review_checklist.{item} must be true before publication")
    if for_publish and status != "published":
        errors.append("editorial_status must be published for publication validation")
    return errors


def render(record: dict, allow_index: bool = False) -> str:
    errors = validate(record, for_publish=True)
    if errors:
        raise ValueError("Cannot render for publication:\n- " + "\n- ".join(errors))
    if allow_index and record.get("search_index_approved") is not True:
        raise ValueError("--allow-index requires search_index_approved: true after a separate SEO review")
    robots = "index,follow" if allow_index else "noindex,follow"
    esc = lambda value: html.escape(str(value), quote=True)
    parts = [
        "<!doctype html>", '<html lang="en-IN">', "<head>",
        '<meta charset="utf-8">', '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(record['title'])} | TrendPulse India</title>",
        f'<meta name="description" content="{esc(record["meta_description"])}">',
        f'<meta name="robots" content="{robots}">',
        '<meta name="author" content="TrendPulse India">', "</head>", "<body>",
        '<main><article>', f"<h1>{esc(record['title'])}</h1>",
        f'<p class="editorial-byline">Reviewed by {esc(record["editor"]["reviewer"])} · {esc(record["last_reviewed_at"])}</p>',
    ]
    for key in REQUIRED_SECTIONS:
        section = record["sections"][key]
        parts += [f"<section><h2>{esc(section['heading'])}</h2>",
                  f"<p>{esc(section['body'])}</p></section>"]
    parts.append("<section><h2>Sources and further reading</h2><ol>")
    for source in record["sources"]:
        parts.append(
            f'<li><a href="{esc(source["url"])}" rel="noopener noreferrer">{esc(source["publisher"])}: '
            f'{esc(source["title"])}</a> (published {esc(source["published_at"])})</li>'
        )
    parts += ["</ol></section>", "</article></main>", "</body></html>"]
    return "\n".join(parts) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("validate", help="validate an explainer JSON record")
    check.add_argument("--file", required=True)
    check.add_argument("--for-publish", action="store_true")
    output = sub.add_parser("render", help="render a reviewed explainer to standalone HTML")
    output.add_argument("--file", required=True)
    output.add_argument("--output", required=True)
    output.add_argument("--allow-index", action="store_true",
                        help="only after separate SEO review and search_index_approved=true")
    args = parser.parse_args()
    try:
        record = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Cannot read editorial record: {exc}", file=sys.stderr)
        return 2
    if args.command == "validate":
        errors = validate(record, for_publish=args.for_publish)
        if errors:
            print("\n".join(f"- {item}" for item in errors), file=sys.stderr)
            return 1
        print("Editorial record is structurally valid. Human fact-checking remains essential.")
        return 0
    try:
        html_text = render(record, allow_index=args.allow_index)
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html_text, encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Rendered {target}; indexing={'enabled' if args.allow_index else 'disabled'}. Sitemap is not modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
