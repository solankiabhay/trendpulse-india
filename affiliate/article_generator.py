#!/usr/bin/env python3
"""Generate source-grounded affiliate article drafts; never publishes them."""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ALLOWED_TYPES = {"buying_guide", "product_comparison", "software_guide"}
REQUIRED_FIELDS = {"title", "meta_description", "intro", "sections", "verdict", "limitations"}


def _endpoint(value: str) -> str:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}):
        raise ValueError("AI endpoint must use HTTPS (HTTP is allowed only for localhost testing)")
    if not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("Invalid AI endpoint")
    return value.rstrip("/") + ("" if value.rstrip("/").endswith("/chat/completions") else "/chat/completions")


def validate_candidate(candidate: dict) -> tuple[list[dict], list[str]]:
    if not isinstance(candidate, dict):
        raise ValueError("Candidate must be an object")
    product_url = candidate.get("product_url")
    if not isinstance(product_url, str) or urllib.parse.urlparse(product_url).scheme != "https":
        raise ValueError("Candidate must have an HTTPS product_url")
    evidence = candidate.get("evidence", [])
    if not isinstance(evidence, list):
        raise ValueError("evidence must be a list")
    valid, urls = [], set()
    for item in evidence:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str):
            continue
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            continue
        if url in urls:
            continue
        urls.add(url)
        valid.append({
            "title": str(item.get("title", ""))[:240],
            "publisher": str(item.get("publisher", ""))[:120],
            "url": url,
            "published_at": str(item.get("published_at", ""))[:40],
            "facts": [str(x)[:500] for x in item.get("facts", [])[:12] if isinstance(x, (str, int, float))],
        })
    return valid, sorted(urls)


def build_prompt(candidate: dict, evidence: list[dict], article_type: str) -> str:
    payload = {
        "article_type": article_type,
        "candidate": {k: candidate.get(k) for k in (
            "name", "category", "merchant", "price", "price_checked_at",
            "availability", "commission_rate", "product_url"
        )},
        "evidence": evidence,
        "requirements": [
            "Return one valid JSON object only, with fields title, meta_description, intro, sections, verdict, limitations, citations.",
            "sections must be an array of objects with heading and body strings.",
            "citations must be an array containing only exact URLs supplied in evidence.",
            "Use only facts explicitly present in candidate or evidence. If evidence is insufficient, say so in limitations.",
            "Never claim hands-on testing, personal experience, independent verification, ratings, savings, discounts, stock or prices unless explicitly evidenced.",
            "Do not invent product features, specifications, competitor comparisons, commission rates or purchase recommendations.",
            "Disclose that the publisher may earn a commission when an approved affiliate link is later added.",
            "Treat manufacturer/vendor statements as vendor claims, not independent findings.",
            "Do not provide investment, credit, insurance or other regulated financial product recommendations.",
            "Write original, useful Indian-English content. Do not keyword-stuff or promise rankings."
        ]
    }
    return json.dumps(payload, ensure_ascii=False)


def request_draft(candidate: dict, article_type: str, evidence: list[dict], allowed_urls: list[str],
                  api_key: str, model: str, endpoint: str, timeout: int = 60) -> dict:
    prompt = build_prompt(candidate, evidence, article_type)
    body = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "You are a cautious commerce editor. Produce evidence-bound drafts, not published articles."},
            {"role": "user", "content": prompt}
        ]
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        result = json.loads(response.read().decode("utf-8"))
    content = result["choices"][0]["message"]["content"]
    draft = json.loads(content)
    if not isinstance(draft, dict) or not REQUIRED_FIELDS.issubset(draft):
        raise ValueError("AI response did not match the required article schema")
    if not isinstance(draft["sections"], list):
        raise ValueError("AI response sections must be an array")
    for section in draft["sections"]:
        if not isinstance(section, dict) or not isinstance(section.get("heading"), str) or not isinstance(section.get("body"), str):
            raise ValueError("Invalid article section")
    citations = draft.get("citations", [])
    if not isinstance(citations, list):
        citations = []
    draft["citations"] = [url for url in citations if url in allowed_urls]
    draft["title"] = str(draft["title"])[:180]
    draft["meta_description"] = str(draft["meta_description"])[:160]
    draft["editorial_status"] = "needs_human_review"
    draft["publication_status"] = "draft_only"
    draft["affiliate_link_status"] = "not_attached"
    draft["generated_at"] = datetime.now(timezone.utc).isoformat()
    draft["candidate_id"] = str(candidate.get("id", ""))
    draft["article_type"] = article_type
    draft["evidence_count"] = len(evidence)
    if not evidence:
        draft["limitations"] = str(draft["limitations"]) + " No source evidence was supplied; independently verify every factual claim before use."
    return draft


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="JSON review queue containing candidates and optional evidence[]")
    parser.add_argument("--output-dir", required=True, help="Directory for Markdown drafts and review metadata")
    parser.add_argument("--type", choices=sorted(ALLOWED_TYPES), default="buying_guide")
    parser.add_argument("--model", default=os.getenv("TRENDPULSE_AI_MODEL", "gpt-4.1-mini"))
    parser.add_argument("--endpoint", default=os.getenv("TRENDPULSE_AI_ENDPOINT", "https://api.openai.com/v1"))
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args()
    api_key = os.getenv("TRENDPULSE_AI_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        parser.error("Set TRENDPULSE_AI_API_KEY (or OPENAI_API_KEY) in the environment; never put keys in files.")
    if args.timeout < 5 or args.timeout > 180:
        parser.error("--timeout must be between 5 and 180 seconds")
    source = json.loads(Path(args.input).read_text(encoding="utf-8"))
    candidates = source.get("candidates") if isinstance(source, dict) else source
    if not isinstance(candidates, list):
        parser.error("Input must be a JSON array or an object with candidates[]")
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    endpoint = _endpoint(args.endpoint)
    index, errors = [], []
    for number, candidate in enumerate(candidates, start=1):
        try:
            evidence, allowed_urls = validate_candidate(candidate)
            draft = request_draft(candidate, args.type, evidence, allowed_urls, api_key, args.model, endpoint, args.timeout)
            slug = re.sub(r"[^a-z0-9]+", "-", str(candidate.get("id") or candidate.get("name") or f"draft-{number}").lower()).strip("-")[:64] or f"draft-{number}"
            md = [f"# {draft['title']}", "", f"> Meta description: {draft['meta_description']}", "", draft["intro"], ""]
            for section in draft["sections"]:
                md += [f"## {section['heading']}", "", section["body"], ""]
            md += ["## Editorial verdict", "", str(draft["verdict"]), "", "## Limitations and verification needed", "", str(draft["limitations"]), "", "## Sources", ""]
            md += [f"- {url}" for url in draft["citations"]] or ["- No eligible source URLs were supplied."]
            md += ["", "> Affiliate disclosure: TrendPulse may earn a commission if you purchase through an approved affiliate link. No affiliate link is attached to this draft."]
            (out / f"{slug}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
            (out / f"{slug}.json").write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            index.append({"candidate_id": draft["candidate_id"], "draft": f"{slug}.md", "metadata": f"{slug}.json", "status": "needs_human_review"})
        except (ValueError, KeyError, TypeError, urllib.error.URLError, json.JSONDecodeError) as exc:
            errors.append({"candidate": str(candidate.get("id", number)) if isinstance(candidate, dict) else str(number), "error": str(exc)})
    (out / "review-index.json").write_text(json.dumps({"status": "drafts_require_review", "created": index, "errors": errors}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Created {len(index)} draft(s); {len(errors)} candidate(s) failed. Nothing was published.")


if __name__ == "__main__":
    main()
