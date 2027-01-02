#!/usr/bin/env python3
"""TrendPulse India pipeline (Python standard library only).

RSS/Atom discovery -> normalisation -> quality gate -> duplicate check ->
digest generation -> safe JSON writes -> static HTML/sitemap/robots rendering.

Articles are automatically compiled DIGESTS of source headlines and feed
summaries. They are not original reporting and are never presented as such.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

log = logging.getLogger("trendpulse")

MAX_FEED_BYTES = 5_000_000
SUMMARY_REFRESH_VERSION = 21
IST = timezone(timedelta(hours=5, minutes=30))
import geo  # noqa: E402  (sibling module: country attribution)

LANGS = ("en", "hi")
CATEGORIES = {
    "india": ("India", "भारत"), "world": ("World", "दुनिया"),
    "business": ("Business", "कारोबार"), "markets": ("Stock Market & Economy", "शेयर बाजार और अर्थव्यवस्था"),
    "technology": ("Technology", "तकनीक"), "ai": ("AI & Artificial Intelligence", "एआई और कृत्रिम बुद्धिमत्ता"),
    "entertainment": ("Entertainment", "मनोरंजन"), "sports": ("Sports", "खेल"),
    "science": ("Science", "विज्ञान"), "health": ("Health", "स्वास्थ्य"),
    "trending": ("Other trending topics", "अन्य ट्रेंडिंग विषय"),
    "politics": ("Politics", "राजनीति"), "gaming": ("Gaming", "गेमिंग"),
}
GTM_CONTAINER_ID = "GTM-PZBXD43X"


DEFAULTS = {
    "site_name": "TrendPulse India",
    "site_url": "https://trendpulseindia.com",
    "contact_email": "contact@example.com",
    "timeout_seconds": 15, "retries": 2, "retry_backoff_seconds": 2,
    "max_new_posts_per_run": 4, "max_age_hours": 72, "duplicate_similarity": 0.6,
    "min_title_chars": 12, "min_sources": 2, "min_summary_chars": 160,
    "max_list_items": 60, "index_min_publishers": 3,
    "max_enrich_candidates_per_run": 10, "max_refresh_attempts_per_run": 10,
    "enrichment_priority_market": "IN", "enrichment_priority_candidates": 16,
    "max_hindi_translation_candidates_per_run": 24,
    "max_review_items_per_run": 20, "max_review_items": 100, "feeds": [],
    "cluster_similarity": 0.5, "cluster_min_shared_tokens": 3, "country_page_min_items": 4,
    "market_enabled": True,
    "market_endpoint": "https://snapdata.dev/api/v1/all/in/latest.json",
    "market_meta_endpoint": "https://snapdata.dev/api/v1/meta.json",
}
POST_URL_RE = re.compile(r"^(en|hi)/posts/[A-Za-z0-9-]+\.html$")
CLICKBAIT_RE = re.compile(
    r"you won'?t believe|shocking|must[- ]see|!{2,}|\?{2,}|चौंकाने वाला|आप यकीन नहीं करेंगे", re.I)
SPECULATION_RE = re.compile(r"\b(rumou?rs?|unconfirmed|unverified claim)\b|अफवाह|अफ़वाह|अपुष्ट", re.I)


class FeedError(Exception):
    pass


class FetchError(Exception):
    pass


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- text utils
def normalize_text(s) -> str:
    s = unicodedata.normalize("NFKC", html.unescape(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def tokens(text: str) -> set:
    """Word tokens; keeps Devanagari combining marks so Hindi words stay whole."""
    out, cur = [], []
    for ch in normalize_text(text).casefold():
        if unicodedata.category(ch)[0] in "LMN":
            cur.append(ch)
        elif cur:
            out.append("".join(cur)); cur = []
    if cur:
        out.append("".join(cur))
    return {t for t in out if len(t) > 1}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0



def safe_url(u):
    """Return a normalised http(s) URL or None (rejects javascript:, ftp:, data: ...)."""
    try:
        p = urllib.parse.urlsplit((u or "").strip())
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not (k.lower().startswith("utm_") or k.lower() in ("fbclid", "gclid"))]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), ""))


def host_of(u: str) -> str:
    return urllib.parse.urlsplit(u).netloc.removeprefix("www.")


TRACKING_HOSTS = {"app.adjust.com", "adjust.com", "ad.doubleclick.net", "googleadservices.com"}
PUBLISHER_HOST_LABELS = {
    "theguardian.com": "The Guardian",
    "npr.org": "NPR",
    "cbc.ca": "CBC News",
    "globalnews.ca": "Global News",
    "bbc.co.uk": "BBC News",
    "bbc.com": "BBC News",
    "abc.net.au": "ABC News Australia",
    "sky.com": "Sky News",
}


def canonical_publisher(label: str, url: str) -> str:
    """Normalize obvious domain-as-name variants without merging unrelated publishers."""
    host = host_of(url).casefold().split(":")[0].removeprefix("www.")
    for domain, canonical in PUBLISHER_HOST_LABELS.items():
        if host == domain or host.endswith("." + domain):
            if not label or label.casefold().replace("www.", "") in {domain, host}:
                return canonical
    return normalize_text(label) or host


URL_RE = re.compile(r"https?://\S+")


def tidy(text) -> str:
    """Remove feed teaser debris: 'Read more at: <url>', bare URLs and a mid-word cut before '..'/'…'."""
    ws = lambda x: re.sub(r"\s+", " ", x).strip()  # no NFKC here: it would turn "…" into "..." and break idempotency
    # Publisher pages sometimes return HTML fragments inside feed summaries.
    # Strip tags after entity decoding so encoded markup is cleaned as well.
    raw = html.unescape(text or "")
    raw = re.sub(r"</?[A-Za-z][^>]*>", " ", raw)
    t = ws(raw)
    t = re.sub(r"Read more at:?\s*\S*", "", t, flags=re.I)
    t = ws(URL_RE.sub("", t))
    m = re.search(r"\s*\.{2,}\s*$", t)  # ".." means the feed cut mid-word; an existing "…" is left alone (idempotent)
    if m:
        t = t[: m.start()]
        t = (t.rsplit(" ", 1)[0] if " " in t else t).rstrip(" ,;:-") + "…"
    return t


def is_boilerplate_summary(text) -> bool:
    """Recognize generic Google News filler despite minor punctuation or whitespace changes."""
    t = normalize_text(text).casefold().strip(" .!:-")
    if not t:
        return False
    generic = (
        "comprehensive up-to-date news coverage, aggregated from sources all over the world by google news",
        "comprehensive up to date news coverage, aggregated from sources all over the world by google news",
    )
    return any(t == phrase or t.startswith(phrase + " ") for phrase in generic)

def summary_needs_refresh(text, min_words=60) -> bool:
    """Flag a long-looking but still thin digest for another source-enrichment attempt.

    Publisher labels and headlines can make a summary pass a character-count
    threshold while providing very little actual story context.
    """
    clean = tidy(text)
    if not clean or is_boilerplate_summary(clean):
        return True
    return len(clean.split()) < min_words

def content_context_needs_refresh(summary, article_body="", min_words=60) -> bool:
    """Require 60 distinct words across the visible digest and its sourced article body."""
    summary = tidy(summary)
    body = tidy(article_body)
    if not summary or is_boilerplate_summary(summary):
        return True
    if len(summary.split()) >= min_words:
        return False
    paragraphs = []
    seen = set()
    for part in re.split(r"\n\s*\n", summary + "\n\n" + body):
        clean = tidy(part)
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            paragraphs.append(clean)
    return len(tidy(" ".join(paragraphs)).split()) < min_words


def headline_rollup_needs_refresh(text, title="", sources=()) -> bool:
    """Detect a digest made almost entirely of source headlines rather than story context."""
    parts = [tidy(part) for part in re.split(r"\n\s*\n", text or "") if tidy(part)]
    if len(parts) < 2:
        return False
    references = [tokens(title)] + [tokens(s.get("title", "")) for s in sources if isinstance(s, dict)]
    references = [ref for ref in references if ref]
    if not references:
        return False
    matched = 0
    for part in parts:
        # Remove a publisher prefix before comparing the excerpt with its source headline.
        excerpt = re.sub(r"^[^:]{2,100}:\s*", "", part)
        similarity = max((jaccard(tokens(excerpt), ref) for ref in references), default=0.0)
        if similarity >= 0.55:
            matched += 1
    return matched / len(parts) >= 0.70


def source_excerpt_rollup_needs_refresh(text: str) -> bool:
    """Detect an article body dominated by publisher-labelled quoted snippets.

    A long collection of attributed excerpts is still a source rollup, not an
    independently useful preview or explainer. Require at least three such
    paragraphs and a 70% share to avoid flagging ordinary source attribution.
    """
    parts = [tidy(part) for part in re.split(r"\n\s*\n", text or "") if tidy(part)]
    if len(parts) < 3:
        return False
    attributed = sum(
        bool(re.match(r"^[^:\n]{2,100}(?:\s+\(additional detail\))?:\s*[“\"']", part))
        for part in parts
    )
    return attributed >= 3 and attributed / len(parts) >= 0.70


def indexability_reasons(p, cfg) -> list[str]:
    """Return the exact quality gates keeping an article out of search indexes."""
    reasons = []
    raw_summary = p.get("source_summary", "") or ""
    summary = tidy(raw_summary)
    if len(summary) < cfg["min_summary_chars"]:
        reasons.append("summary_below_minimum_length")
    # Preserve the established 60-word fallback for callers using DEFAULTS;
    # production config can explicitly raise this threshold.
    min_index_words = int(cfg.get("min_index_words", 60))
    if content_context_needs_refresh(summary, p.get("article_body", ""), min_words=min_index_words):
        reasons.append("summary_needs_refresh")
    if (headline_rollup_needs_refresh(raw_summary, p.get("title", ""), p.get("sources", []))
            and not p.get("article_body")):
        reasons.append("headline_rollup_without_article_body")
    # Apply the source-excerpt quality gate to stored articles too, not only
    # newly submitted candidates. Otherwise older quote-rollup pages can remain
    # indexable even though the publication gate would now reject them.
    if source_excerpt_rollup_needs_refresh(p.get("article_body", "")):
        reasons.append("source_excerpt_rollup")
    # Recalculate from the content actually rendered on the page. Older stored
    # posts may not carry article_length_chars; a missing cached metric must not
    # silently bypass the minimum-content gate.
    measured_length = len(tidy(summary + "\n\n" + tidy(p.get("article_body", ""))))
    if measured_length < cfg.get("min_index_article_chars", cfg.get("min_article_chars", 1500)):
        reasons.append("article_below_minimum_length")
    # Avoid indexing a page in the wrong language when its digest is clearly dominated by another script.
    lang = p.get("lang")
    if lang == "hi" and latin_ratio(summary) >= 0.40 and deva_ratio(summary) < 0.40:
        reasons.append("hindi_summary_script_mismatch")
    if lang == "en" and deva_ratio(summary) >= 0.40 and latin_ratio(summary) < 0.40:
        reasons.append("english_summary_script_mismatch")
    return reasons


def reader_visible(p, cfg) -> bool:
    """Show a clearly sourced short brief to readers without treating it as search-ready."""
    summary = tidy(p.get("source_summary") or p.get("summary", ""))
    body = tidy(p.get("article_body", ""))
    content = tidy(summary + " " + body)
    source_publishers = {
        canonical_publisher(str(s.get("publisher", "")), safe_url(s.get("url", ""))).casefold()
        for s in p.get("sources", [])
        if isinstance(s, dict) and safe_url(s.get("url", ""))
    }
    source_publishers.discard("")
    return (
        len(summary) >= int(cfg.get("min_summary_chars", 160))
        and len(content.split()) >= int(cfg.get("min_publish_words", 35))
        and len(content) >= int(cfg.get("min_publish_article_chars", 500))
        and len(source_publishers) >= int(cfg.get("min_sources", 2))
        and not promotional_content(p.get("title", ""), content)
        and not SPECULATION_RE.search(p.get("title", "") + " " + content)
    )


def indexable(p, cfg) -> bool:
    """Only summaries with enough readable context may enter search indexes."""
    return not indexability_reasons(p, cfg)



def balanced_language_order(items, priority):
    """Interleave refresh candidates by language so English volume cannot starve Hindi.

    Each language keeps its own quality/recency priority order. Hindi gets the
    first slot, then languages alternate; if one queue is empty, the others
    continue filling the available refresh budget.
    """
    buckets = {}
    for item in items:
        buckets.setdefault(item.get("lang", "en"), []).append(item)
    for bucket in buckets.values():
        bucket.sort(key=priority)
    languages = sorted(buckets, key=lambda lang: (lang != "hi", lang))
    ordered = []
    positions = {lang: 0 for lang in languages}
    remaining = sum(len(bucket) for bucket in buckets.values())
    while remaining:
        for lang in languages:
            pos = positions[lang]
            if pos < len(buckets[lang]):
                ordered.append(buckets[lang][pos])
                positions[lang] = pos + 1
                remaining -= 1
    return ordered


def seo_description(text, max_chars=155) -> str:
    """Create a concise, non-stuffed search/social description from source text."""
    parts = [tidy(part) for part in re.split(r"\n\s*\n", text or "") if tidy(part)]
    if not parts:
        return "Source-linked news digest from TrendPulse India."
    value = parts[0]
    # Source summaries often start with "Publisher: headline"; the publisher is
    # already shown beside the source link and adds little to the search snippet.
    value = re.sub(r"^[^:]{2,70}:\s*", "", value)
    value = normalize_text(value)
    if len(value) > max_chars:
        value = value[:max_chars + 1].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return value

def clean_title(title: str, publisher: str = "") -> str:
    t = normalize_text(title)
    if publisher:
        for sep in (" - ", " | ", " – "):
            suf = sep + publisher
            if t.casefold().endswith(suf.casefold()):
                return t[: -len(suf)].strip()
    return t


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def deva_ratio(t: str) -> float:
    letters = [c for c in t if unicodedata.category(c)[0] in "LM"]
    return sum("\u0900" <= c <= "\u097f" for c in letters) / len(letters) if letters else 0.0


def latin_ratio(t: str) -> float:
    letters = [c for c in t if unicodedata.category(c)[0] == "L"]
    return sum(unicodedata.name(c, "").startswith("LATIN") for c in letters) / len(letters) if letters else 0.0

def paragraph_language(text: str, default_lang: str) -> str:
    """Identify clearly single-script excerpts so mixed-language pages remain accessible."""
    deva, latin = deva_ratio(text), latin_ratio(text)
    if default_lang == "hi" and latin >= 0.55 and deva < 0.20:
        return "en"
    if default_lang == "en" and deva >= 0.55 and latin < 0.20:
        return "hi"
    return default_lang


def render_paragraph(text: str, default_lang: str) -> str:
    """Render a source paragraph with a language override only when script evidence is strong."""
    part_lang = paragraph_language(text, default_lang)
    lang_attr = f' lang="{part_lang}"' if part_lang != default_lang else ""
    return f"<p{lang_attr}>{esc(text)}</p>"


def language_ok(lang: str, title: str, summary: str = "") -> bool:
    """English titles must be mostly Latin script, Hindi titles mostly Devanagari (rejects Telugu, Gujarati, etc.).

    English items must also not be written in another Latin-script language (Spanish, French, Italian, ...).
    """
    if lang != "en":
        return deva_ratio(title) >= 0.4
    return latin_ratio(title) >= 0.7 and not foreign_latin_language(title) and not foreign_latin_language((summary or "")[:300])


# Function words that are common in other Latin-script languages but rare in English text.
_FOREIGN_WORDS = {
    "es": {"el", "los", "las", "del", "una", "por", "con", "para", "que", "más", "su", "sus", "en", "hoy", "vivo", "sobre", "entre", "tras", "pero", "como", "fue", "será", "qué", "cómo", "cuál", "ante", "ya", "están", "está", "también", "muy"},
    "fr": {"le", "les", "des", "du", "une", "est", "pour", "dans", "avec", "sur", "par", "qui", "vers", "contre", "face", "aux", "au", "chez", "après", "être", "ses", "leur"},
    "it": {"il", "gli", "della", "dello", "delle", "dei", "degli", "con", "per", "che", "una", "nel", "nella", "sono", "finisce", "contro", "tutto", "dopo", "più", "torna", "secondo"},
    "de": {"der", "die", "das", "und", "mit", "für", "ist", "nicht", "dem", "den", "ein", "eine", "auf", "zum", "zur", "vom", "bei", "über", "nach", "wird", "sich"},
    "nl": {"het", "een", "van", "voor", "met", "niet", "zijn", "wordt", "naar", "bij", "maar", "ook", "zullen", "hun"},
    "pt": {"os", "as", "uma", "não", "para", "com", "dos", "das", "pelo", "pela", "aos", "seu", "sua", "são", "está", "põe", "à", "no", "na"},
    "tr": {"bir", "bu", "ve", "için", "ile", "olacak", "maç", "çok", "daha", "gibi", "ancak", "kadar", "sebepten", "ötürü"},
}
_ENGLISH_WORDS = {
    "the", "of", "and", "to", "in", "for", "on", "with", "at", "is", "are", "as", "by", "from", "after", "over", "says",
    "will", "his", "her", "their", "has", "have", "be", "this", "that", "it", "an", "a", "new", "more", "not", "about",
    "amid", "how", "why", "what", "who", "vs", "india", "indian",
}
_FOREIGN_ACCENTS = re.compile(r"[ñçßşğıãõœ¿¡äöü]")


def foreign_latin_language(text: str) -> str:
    """Return a language code when Latin-script text is clearly not English, else an empty string."""
    words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", (text or "").lower())
    if len(words) < 3:
        return ""
    english = sum(w in _ENGLISH_WORDS for w in words)
    best, best_hits = "", 0
    for code, vocab in _FOREIGN_WORDS.items():
        hits = sum(w in vocab for w in words)
        if hits > best_hits:
            best, best_hits = code, hits
    if best_hits >= 2 and best_hits > english:
        return best
    if best_hits >= 1 and english == 0 and _FOREIGN_ACCENTS.search((text or "").lower()):
        return best
    return ""


# Affiliate / betting-promotion pages add no reporting value and weaken trust signals (and AdSense eligibility).
PROMO_RE = re.compile(
    r"\b(?:referral|promo|bonus|invite|sign[- ]?up)\s+(?:code|offer|bonus)s?\b|\bsportsbooks?\b|\bbest\s+bets?\b"
    r"|\bbetting\s+(?:offers?|promos?|bonus(?:es)?|sites?|apps?)\b|\bbookmakers?\b|\bfree\s+bets?\b", re.I)


def promotional_content(*texts) -> bool:
    return any(PROMO_RE.search(t or "") for t in texts)


def blocked_content(p) -> bool:
    """True for posts that must not be published: wrong-language English posts and betting/affiliate promotion."""
    summary = p.get("source_summary") or p.get("summary") or ""
    if promotional_content(p.get("title", ""), summary):
        return True
    if p.get("lang") == "en":
        return bool(foreign_latin_language(p.get("title", "")) or foreign_latin_language(summary[:300]))
    return False



def content_language_needs_refresh(text: str, lang: str) -> bool:
    """Detect a digest labelled Hindi that remains mostly Latin-script."""
    text = normalize_text(text)
    if not text:
        return lang == "hi"
    return lang == "hi" and deva_ratio(text) < 0.85 and latin_ratio(text) > 0.10


def translate_to_hindi(text: str) -> str:
    """Translate English text with the installed offline Argos en→hi package.

    Use the same explicit language-package lookup as the workflow smoke test.
    This avoids relying on a convenience API that may not be exposed by every
    Argos Translate release. No remote translation API or paid key is used.
    """
    text = normalize_text(text)
    if not text or deva_ratio(text) >= 0.35:
        return text
    try:
        import argostranslate.translate as argos_translate
        languages = argos_translate.get_installed_languages()
        english = next((language for language in languages if language.code == "en"), None)
        hindi = next((language for language in languages if language.code == "hi"), None)
        if english is None or hindi is None:
            log.warning("Argos en→hi language package is not installed")
            return text
        translation = english.get_translation(hindi)
        translated = normalize_text(translation.translate(text))
        if translated and deva_ratio(translated) >= 0.20:
            return translated
    except Exception as exc:
        log.warning("local English-to-Hindi translation unavailable: %s", exc)
    return text


def translate_candidate_to_hindi(candidate: dict, cfg: dict):
    """Create a Hindi edition using the locally installed Argos model only."""
    if candidate.get("lang") != "en" or not cfg.get("translate_english_to_hindi", True):
        return None
    # Some English-language feeds include Hindi-script headlines. They are
    # already native Hindi candidates and must not be relabelled as machine translations.
    if deva_ratio(candidate.get("title", "")) >= 0.35:
        return None
    title = translate_to_hindi(candidate.get("title", ""))
    summary = translate_to_hindi(candidate.get("summary", ""))
    # Headline translation must be clearly Hindi; a mixed feed teaser can be
    # improved by source enrichment, which translates matched publisher evidence too.
    if (not title or deva_ratio(title) < 0.40 or len(title) < cfg["min_title_chars"]
            or len(title) > 160 or (summary and deva_ratio(summary) < 0.20)):
        return None
    translated = dict(candidate)
    translated["lang"] = "hi"
    translated["machine_translated"] = True
    translated["image_search_title"] = candidate.get("title", "")
    # Keep the source-language headline for relevance matching while the reader-facing
    # title and excerpts are Hindi. Without this, English publisher paragraphs are
    # compared against a translated Devanagari title and useful evidence is discarded.
    translated["source_title"] = candidate.get("title", "")
    translated["title"] = title
    translated["summary"] = summary
    translated["keyword"] = translate_to_hindi(candidate.get("keyword") or "")
    translated["feed"] = (candidate.get("feed") or "English source") + " [local Hindi edition]"
    translated["sources"] = [dict(source) for source in candidate.get("sources", [])]
    if candidate.get("article_body"):
        body = translate_to_hindi(candidate["article_body"])
        translated["article_body"] = body if deva_ratio(body) >= 0.35 else ""
    translated["translated_from"] = "en"
    return translated if language_ok("hi", title) else None


def cluster_candidates(cands, cfg):
    """Merge the same story arriving from different feeds (e.g. BBC + Guardian + a Google Trends market).

    Same language, similar headline (Jaccard >= cluster_similarity and enough shared words). Sources are unioned
    by URL, Trends markets are unioned, the longest summary and first image are kept. This is what lets a direct
    single-publisher feed reach the min_sources gate and lets one story carry several 'trending in' signals.
    """
    threshold = cfg.get("cluster_similarity", 0.5)
    min_shared = cfg.get("cluster_min_shared_tokens", 3)
    clusters = []
    for c in cands:
        tk = tokens(c["title"])
        target = None
        for cl in clusters:
            if cl["lang"] != c["lang"]:
                continue
            ct = cl["_tokens"]
            if len(tk & ct) >= min_shared and jaccard(tk, ct) >= threshold:
                target = cl
                break
        if target is None:
            c = dict(c)
            c["_tokens"] = tk
            c["sources"] = list(c.get("sources", []))
            c["trend_markets"] = list(c.get("trend_markets", []))
            c["merged_feeds"] = [c.get("feed", "")]
            clusters.append(c)
            continue
        seen = {s["url"] for s in target["sources"]}
        target["sources"].extend(s for s in c.get("sources", []) if s["url"] not in seen)
        target["sources"] = target["sources"][:8]
        have = {t["country"] for t in target["trend_markets"]}
        target["trend_markets"].extend(t for t in c.get("trend_markets", []) if t["country"] not in have)
        if len(c.get("summary", "")) > len(target.get("summary", "")):
            target["summary"] = c["summary"]
            target["boilerplate_summary"] = c.get("boilerplate_summary", False)
        if not target.get("image_url") and c.get("image_url"):
            target["image_url"] = c["image_url"]
        if target.get("category") == "trending" and c.get("category") != "trending":
            target["category"] = c["category"]
        target["weight"] = max(target.get("weight", 0), c.get("weight", 0))
        if c.get("published") and (not target.get("published") or c["published"] > target["published"]):
            target["published"] = c["published"]
        target["merged_feeds"].append(c.get("feed", ""))
    for cl in clusters:
        cl.pop("_tokens", None)
    return clusters


def candidate_source_priority(candidate):
    """Prefer native Hindi publisher reporting over Hindi aggregator/MT candidates.

    Aggregator-localized and machine-translated headlines remain review-only; they
    must not occupy the small publication shortlist ahead of native Hindi reporting.
    """
    if candidate.get("lang") != "hi":
        return 0
    if has_native_hindi_publisher_evidence(candidate):
        return -1
    feed_names = [candidate.get("feed", ""), *candidate.get("merged_feeds", [])]
    normalized_names = [str(name).strip().casefold() for name in feed_names if name]
    # Clustering can retain the first (often Google News) feed as the primary
    # provenance while recording direct publisher feeds in merged_feeds.
    if any("(direct publisher feed)" in name for name in normalized_names):
        return 0
    if candidate.get("machine_translated"):
        return 2
    if any(name.startswith("google news") or "[local hindi edition]" in name
           for name in normalized_names):
        return 1
    return 0


def balanced_candidates(candidates):
    """Interleave candidates by market and language, prioritising publishable native Hindi sources."""
    markets = ("IN", "US", "GB", "CA", "AU", "AE", "DE", "CH", "SG", "NZ", "NL", "IE", "FR")
    grouped = {}
    for candidate in candidates:
        market = candidate.get("market", "IN")
        lang = candidate.get("lang", "en")
        grouped.setdefault(market, {}).setdefault(lang, []).append(candidate)
    for language_groups in grouped.values():
        for language in language_groups:
            language_groups[language].sort(
                key=lambda candidate: (
                    candidate_source_priority(candidate),
                    -candidate.get("score", 0),
                )
            )
    market_order = list(markets) + sorted(m for m in grouped if m not in markets)
    ordered = []
    while any(items for languages in grouped.values() for items in languages.values()):
        for market in market_order:
            languages = grouped.get(market, {})
            for language in ("hi", "en"):
                if languages.get(language):
                    ordered.append(languages[language].pop(0))
    return ordered


def record_market_outcome(stats, market, outcome, reasons=None):
    """Track why candidates from each market do or do not reach publication."""
    market = market or "IN"
    outcomes = stats.setdefault("market_outcomes", {})
    bucket = outcomes.setdefault(market, {
        "considered": 0, "published": 0, "duplicates": 0,
        "quality_rejected": 0, "review_only": 0,
        "invalid_generated_post": 0, "errors": 0,
        "rejection_reasons": {},
    })
    if outcome == "considered":
        bucket["considered"] += 1
    elif outcome in ("published", "duplicates", "review_only", "invalid_generated_post", "errors"):
        bucket[outcome] += 1
    elif outcome == "quality_rejected":
        bucket["quality_rejected"] += 1
    for reason in reasons or []:
        counts = bucket["rejection_reasons"]
        counts[reason] = counts.get(reason, 0) + 1


def hindi_translation_sources(candidates, limit=24):
    """Choose a bounded, market-balanced set of English candidates for Hindi editions.

    Translating every RSS candidate is wasteful: only a handful can be published
    per run. Reuse market-first ordering so a large India feed cannot starve the
    smaller international markets.
    """
    limit = max(0, int(limit))
    return [candidate for candidate in balanced_candidates(candidates)
            if candidate.get("lang") == "en"][:limit]


def enrichment_shortlist(candidates, cfg):
    """Select a bounded source-enrichment budget, prioritising the product's core market.

    Candidates guaranteed to be held for human review (machine-translated copy
    and Hindi Google News aggregator items) do not consume publisher-page fetches.
    """
    limit = max(0, int(cfg.get("max_enrich_candidates_per_run", 0)))
    if not limit:
        return set()
    ordered = balanced_candidates(candidates)
    eligible = [
        candidate for candidate in ordered
        if not candidate.get("machine_translated")
        and not requires_hindi_editorial_review(candidate, cfg)
    ]
    priority_market = str(cfg.get("enrichment_priority_market", "IN")).upper()
    priority_limit = min(limit, max(0, int(cfg.get("enrichment_priority_candidates", 0))))
    priority = [c for c in eligible if str(c.get("market", "IN")).upper() == priority_market]
    others = [c for c in eligible if str(c.get("market", "IN")).upper() != priority_market]
    selected = priority[:priority_limit]
    selected.extend(others[:limit - len(selected)])
    if len(selected) < limit:
        used = {id(candidate) for candidate in selected}
        for candidate in eligible:
            if id(candidate) not in used:
                selected.append(candidate)
                if len(selected) >= limit:
                    break
    return {id(candidate) for candidate in selected}


def clean_hindi_excerpt(text: str) -> str:
    """Keep Hindi-script excerpts and reject English leftovers in translated editions.

    English publisher evidence is translated locally with Argos before rendering;
    this final script check prevents untranslated English from appearing under a
    Hindi language label.
    """
    text = normalize_text(text)
    if not text:
        return ""
    parts = re.split(r"\s*[-–—]\s*", text)
    while len(parts) > 1:
        tail = parts[-1]
        if deva_ratio(tail) < 0.20 and latin_ratio(tail) > 0.20:
            parts.pop()
        else:
            break
    text = " – ".join(parts).strip()
    return text if deva_ratio(text) >= 0.20 else ""



def make_id(lang: str, title: str) -> str:
    h = hashlib.sha1(" ".join(sorted(tokens(title))).encode("utf-8")).hexdigest()[:10]
    return f"{lang}-{h}"


def make_slug(lang: str, title: str) -> str:
    h = make_id(lang, title).split("-", 1)[1]
    asc = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    asc = re.sub(r"[^a-z0-9]+", "-", asc.lower()).strip("-")[:60].rstrip("-")
    return f"{asc}-{h}" if asc else h


# ---------------------------------------------------------------- file safety
def atomic_write(path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o644)  # mkstemp defaults to 0600; web files must be readable
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(path, data) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def load_json(path, default, validator=None):
    """Load JSON. Corrupt/invalid files are copied to *.corrupt-<ts> and `default` is used."""
    p = Path(path)
    if not p.exists():
        return default
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if validator and not validator(data):
            raise ValueError("unexpected structure")
        return data
    except (ValueError, UnicodeDecodeError) as e:
        backup = p.with_name(f"{p.name}.corrupt-{int(time.time())}")
        shutil.copy2(p, backup)
        log.error("%s invalid (%s); backup saved as %s", p.name, e, backup.name)
        return default


def load_posts(path):
    ok = lambda d: isinstance(d, dict) and isinstance(d.get("posts"), list)
    doc = load_json(path, {"version": 1, "posts": []}, ok)
    overrides_path = Path(path).with_name("seo-overrides.json")
    if overrides_path.exists():
        try:
            overrides_doc = json.loads(overrides_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ConfigError(f"SEO overrides are not valid JSON: {exc}")
        articles = overrides_doc.get("articles", {}) if isinstance(overrides_doc, dict) else {}
        if isinstance(articles, dict):
            for post in doc["posts"]:
                override = articles.get(post.get("url"))
                if isinstance(override, dict):
                    for field in ("seo_title", "seo_description"):
                        value = override.get(field)
                        if isinstance(value, str) and value.strip():
                            post[field] = normalize_text(value)
    return doc


def load_published(path):
    ok = lambda d: isinstance(d, dict) and isinstance(d.get("items"), list)
    return load_json(path, {"version": 1, "items": []}, ok)


def load_config(path) -> dict:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config not found: {p}")
    try:
        user = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"config is not valid JSON: {e}")
    cfg = {**DEFAULTS, **user}
    cfg["site_url"] = str(cfg["site_url"]).rstrip("/")
    if not cfg["site_url"].startswith(("http://", "https://")):
        raise ConfigError("site_url must start with http:// or https://")
    for f in cfg["feeds"]:
        if not safe_url(f.get("url")):
            raise ConfigError(f"feed has invalid url: {f}")
        if f.get("lang") not in LANGS or f.get("category") not in CATEGORIES:
            raise ConfigError(f"feed needs lang in {LANGS} and a known category: {f}")
    return cfg


# ---------------------------------------------------------------- fetching
def fetch_url(url, timeout=15, retries=2, backoff=2, sleep=time.sleep) -> bytes:
    if not safe_url(url):
        raise FetchError(f"refusing unsafe URL: {url!r}")
    last = None
    for attempt in range(retries + 1):
        retry_after = None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "TrendPulseIndia/1.0 (+RSS reader)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(MAX_FEED_BYTES + 1)
            if len(data) > MAX_FEED_BYTES:
                raise FetchError("feed too large")
            return data
        except FetchError:
            raise
        except urllib.error.HTTPError as e:
            last = e
            if e.code < 500 and e.code != 429:
                break
            if e.code in (429, 503):
                retry_after = e.headers.get("Retry-After") if e.headers else None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
        if attempt < retries:
            # Exponential backoff; honor a publisher's Retry-After hint when
            # supplied, but cap it so one unhealthy feed cannot stall the run.
            delay = min(30, max(0, backoff) * (2 ** attempt))
            if retry_after:
                try:
                    server_delay = float(retry_after)
                except (TypeError, ValueError):
                    try:
                        retry_date = parsedate_to_datetime(retry_after)
                        if retry_date.tzinfo is None:
                            retry_date = retry_date.replace(tzinfo=timezone.utc)
                        server_delay = (retry_date - datetime.now(timezone.utc)).total_seconds()
                    except (TypeError, ValueError, OverflowError):
                        server_delay = 0
                delay = min(60, max(delay, server_delay, 0))
            sleep(delay)
    raise FetchError(f"{url}: {last}")


def write_feed_health_summary(stats: dict, summary_path=None) -> bool:
    """Append a concise RSS health table to GitHub Actions' job summary when available."""
    path = summary_path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return False
    health = stats.get("feed_health", [])
    counts = {
        status: sum(1 for item in health if item.get("status") == status)
        for status in ("ok", "empty", "failed")
    }
    rows = [
        "| Feed | Market | Language | Category | Status | Parsed items |",
        "|---|---|---|---|---:|---:|",
    ]
    for item in health:
        safe = lambda value: normalize_text(str(value or "")).replace("|", "\\|")
        status = item.get("status", "unknown").upper()
        if item.get("error_type"):
            status += " (" + safe(item["error_type"]) + ")"
        rows.append(
            f"| {safe(item.get('name'))} | {safe(item.get('market'))} | "
            f"{safe(item.get('lang'))} | {safe(item.get('category'))} | "
            f"{status} | {int(item.get('parsed_items', 0) or 0)} |"
        )
    report = (
        "## RSS feed health\n\n"
        f"**{counts['ok']} with items · {counts['empty']} empty · {counts['failed']} failed**\n\n"
        + "\n".join(rows) + "\n\n"
    )
    try:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(report)
        return True
    except OSError as exc:
        log.warning("could not write GitHub Actions feed-health summary: %s", exc)
        return False


# ---------------------------------------------------------------- parsing
def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _text(el, name) -> str:
    for c in el:
        if _local(c.tag) == name and (c.text or "").strip():
            return c.text.strip()
    return ""


def _link(el) -> str:
    for c in el:
        if _local(c.tag) == "link":
            href = c.get("href")
            if href and c.get("rel", "alternate") == "alternate":
                return href
            if (c.text or "").strip():
                return c.text.strip()
    return ""


class _Desc(HTMLParser):
    """Extracts text and (url, title, publisher) anchors from feed description HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.anchors, self.images = [], [], []
        self._href, self._atext, self._font, self._ftext = None, [], False, []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "img":
            image_url = safe_url(values.get("src") or values.get("data-src") or "")
            if image_url and image_url not in self.images: self.images.append(image_url)
        if tag == "a":
            self._href, self._atext = values.get("href"), []
        elif tag == "font":
            self._font, self._ftext = True, []

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.anchors.append({"url": self._href, "title": normalize_text("".join(self._atext)), "publisher": ""})
            self._href = None
        elif tag == "font" and self._font:
            self._font = False
            if self.anchors and not self.anchors[-1]["publisher"]:
                self.anchors[-1]["publisher"] = normalize_text("".join(self._ftext))

    def handle_data(self, d):
        self.text.append(d)
        if self._href is not None:
            self._atext.append(d)
        if self._font:
            self._ftext.append(d)


def _parse_item(it, feed):
    raw_title = normalize_text(_text(it, "title"))
    if not raw_title:
        return None
    publisher = ""
    for ch in it:
        if _local(ch.tag) == "source":
            publisher = normalize_text(ch.text or "")
    if not publisher and feed.get("publisher"):
        publisher = normalize_text(feed["publisher"])  # direct publisher feeds name themselves
    pub = parse_date(_text(it, "pubDate") or _text(it, "published") or _text(it, "updated") or _text(it, "date"))
    d = _Desc()
    d.feed(_text(it, "description") or _text(it, "summary") or _text(it, "content"))
    sources, seen = [], set()

    def add(t, u, p, feed_timestamp=None):
        nu = safe_url(u)
        host = host_of(nu).casefold().split(":")[0].removeprefix("www.") if nu else ""
        # Do not present ad/attribution redirectors as original reporting sources.
        if host in TRACKING_HOSTS:
            return
        if nu and nu not in seen:
            seen.add(nu)
            source = {"title": normalize_text(t), "url": nu, "publisher": canonical_publisher(p, nu)}
            # Keep only timestamps supplied for this specific source item. Related
            # recommendation links in descriptions do not inherit the parent date.
            if feed_timestamp:
                source["feed_timestamp"] = feed_timestamp.isoformat()
            sources.append(source)

    news = [c for c in it if _local(c.tag) == "news_item"]
    keyword, title = None, clean_title(raw_title, publisher)
    if news:  # Google Trends item: the keyword is not a headline, use its first news item
        keyword = raw_title
        n0_pub = normalize_text(_text(news[0], "news_item_source"))
        title = clean_title(_text(news[0], "news_item_title"), n0_pub) or raw_title
        for n in news:
            news_date = parse_date(
                _text(n, "news_item_pub_date") or _text(n, "pubDate")
                or _text(n, "published") or _text(n, "updated")
            )
            add(_text(n, "news_item_title"), _text(n, "news_item_url"),
                _text(n, "news_item_source"), news_date)
    else:
        add(title, _link(it), publisher, pub)
    # RSS descriptions often append unrelated recommendation links from a publisher.
    # A publisher already represented by the primary item/news-item URL is not an
    # additional independent source, so keep only the first link per canonical label.
    seen_publishers = {s["publisher"].casefold() for s in sources}
    for a in d.anchors:
        anchor_publisher = canonical_publisher(a["publisher"], a["url"])
        if anchor_publisher.casefold() in seen_publishers:
            continue
        add(clean_title(a["title"], a["publisher"]), a["url"], a["publisher"])
        if sources and sources[-1]["publisher"].casefold() == anchor_publisher.casefold():
            seen_publishers.add(anchor_publisher.casefold())
    text = normalize_text("".join(d.text))
    for s in sorted([raw_title, publisher] + [a["title"] for a in d.anchors] + [a["publisher"] for a in d.anchors],
                    key=len, reverse=True):
        if s:
            text = text.replace(s, " ")
    text = tidy(normalize_text(text).strip(" -–—|:·,"))
    boilerplate_summary = is_boilerplate_summary(text)
    # Preserve the publisher-supplied RSS excerpt with its primary source link.
    # Publisher pages are frequently JS-rendered or bot-blocked; the feed excerpt
    # is still first-party, source-attributed evidence and must not be discarded.
    if sources and text and len(text) >= 40 and not boilerplate_summary:
        sources[0]["rss_excerpt"] = text[:1200]
    image_url = ""
    for child in it:
        if _local(child.tag).casefold() == "enclosure" and (child.get("type") or "").casefold().startswith("image/"):
            image_url = safe_url(child.get("url", "")) or ""
            if image_url: break
    if not image_url and d.images: image_url = d.images[0]
    is_google_trend = bool(feed.get("market") and "trends.google.com/trending/rss" in feed["url"])
    return {"title": title, "keyword": keyword, "published": pub,
            "summary": text if len(text) >= 40 and not boilerplate_summary else "",
            "boilerplate_summary": boilerplate_summary, "image_url": image_url,
            "sources": sources[:6], "lang": feed["lang"], "category": feed["category"],
            "weight": feed.get("weight", 0), "feed": feed.get("name", feed["url"]),
            "market": feed.get("market", "IN"), "feed_country": feed.get("country", ""),
            "trend_traffic": _text(it, "approx_traffic") if is_google_trend else "",
            "trend_markets": ([{"country": feed["market"], "feed": feed.get("name", feed["url"])}]
                              if is_google_trend else [])}



class _MetaDescription(HTMLParser):
    """Extract publisher metadata and a few short, attributed article snippets."""

    SKIP_TAGS = {"script", "style", "nav", "footer", "aside", "form", "svg", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.descriptions = []
        self.paragraphs = []
        self.links = []
        self.images = []
        self._paragraph = None
        self._anchor_href = None
        self._anchor_text = []
        self._skip_depth = 0
        self._jsonld_script = False
        self._script_data = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        values = {str(k).lower(): normalize_text(v or "") for k, v in attrs}
        if tag == "meta":
            key = (values.get("name") or values.get("property") or "").casefold()
            if key in ("og:image", "og:image:url", "twitter:image", "twitter:image:src"):
                image_url = safe_url(values.get("content", ""))
                if image_url and image_url not in self.images: self.images.append(image_url)
            if key in ("description", "og:description", "twitter:description"):
                value = values.get("content", "")
                if len(value) >= 40 and value not in self.descriptions:
                    self.descriptions.append(value[:500])
        if tag == "script" and values.get("type", "").casefold().split(";")[0].strip() == "application/ld+json":
            self._jsonld_script = True
            self._script_data = []
        if tag == "a" and self._skip_depth == 0:
            self._anchor_href = safe_url(dict(attrs).get("href", ""))
            self._anchor_text = []
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag == "p" and self._skip_depth == 0:
            self._paragraph = []

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script" and self._jsonld_script:
            raw_json = "".join(self._script_data).strip()
            self._jsonld_script = False
            self._script_data = []
            try:
                data = json.loads(raw_json)
            except (ValueError, TypeError):
                data = None
            def visit(node):
                if isinstance(node, dict):
                    for key, value in node.items():
                        normalized_key = str(key).casefold().replace("_", "")
                        if isinstance(value, str) and len(value.strip()) >= 40:
                            clean = normalize_text(value)
                            if normalized_key in ("articlebody", "articlebodytext", "text"):
                                if clean not in self.paragraphs:
                                    self.paragraphs.append(clean[:1200])
                            elif normalized_key in ("description", "abstract"):
                                if clean not in self.descriptions:
                                    self.descriptions.append(clean[:500])
                        elif isinstance(value, (dict, list)):
                            visit(value)
                elif isinstance(node, list):
                    for child in node:
                        visit(child)
            if data is not None:
                visit(data)
        if tag == "a" and self._anchor_href:
            label = normalize_text(" ".join(self._anchor_text))
            self.links.append({"url": self._anchor_href, "text": label})
            self._anchor_href, self._anchor_text = None, []
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "p" and self._paragraph is not None:
            value = normalize_text(" ".join(self._paragraph))
            if len(value) >= 55 and value not in self.paragraphs:
                self.paragraphs.append(value[:1200])
            self._paragraph = None

    def handle_data(self, data):
        if self._jsonld_script:
            self._script_data.append(data)
        if self._skip_depth == 0:
            if self._paragraph is not None:
                self._paragraph.append(data)
            if self._anchor_href:
                self._anchor_text.append(data)


def fetch_source_page(url, timeout=8):
    """Fetch a publisher page and retain its final URL after redirects."""
    if not safe_url(url):
        raise FetchError(f"refusing unsafe source URL: {url!r}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; TrendPulseIndia/1.1; +https://trendpulseindia.com/)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            final_url = safe_url(response.geturl()) or url
            data = response.read(MAX_FEED_BYTES + 1)
        if len(data) > MAX_FEED_BYTES:
            raise FetchError("publisher page too large")
        return final_url, data
    except FetchError:
        raise
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
        raise FetchError(f"{url}: {e}") from e


def embedded_source_url(url):
    """Recover a publisher URL when a Google News RSS token contains it."""
    try:
        parsed = urllib.parse.urlsplit(url or "")
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            if key.casefold() in ("url", "u", "target"):
                candidate = safe_url(value)
                if candidate and not host_of(candidate).casefold().endswith("google.com"):
                    return candidate
        match = re.search(r"/articles/([^/?#]+)", parsed.path)
        if match:
            token = match.group(1)
            token += "=" * ((4 - len(token) % 4) % 4)
            decoded = base64.urlsafe_b64decode(token.encode("ascii"))
            for found in re.findall(rb"https?://[^\x00-\x20\"'<>]+", decoded):
                candidate = safe_url(found.decode("utf-8", errors="ignore").rstrip(".,;)]}"))
                if candidate and not host_of(candidate).casefold().endswith("google.com"):
                    return candidate
    except (ValueError, UnicodeError, base64.binascii.Error):
        return None
    return None


def _short_attributed_text(text, max_words=30):
    """Keep a short, attributed excerpt from one publisher; never mirror a full article."""
    text = tidy(text)
    # Some publisher markup joins a headline and its location/update label.
    # Add a separator at clear lower-to-title-case boundaries before a colon.
    text = re.sub(r"([a-z]{2,})([A-Z][a-z]{2,}:)", r"\1 \2", text)
    words = text.split()
    if len(words) > max_words:
        text = " ".join(words[:max_words]).rstrip(" ,;:-") + "…"
    return text


def _snippet_matches_story(snippet, title, source_title=""):
    """Reject unrelated excerpts, matching against both the clustered headline and publisher headline.

    Publishers often phrase the same story differently; source-title overlap helps
    retain relevant context without accepting arbitrary text from the page.
    """
    stop_words = {
        "about", "after", "amid", "among", "and", "are", "been", "before",
        "being", "from", "have", "into", "more", "over", "said", "says",
        "that", "the", "their", "there", "these", "they", "this", "those",
        "under", "was", "were", "what", "when", "where", "which", "while",
        "with", "will", "would", "your", "today", "latest", "update",
    }
    def meaningful_terms(text):
        return {word for word in tokens(text) if len(word) >= 4 and word not in stop_words}
    snippet_terms = meaningful_terms(snippet)
    story_terms = meaningful_terms(title) | meaningful_terms(source_title)
    return bool(story_terms & snippet_terms)

def rss_excerpt_matches_story(excerpt, story_title, source_title):
    """Trust a first-party RSS excerpt when its linked publisher headline matches the story.

    RSS excerpts are attached only to the primary item URL. Some Hindi publishers
    use different wording in the excerpt and headline, so requiring body/headline
    token overlap discards valid first-party evidence. In that case, strong
    headline-to-headline overlap is sufficient to anchor the excerpt to the story.
    """
    if _snippet_matches_story(excerpt, story_title, source_title):
        return True
    story_terms, source_terms = tokens(story_title), tokens(source_title)
    return len(source_terms) >= 3 and jaccard(story_terms, source_terms) >= 0.45


def source_is_preview(title: str) -> bool:
    """Whether a source headline is explicitly a preview or prediction."""
    return bool(re.search(r"\b(preview|predictions?|prediction)\b", normalize_text(title), re.I))


def source_title_reports_result(title: str) -> bool:
    """Whether a headline explicitly looks like match-result reporting."""
    return bool(re.search(r"\b(won|wins|beat|defeated|victory|result|scorecard|highlights)\b", normalize_text(title), re.I))


def is_generic_sports_boilerplate(text: str) -> bool:
    """Reject generic sports-organisation descriptions that contain no event reporting."""
    t = normalize_text(text).casefold().strip(" .!:-")
    patterns = (
        r"the international cricket council \(icc\) is the global governing body of cricket",
        r"the icc is the global governing body of cricket",
        r"the international cricket council is the global governing body of cricket",
        r"official website of the international cricket council",
        r"providing news, fixtures, rankings, videos, and live cricket updates",
    )
    return any(re.search(pattern, t) for pattern in patterns)


def source_is_unanchored_result_for_highlights(story_title: str, source_title: str) -> bool:
    """Avoid attaching an outcome report to a generic highlights page without event identity."""
    story = normalize_text(story_title)
    source = normalize_text(source_title)
    highlights_story = bool(re.search(r"\bhighlights?\b", story, re.I))
    story_has_result = bool(re.search(r"\b(won|wins|beat|defeated|victory|result|scorecard|\d+[- ]run win)\b", story, re.I))
    source_has_specific_outcome = bool(re.search(r"\b\d+[- ]run win\b|\bwon by \d+\b|\bdefeated\b", source, re.I))
    return highlights_story and not story_has_result and source_has_specific_outcome


def source_identity_needs_cleanup(item: dict) -> bool:
    """Prioritise digests that mix a preview with result/highlights sources."""
    sources = item.get("sources", [])
    return (
        not source_is_preview(item.get("title", ""))
        and any(source_is_preview(s.get("title", "")) for s in sources)
        and any(source_title_reports_result(s.get("title", "")) for s in sources)
    )


def source_titles_conflict(left: str, right: str) -> bool:
    """Detect explicit event-identity conflicts; shared team names alone are not enough."""
    a, b = normalize_text(left), normalize_text(right)
    match_re = re.compile(r"\bmatch\s*(?:no\.?\s*)?(\d{1,3})\b", re.I)
    ma, mb = match_re.search(a), match_re.search(b)
    if ma and mb and ma.group(1) != mb.group(1):
        return True
    # Compare dates only when both headlines state a date explicitly.
    date_re = re.compile(r"\b(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(20\d{2})\b|\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s+(20\d{2})\b", re.I)
    def date_key(text):
        m = date_re.search(text)
        if not m:
            return None
        if m.group(1):
            day, month, year = m.group(1), m.group(2), m.group(3)
        else:
            month, day, year = m.group(4), m.group(5), m.group(6)
        month_key = month[:3].casefold()
        return (int(year), month_key, int(day))
    da, db = date_key(a), date_key(b)
    return bool(da and db and da != db)


_FIRST_PERSON_RE = re.compile(r"^[\"“‘']?\s*(?:I|I['’](?:m|ve|ll|d)|We|We['’](?:re|ve|ll)|My|Our|Me)\b")


def build_evidence_digest(source_evidence, max_sources=5, max_words=90, lang="en", max_sentences_per_source=3):
    """Build a readable, attributed digest from distinct source sentences.

    * Clipped RSS/page fragments (no sentence terminator, trailing ellipsis), headline echoes, boilerplate and
      near-duplicates across publishers are never used.
    * First-person statements ("I am pleased to announce...") are skipped: shown under a publisher's name they
      would credit the publisher with the speaker's words.
    * Up to three details per publisher share one word budget. A sentence longer than its share is shortened with a
      visible ellipsis, so an excerpt is never presented as a complete sentence. Short evidence stays short.
    """
    paragraphs = []
    selected_global = []
    for item in source_evidence[:max_sources]:
        available = [tidy(x) for x in item.get("paragraphs", []) if tidy(x)]
        if not available:
            continue
        publisher = normalize_text(item.get("publisher", "Publisher")) or "Publisher"
        title = normalize_text(item.get("title", ""))
        selected = []
        for candidate in available:
            for sentence in re.split(r"(?<=[.!?।])\s+", candidate):
                sentence = tidy(sentence).strip('“”"')
                if (len(sentence.split()) < 8 or not re.search(r"[.!?।][”’\"']?$", sentence)
                        or re.search(r"(?:…|\.\.\.)$", sentence)
                        or _FIRST_PERSON_RE.match(sentence)
                        or (title and jaccard(tokens(sentence), tokens(title)) >= 0.78)
                        or is_boilerplate_summary(sentence)):
                    continue
                if any(jaccard(tokens(sentence), tokens(old)) >= 0.72 for old in selected + selected_global):
                    continue
                selected.append(sentence)
                if len(selected) >= max_sentences_per_source:
                    break
            if len(selected) >= max_sentences_per_source:
                break
        if not selected:
            continue
        per_excerpt = max(1, max_words // len(selected))
        for index, sentence in enumerate(selected):
            excerpt = sentence if len(sentence.split()) <= per_excerpt else _short_attributed_text(sentence, max_words=per_excerpt)
            if lang == "hi":
                excerpt = clean_hindi_excerpt(translate_to_hindi(excerpt))
            if excerpt:
                label = publisher if index == 0 else f"{publisher} (additional detail)"
                paragraphs.append(f'{label}: “{excerpt}”')
                selected_global.append(sentence)
    return "\n\n".join(paragraphs)


def generate_ai_article(title, lang, source_evidence):
    """Paid hosted text-generation is intentionally disabled.

    TrendPulse uses source-backed extractive summaries and the optional local
    Argos English-to-Hindi model. No API key, subscription, or paid endpoint is
    needed for the publishing workflow.
    """
    return ""

def enrich_candidate_summary(c, cfg, max_sources=5, diagnostics=None):
    """Enrich a thin digest from multiple source pages without inventing facts.

    Scan beyond the first few page paragraphs because publisher pages often put
    navigation, related stories, or promos before the article body. Keep no more
    than 22 excerpt words from any one publisher and preserve source attribution.
    """
    additions = []
    source_evidence = []
    diagnostics = diagnostics if diagnostics is not None else {}
    diagnostics.setdefault("sources_considered", 0)
    diagnostics.setdefault("conflicting_source_titles", 0)
    diagnostics.setdefault("unanchored_source_titles", 0)
    diagnostics.setdefault("invalid_source_urls", 0)
    diagnostics.setdefault("source_fetch_failures", 0)
    diagnostics.setdefault("sources_without_relevant_content", 0)
    diagnostics.setdefault("sources_with_evidence", 0)
    diagnostics.setdefault("rss_excerpt_title_match_fallbacks", 0)
    sources = c.get("sources", [])[:max_sources]
    conflicting_titles = set()
    for i, left in enumerate(sources):
        for right in sources[i + 1:]:
            if source_titles_conflict(left.get("title", ""), right.get("title", "")):
                conflicting_titles.add(normalize_text(left.get("title", "")).casefold())
                conflicting_titles.add(normalize_text(right.get("title", "")).casefold())
                log.warning("Conflicting event identifiers across sources; excluding both from article evidence: %s | %s", left.get("title", "")[:100], right.get("title", "")[:100])
    # A preview/prediction for a future meeting must not be mixed into a match-result digest.
    story_title = c.get("source_title") or c.get("title", "")
    story_is_preview = source_is_preview(story_title)
    source_has_result = any(source_title_reports_result(s.get("title", "")) for s in sources)
    for source in sources:
        diagnostics["sources_considered"] += 1
        source_title = normalize_text(source.get("title", ""))
        if source_title.casefold() in conflicting_titles:
            diagnostics["conflicting_source_titles"] += 1
            continue
        source_preview = source_is_preview(source_title)
        if source_is_unanchored_result_for_highlights(story_title, source_title):
            diagnostics["unanchored_source_titles"] += 1
            log.info("Excluding outcome report without a matching event identifier from generic highlights story: %s", source_title[:100])
            continue
        if source_preview and source_has_result and not story_is_preview:
            log.info("Excluding preview source from result-focused article evidence: %s", source_title[:100])
            continue
        url = safe_url(source.get("url", ""))
        if not url:
            diagnostics["invalid_source_urls"] += 1
            continue
        try:
            original_url = url
            embedded_url = embedded_source_url(url) if host_of(url).casefold().startswith("news.google.") else None
            if embedded_url:
                url = embedded_url
            final_url, raw = fetch_source_page(url, timeout=min(cfg["timeout_seconds"], 5))
            parser = _MetaDescription()
            parser.feed(raw.decode("utf-8", errors="replace"))
            if parser.images and not c.get("image_url"): c["image_url"] = parser.images[0]
            final_host = host_of(final_url).casefold()
            if final_host.startswith("news.google."):
                publisher_key = re.sub(r"[^a-z0-9]", "", source.get("publisher", "").casefold())
                target = None
                for link in parser.links:
                    link_host = host_of(link["url"]).casefold()
                    host_key = re.sub(r"[^a-z0-9]", "", link_host.split(".")[0])
                    if (link_host and not link_host.endswith("google.com")
                            and publisher_key and (publisher_key in host_key or host_key in publisher_key)):
                        target = link["url"]
                        break
                    if link_host and not link_host.endswith("google.com") and jaccard(
                            tokens(link.get("text", "")), tokens(source.get("title", ""))) >= 0.45:
                        target = link["url"]
                        break
                if target:
                    final_url, raw = fetch_source_page(target, timeout=min(cfg["timeout_seconds"], 5))
                    parser = _MetaDescription()
                    parser.feed(raw.decode("utf-8", errors="replace"))
                    if parser.images and not c.get("image_url"): c["image_url"] = parser.images[0]
                    final_host = host_of(final_url).casefold()
            if final_url != original_url and not final_host.startswith("news.google."):
                source["url"] = final_url
            # Inspect many more candidate paragraphs, then select the most relevant
            # one rather than blindly accepting whichever matching text appears first.
            options = parser.descriptions[:8] + parser.paragraphs[:40]
            publisher = normalize_text(source.get("publisher") or host_of(final_url))
            ranked = []
            for option in options:
                option = tidy(option)
                if (len(option) < 40
                        or option.casefold() == story_title.casefold()
                        or not _snippet_matches_story(option, story_title, source.get("title", ""))
                        or is_boilerplate_summary(option)
                        or is_generic_sports_boilerplate(option)):
                    continue
                terms = {w for w in tokens(option) if len(w) >= 4}
                story_terms = {w for w in tokens(story_title + " " + source.get("title", "")) if len(w) >= 4}
                score = len(terms & story_terms)
                # Prefer useful context over a one-line teaser or a repeated headline.
                ranked.append((score, min(len(option.split()), 80), option))
            ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
            if ranked:
                evidence_paragraphs = []
                for _, _, option in ranked:
                    cleaned = tidy(option)
                    if any(jaccard(tokens(cleaned), tokens(old)) > 0.8 for old in evidence_paragraphs):
                        continue
                    evidence_paragraphs.append(cleaned[:1000])
                    if len(evidence_paragraphs) >= 4: break
                if evidence_paragraphs:
                    diagnostics["sources_with_evidence"] += 1
                    source_evidence.append({"publisher": publisher, "title": source.get("title", ""), "url": final_url, "paragraphs": evidence_paragraphs})
                    short = _short_attributed_text(evidence_paragraphs[0], max_words=25)
                    if c.get("lang") == "hi":
                        short = clean_hindi_excerpt(translate_to_hindi(short))
                    if not any(short.casefold() in old.casefold() or old.casefold() in short.casefold() for old in additions):
                        additions.append(f"{publisher}: {short}")
            else:
                # Fall back to the excerpt supplied in this source's own RSS item.
                # Do not invent or expand facts: keep it only when it matches this
                # story/source headline, is not boilerplate, and contains readable text.
                rss_excerpt = tidy(source.get("rss_excerpt", ""))
                if (len(rss_excerpt) >= 40
                        and rss_excerpt_matches_story(rss_excerpt, story_title, source_title)
                        and not is_boilerplate_summary(rss_excerpt)
                        and not is_generic_sports_boilerplate(rss_excerpt)):
                    if not _snippet_matches_story(rss_excerpt, story_title, source_title):
                        diagnostics["rss_excerpt_title_match_fallbacks"] += 1
                    diagnostics["sources_with_evidence"] += 1
                    source_evidence.append({
                        "publisher": publisher,
                        "title": source_title,
                        "url": url,
                        "paragraphs": [rss_excerpt[:1200]],
                    })
                    short = _short_attributed_text(rss_excerpt, max_words=45)
                    if c.get("lang") == "hi":
                        short = clean_hindi_excerpt(translate_to_hindi(short))
                    if short and not any(
                        short.casefold() in old.casefold() or old.casefold() in short.casefold()
                        for old in additions
                    ):
                        additions.append(f"{publisher}: {short}")
                else:
                    diagnostics["sources_without_relevant_content"] += 1
        except (FetchError, ValueError, UnicodeError) as e:
            diagnostics["source_fetch_failures"] += 1
            log.debug("source content unavailable for %s: %s", url, e)

    # Five publishers can contribute distinct, attributed details; unavailable source
    # pages remain visibly limited rather than being filled with guessed context.
    parts = []
    feed_summary = tidy(c.get("summary", ""))
    if c.get("lang") == "hi" and feed_summary:
        feed_summary = clean_hindi_excerpt(translate_to_hindi(feed_summary))
    if feed_summary and len(feed_summary) >= 40 and not is_boilerplate_summary(feed_summary):
        parts.append(_short_attributed_text(feed_summary, max_words=45))
    parts.extend(additions)
    combined = []
    for part in parts:
        if not part:
            continue
        # Compare the excerpt body separately from its publisher prefix. If a
        # source-attributed excerpt repeats the feed teaser, keep the attributed
        # version rather than silently discarding the publisher label.
        part_body = re.sub(r"^[^:]{2,100}:\s*", "", part).casefold()
        duplicate_index = next((
            index for index, old in enumerate(combined)
            if re.sub(r"^[^:]{2,100}:\s*", "", old).casefold() == part_body
        ), None)
        if duplicate_index is None:
            combined.append(part)
        elif re.match(r"^[^:]{2,100}:\s*", part) and not re.match(
                r"^[^:]{2,100}:\s*", combined[duplicate_index]):
            combined[duplicate_index] = part
    if not combined and c.get("lang") == "hi":
        # If source pages block extraction, translate source headlines with attribution.
        for source in sources[:5]:
            headline = normalize_text(source.get("title", ""))
            if headline:
                cleaned_headline = clean_hindi_excerpt(translate_to_hindi(headline))
                if cleaned_headline:
                    combined.append(f'{normalize_text(source.get("publisher", "स्रोत"))}: {cleaned_headline}')
    if c.get("lang") == "hi" and combined:
        # Keep only Hindi-script excerpts; do not leave English paragraphs under a Hindi label.
        cleaned_parts = []
        for part in combined:
            match = re.match(r"^([^:]{2,100}):\s+(.+)$", part, re.S)
            if match:
                label, excerpt = match.group(1), clean_hindi_excerpt(translate_to_hindi(match.group(2)))
                if excerpt:
                    cleaned_parts.append(f"{label}: {excerpt}")
            else:
                excerpt = clean_hindi_excerpt(translate_to_hindi(part))
                if excerpt:
                    cleaned_parts.append(excerpt)
        combined = cleaned_parts
    if combined:
        current_summary = tidy(c.get("summary", ""))
        # Character count alone can make a short translated teaser look complete.
        # Replace thin teasers with source-attributed excerpts so the Hindi edition
        # has enough readable context to qualify for the public listing/index gate.
        if (len(current_summary) < cfg["min_summary_chars"]
                or summary_needs_refresh(current_summary)):
            c["summary"] = "\n\n".join(combined)[:2400]
        c["boilerplate_summary"] = False
    if source_evidence:
        c["source_evidence"] = source_evidence
        article = generate_ai_article(c.get("title", ""), c.get("lang", "en"), source_evidence)
        if article:
            c["article_body"] = article
        else:
            # No paid API key: publish a transparent, source-attributed digest instead
            # of inventing long-form prose or leaving the article body nearly empty.
            evidence_digest = build_evidence_digest(source_evidence, max_sources=2, max_words=25, lang=c.get("lang", "en"), max_sentences_per_source=1)
            if evidence_digest:
                c["article_body"] = evidence_digest

def parse_feed(data: bytes, feed: dict) -> list:
    low = data.lower()
    if b"<!doctype" in low or b"<!entity" in low:
        raise FeedError("DTD/entity declarations are not allowed")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise FeedError(f"malformed XML: {e}")
    kind = _local(root.tag)
    if kind in ("rss", "RDF"):
        items = [e for e in root.iter() if _local(e.tag) == "item"]
    elif kind == "feed":
        items = [e for e in root if _local(e.tag) == "entry"]
    else:
        raise FeedError(f"unrecognised feed root <{kind}>")
    out = []
    for it in items:
        try:
            c = _parse_item(it, feed)
        except Exception as e:  # one bad entry must not lose the feed
            log.warning("skipping bad entry in %s: %s", feed.get("name", feed["url"]), e)
            continue
        if c:
            out.append(c)
    return out


# ---------------------------------------------------------------- quality gate
def publishers(c) -> set:
    return {s["publisher"].casefold() for s in c["sources"]}


FAST_PRIMARY_SOURCE_DOMAINS = {
    "nseindia.com", "sebi.gov.in", "rbi.org.in", "pib.gov.in",
}


def fast_publish_has_corroboration(candidate) -> bool:
    """Require two independent publishers, or one direct primary public source, in fast mode."""
    independent = set()
    for source in candidate.get("sources", []):
        url = safe_url(source.get("url", ""))
        if not url:
            continue
        host = host_of(url).casefold().split(":")[0].removeprefix("www.")
        label = str(source.get("publisher", "")).casefold().strip()
        if host == "news.google.com" or host.endswith(".news.google.com") or host == "trends.google.com":
            continue
        if label in {"google news", "google trends"}:
            continue
        independent.add(label or host)
        if any(host == domain or host.endswith("." + domain) for domain in FAST_PRIMARY_SOURCE_DOMAINS):
            return True
    return len(independent) >= 2


def _trend_traffic_value(value) -> int:
    """Convert Google's approximate traffic band (for example, 5K+) to a lower-bound integer."""
    raw = normalize_text(str(value or "")).upper().replace(",", "").replace("+", "").strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMB]?)", raw)
    if not match:
        return 0
    multiplier = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[match.group(2)]
    return int(float(match.group(1)) * multiplier)


def score(c, cfg, now) -> float:
    age = (now - c["published"]).total_seconds() / 3600 if c["published"] else cfg["max_age_hours"]
    recency = max(0.0, 40 * (1 - age / cfg["max_age_hours"]))
    trend_bonus = 0
    traffic_bonus = 0
    if c.get("trend_markets"):
        if 0 <= age <= cfg.get("trend_preferred_age_hours", 1):
            trend_bonus = 20
        elif 0 <= age <= cfg.get("trend_max_age_hours", 4):
            trend_bonus = 8
        traffic = _trend_traffic_value(c.get("trend_traffic"))
        traffic_bonus = 15 if traffic >= 100_000 else 12 if traffic >= 50_000 else 9 if traffic >= 10_000 else 6 if traffic >= 5_000 else 3 if traffic >= 1_000 else 0
    return round(recency + trend_bonus + traffic_bonus + 10 * min(len(publishers(c)), 4) + (10 if c["summary"] else 0) + c.get("weight", 0), 2)


def check_quality(c, cfg, now) -> list:
    """Return rejection reasons; an empty list means the candidate may be published."""
    r, t = [], c["title"]
    if len(t) < cfg["min_title_chars"] or len(t) > 160:
        r.append("title_length")
    if CLICKBAIT_RE.search(t):
        r.append("clickbait_title")
    latin = [ch for ch in t if ch.isascii() and ch.isalpha()]
    if len(latin) > 20 and sum(ch.isupper() for ch in latin) / len(latin) > 0.7:
        r.append("shouting_title")
    if SPECULATION_RE.search(t) or SPECULATION_RE.search(c["summary"]):
        r.append("unsupported_speculation")
    if not c["sources"]:
        r.append("no_valid_source")
    if c["published"] is None:
        r.append("no_publication_date")
    else:
        age = now - c["published"]
        if age > timedelta(hours=cfg["max_age_hours"]):
            r.append("too_old")
        if age < timedelta(hours=-1):
            r.append("date_in_future")
    if not language_ok(c["lang"], t, c.get("summary", "")):
        r.append("language_mismatch")
    if promotional_content(t, c.get("summary", "")):
        r.append("promotional")
    raw_summary = c.get("summary", "")
    summary = tidy(raw_summary)
    if (c.get("boilerplate_summary")
            or len(summary) < cfg["min_summary_chars"]
            or content_context_needs_refresh(summary, c.get("article_body", ""), min_words=int(cfg.get("min_publish_words", 60)))
            or (headline_rollup_needs_refresh(raw_summary, t, c.get("sources", []))
                and not c.get("article_body"))):
        r.append("insufficient_value")
    article_text = tidy(summary + "\n\n" + c.get("article_body", ""))
    if len(article_text) < cfg.get("min_publish_article_chars", cfg.get("min_article_chars", 1500)):
        r.append("article_below_minimum_length")
    if source_excerpt_rollup_needs_refresh(c.get("article_body", "")):
        r.append("source_excerpt_rollup")
    return r


def is_duplicate(c, known: list, threshold: float) -> bool:
    """Detect same-language duplicates by ID, headline, or substantial text overlap.

    Content matching is deliberately conservative: it requires at least 25 distinct
    tokens on both sides and a high Jaccard score to avoid blocking related coverage.
    """
    cid, tk = make_id(c["lang"], c["title"]), tokens(c["title"])
    candidate_text = tokens(tidy((c.get("summary") or "") + " " + (c.get("article_body") or "")))
    for item in known:
        if item.get("id") == cid:
            return True
        if item.get("lang") != c["lang"]:
            continue
        if jaccard(tk, tokens(item.get("title", ""))) >= threshold:
            return True
        known_text = tokens(item.get("content", ""))
        if len(candidate_text) >= 25 and len(known_text) >= 25:
            if jaccard(candidate_text, known_text) >= max(0.82, threshold):
                return True
    return False


# ---------------------------------------------------------------- post model
T = {
    "en": {
        "home": "Home", "english": "English", "hindi": "हिंदी", "categories": "Categories", "business_finance": "Business & Finance", "about": "About",
        "contact": "Contact", "privacy": "Privacy Policy", "editorial": "Editorial Policy", "skip": "Skip to main content",
        "search": "Search", "search_ph": "Search topics", "all": "All", "read_more": "Read the digest",
        "sources": "Sources", "latest": "Latest articles", "trending": "Trending now", "top_stories": "Today’s Pulse", "pulse_note": "Selected by freshness and publisher coverage — not by page views or popularity.", "caught_up": "You’re caught up with the featured stories. Check back as coverage develops.", "related": "Related topics", "digest_updated": "Digest last updated",
        "trend_topics": "Google Trends in India", "trend_read": "Read related article", "trend_search": "Search Google",
        "hero_title": "The stories shaping India — and the world around it.",
        "hero_text": "Follow the conversations, decisions and developments shaping India. Explore the global stories connected to them, compare coverage across sources, and go straight to the original reporting — in English or Hindi.",
        "empty": "No fresh articles from the last 72 hours are available right now. Check back after the next feed update.",
        "archive": "Earlier coverage",
        "nomatch": "No articles match your search.", "results": "{n} articles shown",
        "coverage": "Coverage from {n} sources: {names}.", "reported_by": "Reported by",
        "feed_summary": "Summary from the source feed", "published": "Published",
        "feed_timestamp": "Feed timestamp",
        "what_happened": "What happened", "each_source": "What each source reports", "unconfirmed": "What is not confirmed",
        "coverage_snapshot": "Coverage snapshot", "publisher_count": "Publisher labels", "source_link_count": "Original source links",
        "headline_wording": "Headline wording comparison", "similar_wording": "closely matches the topic wording",
        "different_wording": "uses a different headline angle", "coverage_method": "This comparison checks wording overlap only. It does not establish that publishers independently verified the same facts or agree on every detail.",
        "reader_checklist": "Before you share or act on this story", "check_date": "Open the original reports and check their publication and update times.",
        "check_primary": "Look for the original document, data, court filing or official statement behind the report.",
        "check_independent": "Compare the reported facts across publishers; repeated headlines alone are not independent confirmation.",
        "context_title": "Why this topic may matter", "context_method": "Editorial lens only: this is category-level guidance, not an independent assessment of this event or its outcome.",
        "context_india": "For public-policy or governance stories, check the original ministry, regulator, court or government notice before assuming a proposal is in force.",
        "context_world": "Early international reports can change. Compare dated updates and statements from the relevant authorities.",
        "context_business": "Separate company announcements from audited results, regulatory filings and market-price moves; they answer different questions.",
        "context_technology": "Check official release notes, security advisories and independent testing before treating a product claim as established.",
        "context_sports": "Distinguish previews, live updates and final results; use the governing body or team's official update for the confirmed outcome.",
        "context_science": "Look for the original paper, study design, sample size and whether other researchers have replicated the result.",
        "context_health": "A single report is not personal medical guidance. Check the underlying study and public-health authority advice.",
        "context_politics": "Check the actual bill, order, court ruling or election authority release; a political statement is not the same as an implemented decision.",
        "context_entertainment": "Separate confirmed announcements from casting, release-date or celebrity speculation.",
        "context_gaming": "Check official patch notes, platform availability and developer announcements; leaks are not confirmations.",
        "context_default": "The significance depends on what primary records and follow-up reporting confirm; avoid drawing conclusions from a headline alone.",
        "watch_title": "What to watch next", "watch_primary": "A dated update from the relevant primary authority or organisation.",
        "watch_record": "The underlying document, dataset, filing, result or official release.", "watch_followup": "A follow-up report that makes clear what changed since this digest.",
        "headline_signals": "Repeated headline terms", "headline_signals_note": "Terms shown appear in headlines from at least two listed publishers. This is a wording signal, not proof of factual agreement.",
        "headline_signals_empty": "No repeated non-generic headline terms were found across multiple listed publishers.",
        "timeline_title": "Earlier coverage in this archive", "timeline_empty": "No earlier closely matching digest was found in the current archive. That does not prove the topic is new.",
        "timeline_note": "Matches use headline-word overlap within the same language and category. The archive is not comprehensive.",

        "un_headline": "Only headlines and short feed summaries were available. Details beyond them are not confirmed here; read the original reports.",
        "un_single": "Only one publisher is cited so far, so this has not been cross-checked against other reports.",
        "un_differ": "These sources word the story differently, so check their reports for exact details: {names}.",
        "disclaimer": "This page is an automatic digest of headlines and feed summaries from the sources listed. TrendPulse India has not independently verified them. Read the original reports for full details.",
        "choose": "Read in English", "choose_hi": "हिंदी में पढ़ें", "nav": "Main navigation", "footer": "Footer",
        "cats_label": "Filter by category", "locale": "en_IN", "tagline": "Trending topics from India, with sources",
    },
    "hi": {
        "home": "होम", "english": "English", "hindi": "हिंदी", "categories": "श्रेणियाँ", "business_finance": "बिज़नेस और वित्त", "about": "हमारे बारे में",
        "contact": "संपर्क", "privacy": "गोपनीयता नीति", "editorial": "संपादकीय नीति", "skip": "मुख्य सामग्री पर जाएँ",
        "search": "खोजें", "search_ph": "विषय खोजें", "all": "सभी", "read_more": "पूरा सार पढ़ें",
        "sources": "स्रोत", "latest": "ताज़ा लेख", "trending": "अभी चर्चा में", "top_stories": "आज की अहम खबरें", "pulse_note": "ताज़गी और प्रकाशक कवरेज के आधार पर चुनी गईं — पेज व्यू या लोकप्रियता के आधार पर नहीं।", "caught_up": "आपने प्रमुख खबरें देख ली हैं। नई जानकारी आने पर फिर देखें।", "related": "संबंधित विषय", "digest_updated": "डाइजेस्ट आख़िरी बार अपडेट हुआ",
        "trend_topics": "Google पर ट्रेंड कर रहे विषय", "trend_read": "संबंधित लेख पढ़ें", "trend_search": "Google पर खोजें",
        "hero_title": "भारत की तस्वीर बदलती खबरें — और उनसे जुड़ती दुनिया।",
        "hero_text": "भारत को आकार देने वाली चर्चाओं, फैसलों और घटनाक्रमों को समझें। उनसे जुड़ी वैश्विक खबरें देखें, अलग-अलग स्रोतों की रिपोर्टिंग की तुलना करें और सीधे मूल खबर तक पहुँचें — हिंदी और अंग्रेज़ी में।",
        "empty": "पिछले 72 घंटों की कोई नई खबर अभी उपलब्ध नहीं है। अगली फ़ीड जाँच के बाद फिर देखें।",
        "archive": "पहले की खबरें",
        "nomatch": "आपकी खोज से कोई लेख मेल नहीं खाता।", "results": "{n} लेख दिखाए जा रहे हैं",
        "coverage": "{n} स्रोतों की रिपोर्ट: {names}।", "reported_by": "रिपोर्ट करने वाले स्रोत",
        "feed_summary": "स्रोत फ़ीड का सारांश", "published": "प्रकाशित",
        "feed_timestamp": "फ़ीड में दर्ज समय",
        "what_happened": "क्या हुआ", "each_source": "हर स्रोत क्या रिपोर्ट करता है", "unconfirmed": "क्या पुष्टि नहीं हुई है",
        "coverage_snapshot": "कवरेज की झलक", "publisher_count": "प्रकाशक लेबल", "source_link_count": "मूल स्रोतों के लिंक",
        "headline_wording": "सुर्खियों की भाषा की तुलना", "similar_wording": "विषय की भाषा से काफ़ी मेल खाती है",
        "different_wording": "सुर्खी में अलग पहलू सामने रखता है", "coverage_method": "यह तुलना केवल शब्दों के मेल पर आधारित है। इससे यह साबित नहीं होता कि प्रकाशकों ने तथ्यों की स्वतंत्र पुष्टि की है या हर विवरण पर सहमत हैं।",
        "reader_checklist": "इस खबर को साझा करने या उस पर कदम उठाने से पहले", "check_date": "मूल रिपोर्ट खोलें और उसके प्रकाशित होने तथा अपडेट होने का समय देखें।",
        "check_primary": "रिपोर्ट के पीछे मौजूद मूल दस्तावेज़, आँकड़े, अदालती रिकॉर्ड या आधिकारिक बयान खोजें।",
        "check_independent": "अलग-अलग प्रकाशकों में रिपोर्ट किए गए तथ्यों की तुलना करें; एक जैसी सुर्खियाँ स्वतंत्र पुष्टि नहीं होतीं।",
        "context_title": "यह विषय क्यों महत्वपूर्ण हो सकता है", "context_method": "यह केवल संपादकीय संदर्भ है: यह श्रेणी-आधारित मार्गदर्शन है, इस घटना या उसके नतीजे का स्वतंत्र आकलन नहीं।",
        "context_india": "नीति या शासन से जुड़ी खबरों में यह मानने से पहले कि कोई प्रस्ताव लागू हो गया है, संबंधित मंत्रालय, नियामक, अदालत या सरकारी अधिसूचना देखें।",
        "context_world": "अंतरराष्ट्रीय खबरों की शुरुआती जानकारी बदल सकती है। तारीख़ सहित अपडेट और संबंधित अधिकारियों के बयान मिलाकर देखें।",
        "context_business": "कंपनी की घोषणा, ऑडिट किए गए नतीजे, नियामकीय फाइलिंग और बाज़ार भाव अलग-अलग बातें बताते हैं; इन्हें एक न समझें।",
        "context_technology": "किसी उत्पाद के दावे को पक्का मानने से पहले आधिकारिक रिलीज़ नोट, सुरक्षा सलाह और स्वतंत्र परीक्षण देखें।",
        "context_sports": "मैच के पूर्वावलोकन, लाइव अपडेट और अंतिम नतीजे अलग रखें; पुष्टि के लिए संबंधित संस्था या टीम का आधिकारिक अपडेट देखें।",
        "context_science": "मूल शोध-पत्र, अध्ययन की पद्धति, नमूने का आकार और दूसरे शोधकर्ताओं द्वारा दोहराए गए नतीजे देखें।",
        "context_health": "एक खबर व्यक्तिगत चिकित्सा सलाह नहीं होती। मूल अध्ययन और सार्वजनिक स्वास्थ्य प्राधिकरण की सलाह देखें।",
        "context_politics": "मूल विधेयक, आदेश, अदालत का फैसला या चुनाव प्राधिकरण की सूचना देखें; राजनीतिक बयान और लागू हो चुका निर्णय एक बात नहीं हैं।",
        "context_entertainment": "पुष्ट घोषणाओं को कलाकारों, रिलीज़ की तारीख़ या सेलिब्रिटी से जुड़ी अटकलों से अलग रखें।",
        "context_gaming": "आधिकारिक पैच नोट, प्लेटफ़ॉर्म पर उपलब्धता और डेवलपर की घोषणा देखें; लीक पुष्टि नहीं होते।",
        "context_default": "इस खबर का महत्व मूल रिकॉर्ड और आगे की रिपोर्टिंग से स्पष्ट होगा; केवल सुर्खी के आधार पर निष्कर्ष न निकालें।",
        "watch_title": "आगे किन बातों पर नज़र रखें", "watch_primary": "संबंधित प्राधिकरण या संस्था का तारीख़ सहित अपडेट।",
        "watch_record": "मूल दस्तावेज़, आँकड़े, फाइलिंग, नतीजा या आधिकारिक घोषणा।", "watch_followup": "ऐसी अगली रिपोर्ट जो बताए कि इस डाइजेस्ट के बाद क्या बदला।",
        "headline_signals": "सुर्खियों में बार-बार आने वाले शब्द", "headline_signals_note": "दिखाए गए शब्द कम-से-कम दो सूचीबद्ध प्रकाशकों की सुर्खियों में हैं। यह भाषा का संकेत है, तथ्यों पर सहमति का प्रमाण नहीं।",
        "headline_signals_empty": "कई प्रकाशकों की सुर्खियों में कोई दोहराया गया सामान्य शब्द नहीं मिला।",
        "timeline_title": "इस आर्काइव में पहले की कवरेज", "timeline_empty": "मौजूदा आर्काइव में इससे काफ़ी मिलती-जुलती पुरानी खबर नहीं मिली। इसका मतलब यह नहीं कि विषय नया है।",
        "timeline_note": "मिलान एक ही भाषा और श्रेणी की सुर्खियों में शब्दों के मेल पर आधारित है। आर्काइव में हर खबर शामिल नहीं है।",

        "un_headline": "सिर्फ़ सुर्खियाँ और छोटे फ़ीड सारांश उपलब्ध थे। उनसे आगे की जानकारी यहाँ पुष्ट नहीं है; मूल रिपोर्ट पढ़ें।",
        "un_single": "अभी सिर्फ़ एक प्रकाशक का हवाला है, इसलिए इसे दूसरी रिपोर्टों से मिलाकर नहीं देखा गया है।",
        "un_differ": "ये स्रोत खबर को अलग-अलग शब्दों में बताते हैं, इसलिए सटीक ब्योरे के लिए उनकी रिपोर्ट देखें: {names}।",
        "disclaimer": "यह पृष्ठ ऊपर दिए गए स्रोतों की सुर्खियों और फ़ीड सारांश से स्वचालित रूप से तैयार किया गया है। TrendPulse India ने इनकी स्वतंत्र पुष्टि नहीं की है। पूरी जानकारी के लिए मूल रिपोर्ट पढ़ें।",
        "choose": "अंग्रेज़ी में पढ़ें", "choose_hi": "हिंदी में पढ़ें", "nav": "मुख्य नेविगेशन", "footer": "फ़ुटर",
        "cats_label": "श्रेणी के अनुसार छाँटें", "locale": "hi_IN", "tagline": "भारत के ट्रेंडिंग विषय, स्रोतों के साथ",
    },
}

INFO = {
    "en": {
        "about": ("About TrendPulse India", "News Intelligence. Technology Solutions. Business Growth. India-focused news, financial and technology insights, plus practical software solutions.", [
            "<p><strong>News Intelligence. Technology Solutions. Business Growth.</strong> TrendPulse India is an India-focused digital platform bringing together news intelligence, financial insights, technology updates and practical software solutions. We help readers understand important developments and help businesses simplify everyday work through useful technology.</p>",
            "<h2>News and intelligence</h2>",
            "<p>Explore trending news and developments across India, business, stock markets, the economy, technology and artificial intelligence in English and Hindi. Our source-linked digests help readers discover topics, compare publisher coverage and continue to original reports. Financial and technology coverage is designed to make important developments easier to follow.</p>",
            "<p>Our news digests are a discovery and aggregation service, not original journalism. We summarise publicly available publisher feeds and link readers to original publisher reports. Please consult the linked source for the full report and any updates.</p>",
            "<h2>Original explainers</h2>",
            "<p>Read our evidence-led explainers for deeper context beyond daily headlines, including the <a href=\"explainers/uk-civil-service-pension-crisis.html\">UK Civil Service Pension Crisis: What Happened?</a>.</p>",
            "<h2>Technology and business solutions</h2>",
            "<p>Alongside our news and intelligence platform, we provide practical software development and technology services for individuals, retailers, traders, startups and businesses.</p>",
            "<h3>Custom web application development</h3>",
            "<ul><li>Billing, invoicing and inventory management applications.</li><li>Product, customer and order management systems.</li><li>Admin dashboards, business reports and workflow tools.</li></ul>",
            "<h3>Trading and financial software</h3>",
            "<ul><li>Broker API integrations and market-data dashboards.</li><li>Option-chain analysis, open interest (OI), volume and PCR analytics.</li><li>Custom market reports, alerts and monitoring tools.</li></ul>",
            "<h3>Business process automation</h3>",
            "<ul><li>Automated reports and scheduled data collection.</li><li>Content and publishing workflow automation.</li><li>Data validation, duplicate detection and repetitive-task automation.</li></ul>",
            "<h3>Database and website solutions</h3>",
            "<ul><li>MySQL database design, optimisation, migration and backup solutions.</li><li>Business, service and publishing websites.</li><li>English and Hindi website development.</li></ul>",
            "<h3>Software implementation and support</h3>",
            "<ul><li>Software installation, configuration and customisation.</li><li>Bug fixing, maintenance and technical support.</li><li>Practical improvements based on business requirements.</li></ul>",
            "<h2>How we work</h2>",
            "<ol><li><strong>Understand:</strong> discuss your requirements and the problem to solve.</li><li><strong>Plan:</strong> identify a suitable approach, scope, timeline and quotation.</li><li><strong>Build:</strong> develop the solution and check the agreed functionality.</li><li><strong>Deliver:</strong> install or hand over the solution with the required guidance.</li><li><strong>Support:</strong> provide post-delivery assistance as agreed.</li></ol>",
            "<h2>Our vision</h2>",
            "<p>We believe technology should solve real problems, simplify operations and create measurable value. Our approach is practical: understand the need first, choose the right solution and focus on usefulness, reliability and clarity.</p>",
            "<h2>Get in touch</h2>",
            "<p>Have a news correction, suggestion, software requirement or business enquiry? Visit our <a href=\"contact.html\">Contact page</a> or email <a href=\"mailto:solankiabhay@gmail.com\">solankiabhay@gmail.com</a>. You can also read our <a href=\"editorial.html\">Editorial Policy</a> to understand how our news digests are selected.</p>"]),
        "contact": ("Contact", "How to report an error or contact TrendPulse India.", [
            "<p>To report an error, request a correction or removal, or ask a question, email <a href=\"mailto:{email}\">{email}</a>.</p>",
            "<p>Please include the page address and a short description of the issue.</p>"]),
        "privacy": ("Privacy Policy", "How TrendPulse India handles visitor data, analytics and research enquiries.", [
            "<h2>Data collected when you browse</h2>",
            "<p>We use Google Analytics 4 through Google Tag Manager to understand how visitors use this site. Depending on tag and browser settings, Google Analytics may process page views, interaction events, approximate location, browser and device details, session information and pseudonymous identifiers. It may use first-party cookies such as <code>_ga</code> and <code>_ga_*</code> to distinguish browsers and sessions. Read <a href=\"https://support.google.com/analytics/answer/11397207\">Google's explanation of Analytics cookies</a> and <a href=\"https://policies.google.com/technologies/partner-sites\">how Google uses information from partner sites</a>.</p>",
            "<h2>Research enquiries and email</h2>",
            "<p>If you submit the Research Enquiry form, we collect the name and email address you provide, plus any optional company name, selected research service, target market and requirement details. The form also sends the page address, referring page and language to help us respond. Submissions are delivered to our research team by email. Do not include passwords, payment details, health information or other confidential or sensitive information. If you email us directly, we use your message and reply address to respond.</p>",
            "<h2>Service providers and technical logs</h2>",
            "<ul><li>Google provides Google Tag Manager and Google Analytics 4. Your browser may send page and device information to Google when these services load. Google's own privacy terms apply to its processing.</li>",
            "<li>Our hosting provider may keep technical logs, such as IP addresses and request details, for security and service operation.</li>",
            "<li>The research enquiry delivery service processes form information so it can be sent to our team.</li>",
            "<li>Articles link to publisher websites and other external services, which have their own privacy policies.</li></ul>",
            "<h2>Your choices and contact</h2>",
            "<p>You can manage or delete cookies through your browser settings. Google also provides a <a href=\"https://tools.google.com/dlpage/gaoptout\">Google Analytics opt-out browser add-on</a>. Blocking cookies may affect measurement and some site functions. To ask about information you submitted, contact <a href=\"mailto:{email}\">{email}</a> and include the relevant page or enquiry date. Do not send sensitive personal information by email.</p>",
            "<p>Advertising scripts are not currently enabled. This policy will be updated when our analytics, advertising or enquiry tools change.</p>"]),
        "editorial": ("Editorial Standards & Corrections | TrendPulse India", "How TrendPulse India selects sources, distinguishes news digests from original explainers, handles corrections and explains its editorial responsibility.", [
            "<p>TrendPulse India publishes two clearly distinct forms of coverage: source-linked news digests and separately labelled explainers or analysis. A digest is a discovery product compiled from public publisher feeds; it is not original reporting, an independently verified account or a substitute for the linked publisher's full report.</p>",
            "<h2>Source-linked news digests</h2>",
            "<ul><li>Each digest links directly to the publisher reports used to identify the topic.</li><li>Publisher excerpts and feed summaries remain attributed to their source; they are not presented as TrendPulse reporting.</li><li>We compare available coverage and provide context only where the underlying material supports it. Headline similarity or the number of links does not prove independent verification.</li><li>Topics with insufficient detail, unclear dates, unsupported claims, misleading headlines or substantial duplication may be held back or excluded.</li><li>We do not claim to independently verify every statement in a linked report. Readers should consult the original source and primary documents where available.</li></ul>",
            "<h2>Original explainers and analysis</h2>",
            "<p>Pages labelled as explainers or analysis should add meaningful context beyond a collection or rewrite of publisher headlines. They should identify the question being answered, explain the evidence and method used, link to relevant primary or authoritative sources where available, distinguish confirmed facts from interpretation, and disclose important limitations. A page is not labelled original reporting merely because it is longer or has been rewritten.</p>",
            "<h2>Authorship and editorial responsibility</h2>",
            "<p>TrendPulse India is responsible for the selection, presentation and correction of material published on this website. Source digests are generated from publisher feeds and must not be mistaken for individually reported articles. Individual author names, qualifications or review credentials will be displayed only when they can be accurately attributed; we do not invent bylines or credentials.</p>",
            "<h2>Corrections and feedback</h2>",
            "<p>If you identify an inaccurate date, attribution, summary or other material error, contact us through the <a href=\"contact.html\">Contact page</a>. Include the page URL, the specific passage in question and a reliable supporting source or document. We will review the report, correct material errors where warranted, and update the page's displayed modification date when a substantive correction is made. We may clarify, annotate or remove content when a correction alone is insufficient.</p>",
            "<h2>Use of automation</h2>",
            "<p>RSS collection, topic grouping and parts of the publishing workflow are automated. Automation is used to discover and organise coverage; it does not establish that a claim is true. We aim to keep source attribution and the distinction between digests and original editorial work visible to readers.</p>",
            "<p>For questions about these standards or to request a correction, contact <a href=\"mailto:{email}\">{email}</a>.</p>"]),
    },
    "hi": {
        "about": ("TrendPulse India के बारे में", "न्यूज़ इंटेलिजेंस। टेक्नोलॉजी समाधान। बिज़नेस ग्रोथ। भारत-केंद्रित समाचार, वित्तीय और तकनीकी जानकारी के साथ व्यावहारिक सॉफ़्टवेयर सेवाएँ।", [
            "<p><strong>न्यूज़ इंटेलिजेंस। टेक्नोलॉजी समाधान। बिज़नेस ग्रोथ।</strong> TrendPulse India एक भारत-केंद्रित डिजिटल प्लेटफ़ॉर्म है, जहाँ न्यूज़ इंटेलिजेंस, वित्तीय जानकारी, टेक्नोलॉजी अपडेट और व्यावहारिक सॉफ़्टवेयर समाधान एक साथ मिलते हैं। हमारा उद्देश्य पाठकों को महत्वपूर्ण घटनाक्रम समझने में और व्यवसायों को उपयोगी तकनीक के ज़रिए रोज़मर्रा का काम आसान बनाने में मदद करना है।</p>",
            "<h2>समाचार और इंटेलिजेंस</h2>",
            "<p>भारत, कारोबार, शेयर बाज़ार, अर्थव्यवस्था, तकनीक और आर्टिफ़िशियल इंटेलिजेंस से जुड़ी ट्रेंडिंग खबरें अंग्रेज़ी और हिंदी में पढ़ें। स्रोतों से जुड़े हमारे डाइजेस्ट पाठकों को विषय खोजने, अलग-अलग प्रकाशकों की कवरेज देखने और मूल रिपोर्ट तक पहुँचने में मदद करते हैं। हमारा वित्तीय और तकनीकी कवरेज महत्वपूर्ण घटनाक्रम को आसानी से समझने में मदद करने के लिए है।</p>",
            "<p>यहाँ प्रस्तुत न्यूज़ डाइजेस्ट खोज और संकलन की सुविधा है, मूल पत्रकारिता नहीं। हम प्रकाशकों की सार्वजनिक फ़ीड का सार प्रस्तुत करते हैं और पाठकों को मूल प्रकाशक की रिपोर्ट तक पहुँचने का लिंक देते हैं। पूरी जानकारी और नए अपडेट के लिए संबंधित मूल स्रोत पढ़ें।</p>",
            "<h2>विशेष व्याख्यात्मक लेख</h2>",
            "<p>दैनिक सुर्खियों से आगे विषय को समझने के लिए हमारे स्रोत-आधारित लेख पढ़ें, जैसे <a href=\"../en/explainers/uk-civil-service-pension-crisis.html\">यूके सिविल सर्विस पेंशन संकट: क्या हुआ?</a>।</p>",
            "<h2>टेक्नोलॉजी और बिज़नेस समाधान</h2>",
            "<p>न्यूज़ और इंटेलिजेंस प्लेटफ़ॉर्म के साथ, हम व्यक्तियों, रिटेलर्स, ट्रेडर्स, स्टार्टअप्स और व्यवसायों के लिए व्यावहारिक सॉफ़्टवेयर डेवलपमेंट और टेक्नोलॉजी सेवाएँ भी प्रदान करते हैं।</p>",
            "<h3>कस्टम वेब एप्लिकेशन डेवलपमेंट</h3>",
            "<ul><li>बिलिंग, इनवॉइस और इन्वेंटरी मैनेजमेंट एप्लिकेशन।</li><li>प्रोडक्ट, ग्राहक और ऑर्डर मैनेजमेंट सिस्टम।</li><li>एडमिन डैशबोर्ड, बिज़नेस रिपोर्ट और वर्कफ़्लो टूल्स।</li></ul>",
            "<h3>ट्रेडिंग और वित्तीय सॉफ़्टवेयर</h3>",
            "<ul><li>ब्रोकर API इंटीग्रेशन और मार्केट-डेटा डैशबोर्ड।</li><li>ऑप्शन-चेन विश्लेषण, ओपन इंटरेस्ट (OI), वॉल्यूम और PCR एनालिटिक्स।</li><li>कस्टम मार्केट रिपोर्ट, अलर्ट और मॉनिटरिंग टूल्स।</li></ul>",
            "<h3>बिज़नेस प्रोसेस ऑटोमेशन</h3>",
            "<ul><li>ऑटोमेटेड रिपोर्ट और शेड्यूल्ड डेटा कलेक्शन।</li><li>कंटेंट और पब्लिशिंग वर्कफ़्लो ऑटोमेशन।</li><li>डेटा वैलिडेशन, डुप्लिकेट पहचान और दोहराए जाने वाले कामों का ऑटोमेशन।</li></ul>",
            "<h3>डेटाबेस और वेबसाइट समाधान</h3>",
            "<ul><li>MySQL डेटाबेस डिज़ाइन, ऑप्टिमाइज़ेशन, माइग्रेशन और बैकअप।</li><li>बिज़नेस, सर्विस और पब्लिशिंग वेबसाइट।</li><li>अंग्रेज़ी और हिंदी वेबसाइट डेवलपमेंट।</li></ul>",
            "<h3>सॉफ़्टवेयर इम्प्लीमेंटेशन और सपोर्ट</h3>",
            "<ul><li>सॉफ़्टवेयर इंस्टॉलेशन, कॉन्फ़िगरेशन और कस्टमाइज़ेशन।</li><li>बग फिक्सिंग, मेंटेनेंस और तकनीकी सहायता।</li><li>व्यवसाय की ज़रूरतों के अनुसार व्यावहारिक सुधार।</li></ul>",
            "<h2>हम कैसे काम करते हैं?</h2>",
            "<ol><li><strong>समझना:</strong> आपकी ज़रूरत और हल की जाने वाली समस्या पर चर्चा।</li><li><strong>योजना:</strong> सही तरीका, काम का दायरा, समय-सीमा और अनुमानित लागत तय करना।</li><li><strong>डेवलपमेंट:</strong> समाधान बनाना और तय की गई सुविधाओं की जाँच करना।</li><li><strong>डिलीवरी:</strong> ज़रूरी मार्गदर्शन के साथ समाधान इंस्टॉल या हैंडओवर करना।</li><li><strong>सपोर्ट:</strong> सहमति के अनुसार डिलीवरी के बाद सहायता देना।</li></ol>",
            "<h2>हमारा विज़न</h2>",
            "<p>हम मानते हैं कि टेक्नोलॉजी का काम वास्तविक समस्याएँ हल करना, कामकाज को आसान बनाना और मापने योग्य लाभ देना है। हमारा तरीका व्यावहारिक है: पहले ज़रूरत समझना, फिर सही समाधान चुनना और उपयोगिता, भरोसेमंद गुणवत्ता तथा स्पष्टता पर ध्यान देना।</p>",
            "<h2>संपर्क करें</h2>",
            "<p>समाचार में सुधार, सुझाव, सॉफ़्टवेयर की ज़रूरत या बिज़नेस संबंधी पूछताछ के लिए हमारे <a href=\"contact.html\">संपर्क पृष्ठ</a> पर जाएँ या <a href=\"mailto:solankiabhay@gmail.com\">solankiabhay@gmail.com</a> पर ईमेल करें। न्यूज़ डाइजेस्ट के चयन की जानकारी के लिए <a href=\"editorial.html\">संपादकीय नीति</a> भी पढ़ें।</p>"]),
        "contact": ("संपर्क", "गलती की सूचना देने या TrendPulse India से संपर्क करने का तरीका।", [
            "<p>किसी गलती की सूचना देने, सुधार या हटाने का अनुरोध करने, या कोई सवाल पूछने के लिए <a href=\"mailto:{email}\">{email}</a> पर ईमेल करें।</p>",
            "<p>कृपया पृष्ठ का पता और समस्या का संक्षिप्त विवरण साथ भेजें।</p>"]),
        "privacy": ("गोपनीयता नीति", "TrendPulse India आगंतुकों के डेटा, एनालिटिक्स और रिसर्च पूछताछ को कैसे संभालता है।", [
            "<h2>वेबसाइट उपयोग के दौरान एकत्र जानकारी</h2>",
            "<p>हम वेबसाइट के उपयोग को समझने के लिए Google Tag Manager के माध्यम से Google Analytics 4 का उपयोग करते हैं। टैग और ब्राउज़र सेटिंग के अनुसार Google Analytics पेज व्यू, इंटरैक्शन इवेंट, अनुमानित स्थान, ब्राउज़र और डिवाइस की जानकारी, सेशन डेटा तथा छद्म पहचानकर्ता प्रोसेस कर सकता है। ब्राउज़र और सेशन में अंतर करने के लिए यह <code>_ga</code> और <code>_ga_*</code> जैसी first-party कुकीज़ का उपयोग कर सकता है। <a href=\"https://support.google.com/analytics/answer/11397207\">Google Analytics कुकीज़ की जानकारी</a> और <a href=\"https://policies.google.com/technologies/partner-sites\">Google की partner websites से जानकारी के उपयोग की नीति</a> पढ़ें।</p>",
            "<h2>रिसर्च पूछताछ और ईमेल</h2>",
            "<p>Research Enquiry फ़ॉर्म भेजने पर आपका नाम और ईमेल पता, तथा यदि दिया गया हो तो कंपनी का नाम, चुनी गई रिसर्च सेवा, लक्ष्य बाज़ार और आवश्यकता का विवरण एकत्र किया जाता है। जवाब देने में मदद के लिए फ़ॉर्म पेज का पता, पिछला रेफ़रर पेज और भाषा भी भेजता है। पूछताछ हमारी रिसर्च टीम को ईमेल के माध्यम से पहुँचाई जाती है। पासवर्ड, भुगतान विवरण, स्वास्थ्य जानकारी या अन्य गोपनीय/संवेदनशील जानकारी न भेजें। सीधे ईमेल करने पर हम आपके संदेश और जवाब देने के लिए ईमेल पते का उपयोग करते हैं।</p>",
            "<h2>सेवा प्रदाता और तकनीकी लॉग</h2>",
            "<ul><li>Google, Google Tag Manager और Google Analytics 4 सेवाएँ प्रदान करता है। इन सेवाओं के लोड होने पर आपका ब्राउज़र पेज और डिवाइस की जानकारी Google को भेज सकता है। Google द्वारा जानकारी के उपयोग पर उसकी अपनी गोपनीयता शर्तें लागू होती हैं।</li>",
            "<li>होस्टिंग प्रदाता सुरक्षा और सेवा संचालन के लिए IP पते और अनुरोध विवरण जैसे तकनीकी लॉग रख सकता है।</li>",
            "<li>रिसर्च पूछताछ भेजने वाली सेवा फ़ॉर्म की जानकारी को हमारी टीम तक पहुँचाने के लिए प्रोसेस करती है।</li>",
            "<li>लेख प्रकाशकों और अन्य बाहरी सेवाओं से जुड़ते हैं, जिनकी अपनी गोपनीयता नीतियाँ हैं।</li></ul>",
            "<h2>आपके विकल्प और संपर्क</h2>",
            "<p>आप ब्राउज़र सेटिंग से कुकीज़ को नियंत्रित या हटाकर सकते हैं। Google <a href=\"https://tools.google.com/dlpage/gaoptout\">Google Analytics opt-out browser add-on</a> भी देता है। कुकीज़ ब्लॉक करने से मापन और साइट के कुछ फ़ंक्शन प्रभावित हो सकते हैं। आपके द्वारा भेजी गई जानकारी के बारे में पूछने के लिए <a href=\"mailto:{email}\">{email}</a> पर संबंधित पेज या पूछताछ की तारीख के साथ संपर्क करें। संवेदनशील निजी जानकारी ईमेल से न भेजें।</p>",
            "<p>वर्तमान में विज्ञापन स्क्रिप्ट सक्षम नहीं हैं। एनालिटिक्स, विज्ञापन या पूछताछ टूल बदलने पर इस नीति को अपडेट किया जाएगा।</p>"]),
        "editorial": ("संपादकीय मानक और सुधार | TrendPulse India", "TrendPulse India स्रोत कैसे चुनता है, न्यूज़ डाइजेस्ट और मूल व्याख्यात्मक लेखों में अंतर कैसे रखता है और सुधार कैसे संभालता है।", [
            "<p>TrendPulse India दो अलग प्रकार की सामग्री प्रकाशित करता है: स्रोत-लिंक वाले न्यूज़ डाइजेस्ट और अलग से चिह्नित व्याख्यात्मक लेख या विश्लेषण। डाइजेस्ट सार्वजनिक प्रकाशक फ़ीड से तैयार की गई खोज और संकलन सुविधा है। यह मूल रिपोर्टिंग, स्वतंत्र तथ्य-जाँच या मूल प्रकाशक की पूरी रिपोर्ट का विकल्प नहीं है।</p>",
            "<h2>स्रोत-लिंक वाले न्यूज़ डाइजेस्ट</h2>",
            "<ul><li>हर डाइजेस्ट विषय से संबंधित मूल प्रकाशक रिपोर्टों के सीधे लिंक देता है।</li><li>प्रकाशक के अंश और फ़ीड सारांश उसी स्रोत के नाम से दिखाए जाते हैं; उन्हें TrendPulse की अपनी रिपोर्टिंग के रूप में प्रस्तुत नहीं किया जाता।</li><li>जहाँ उपलब्ध सामग्री समर्थन करती है, वहीं कवरेज की तुलना और अतिरिक्त संदर्भ दिया जाता है। केवल मिलती-जुलती सुर्खियाँ या कई लिंक स्वतंत्र पुष्टि साबित नहीं करते।</li><li>अपर्याप्त विवरण, अस्पष्ट तारीख, अपुष्ट दावे, भ्रामक शीर्षक या अधिक दोहराव वाली सामग्री रोकी या हटाई जा सकती है।</li><li>हम लिंक की गई रिपोर्ट के हर कथन की स्वतंत्र पुष्टि का दावा नहीं करते। पाठक मूल स्रोत और जहाँ उपलब्ध हों, प्राथमिक दस्तावेज़ देखें।</li></ul>",
            "<h2>मूल व्याख्यात्मक लेख और विश्लेषण</h2>",
            "<p>व्याख्यात्मक लेख या विश्लेषण के रूप में चिह्नित पेज को केवल सुर्खियों का संग्रह या पुनर्लेखन होने के बजाय अतिरिक्त संदर्भ देना चाहिए। उसमें प्रश्न, उपयोग किए गए साक्ष्य और तरीका स्पष्ट होना चाहिए; जहाँ उपलब्ध हों वहाँ प्राथमिक या विश्वसनीय स्रोतों के लिंक होने चाहिए; पुष्टि किए गए तथ्यों और विश्लेषण में अंतर होना चाहिए; और महत्वपूर्ण सीमाएँ बताई जानी चाहिए। केवल लंबा होने या दोबारा लिखे जाने से कोई पेज मूल रिपोर्टिंग नहीं बन जाता।</p>",
            "<h2>लेखक और संपादकीय जिम्मेदारी</h2>",
            "<p>इस वेबसाइट पर सामग्री के चयन, प्रस्तुति और सुधार की जिम्मेदारी TrendPulse India की है। स्रोत डाइजेस्ट प्रकाशक फ़ीड से तैयार होते हैं और उन्हें किसी व्यक्ति द्वारा की गई स्वतंत्र रिपोर्टिंग नहीं समझना चाहिए। किसी लेखक का नाम, योग्यता या समीक्षा का दावा तभी दिखाया जाएगा जब उसे सही तरीके से प्रमाणित किया जा सके; हम काल्पनिक लेखक या योग्यता नहीं बनाते।</p>",
            "<h2>सुधार और पाठकों की प्रतिक्रिया</h2>",
            "<p>यदि आपको तारीख, स्रोत-श्रेय, सारांश या किसी अन्य महत्वपूर्ण त्रुटि का पता चले, तो <a href=\"contact.html\">Contact पेज</a> से बताएं। पेज का URL, संबंधित अंश और भरोसेमंद सहायक स्रोत या दस्तावेज़ भेजें। हम शिकायत की समीक्षा करेंगे और उचित होने पर महत्वपूर्ण त्रुटि सुधारेंगे। बड़े सुधार के बाद पेज की अपडेट तारीख भी बदली जाएगी। जहाँ केवल सुधार पर्याप्त न हो, वहाँ हम स्पष्टीकरण जोड़ सकते हैं या सामग्री हटा सकते हैं।</p>",
            "<h2>ऑटोमेशन का उपयोग</h2>",
            "<p>RSS संग्रह, विषयों का समूह बनाना और प्रकाशन प्रक्रिया के कुछ हिस्से स्वचालित हैं। ऑटोमेशन का उपयोग कवरेज खोजने और व्यवस्थित करने के लिए होता है; इससे कोई दावा सत्य साबित नहीं होता। हमारा उद्देश्य पाठकों के सामने स्रोत-श्रेय और डाइजेस्ट तथा मूल संपादकीय सामग्री के बीच अंतर स्पष्ट रखना है।</p>",
            "<p>इन मानकों से जुड़े प्रश्न या सुधार के अनुरोध के लिए <a href=\"mailto:{email}\">{email}</a> पर संपर्क करें।</p>"]),
    },
}
T["en"].update({
    "markets": "Markets",
    "home_all_title": "Latest India News, World News & Trending Updates | TrendPulse India",
    "home_all_desc": "Latest India and world news, breaking updates, politics, business, markets, sports, cricket, technology, AI and entertainment in English and Hindi, with source links.",
    "home_lang_title": "Latest English News from India: Business, Sports, Tech & More | TrendPulse India",
    "home_lang_desc": "Read the latest India and world news in English: politics, business, markets, sports, cricket, technology, AI and entertainment, with links to original reports.",
    "digest_desc": "{title} — reported by {pubs}. Source-linked digest, {date}.",
    "feed_desc": "Source-linked digests of trending topics from India.",
})
T["hi"].update({
    "markets": "बाज़ार",
    "home_all_title": "भारत की ताज़ा खबरें, दुनिया की खबरें और ट्रेंडिंग अपडेट | TrendPulse India",
    "home_all_desc": "भारत और दुनिया की ताज़ा खबरें, राजनीति, व्यापार, शेयर बाज़ार, खेल, क्रिकेट, तकनीक, AI और मनोरंजन की हिंदी व अंग्रेज़ी अपडेट, मूल स्रोतों के लिंक के साथ।",
    "home_lang_title": "भारत की ताज़ा हिंदी खबरें: राजनीति, व्यापार, खेल और तकनीक | TrendPulse India",
    "home_lang_desc": "भारत और दुनिया की ताज़ा हिंदी खबरें: राजनीति, व्यापार, अर्थव्यवस्था, खेल, क्रिकेट, तकनीक, AI और मनोरंजन, मूल रिपोर्टों के लिंक के साथ।",
    "digest_desc": "{title} — {pubs} की रिपोर्टें। स्रोत-लिंक वाला डाइजेस्ट, {date}।",
    "feed_desc": "भारत के ट्रेंडिंग विषयों के स्रोत-लिंक वाले डाइजेस्ट।",
})


T["en"]["intelligence"] = "Intelligence Lab"
T["hi"]["intelligence"] = "Intelligence Lab"


INFO_PAGES = ("about", "contact", "privacy", "editorial")


def short_summary(c) -> str:
    if c["summary"]:
        s = c["summary"]
        return s if len(s) <= 200 else s[:200].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    names = sorted({s["publisher"] for s in c["sources"]})
    return T[c["lang"]]["coverage"].format(n=len(names), names=", ".join(names[:3]))


def stored_source(source: dict) -> dict:
    """Persist a source's feed timestamp only when the feed supplied a valid date."""
    result = {key: source[key] for key in ("title", "url", "publisher") if key in source}
    timestamp = parse_date(source.get("feed_timestamp", ""))
    if timestamp:
        result["feed_timestamp"] = timestamp.isoformat()
    return result


def build_post(c, now) -> dict:
    lang = c["lang"]
    sources = [stored_source(s) for s in c["sources"]]
    trend_markets = [dict(t) for t in c.get("trend_markets", [])]
    # Keep the three geography dimensions explicit in the stored record:
    # event country is inferred from the story itself; source country is based
    # on publisher identity; market is the feed/attention market. Never use a
    # publisher's country as a substitute for the event location.
    geography = geo.attribute({
        "id": make_id(lang, c["title"]), "title": c["title"],
        "source_summary": c.get("summary", ""), "summary": c.get("summary", ""),
        "sources": sources, "trend_markets": trend_markets,
    })
    event_countries = geography["event_countries"]
    event_confidence = geography["event_confidence"]
    event_country = (event_countries[0] if event_countries
                     and event_confidence in ("high", "medium") else "")
    return {
        "id": make_id(lang, c["title"]), "lang": lang, "slug": make_slug(lang, c["title"]),
        "url": f"{lang}/posts/{make_slug(lang, c['title'])}.html", "title": c["title"],
        "summary": short_summary(c), "source_summary": c["summary"][:2400], "article_body": c.get("article_body", ""),
        "article_length_chars": len(tidy(c.get("summary", "") + "\n\n" + c.get("article_body", ""))),
        "category": c["category"],
        "published_at": c["published"].isoformat(), "generated_at": now.isoformat(), "kind": "digest",
        "keyword": c["keyword"], "score": c.get("score", 0),
        "market": c.get("market", "IN"), "feed_country": c.get("feed_country", ""),
        "country": event_country, "event_countries": event_countries,
        "event_country_confidence": event_confidence,
        "source_countries": geography["source_countries"],
        "trending_in": geography["trending_in"],
        "trend_markets": trend_markets,
        "sources": sources,
        "image_url": safe_url(c.get("image_url", "")) or "",
        "image_search_title": c.get("image_search_title", ""),
        "source_title": c.get("source_title", ""),
        "translated_from": c.get("translated_from", ""),
        "machine_translated": bool(c.get("machine_translated") or c.get("translated_from") == "en"),
        "translation_reviewed": bool(c.get("translation_reviewed")),
    }


def load_review(path):
    ok = lambda d: isinstance(d, dict) and isinstance(d.get("items"), list)
    return load_json(path, {"version": 1, "items": []}, ok)


def review_item(c, now, reasons, cfg=None) -> dict:
    cfg = cfg or {}
    return {"id": make_id(c["lang"], c["title"]), "lang": c["lang"], "title": c["title"], "category": c["category"],
            "published_at": c["published"].isoformat(), "summary": c["summary"], "sources": c["sources"],
            "market": c.get("market", "IN"), "keyword": c.get("keyword"), "feed": c.get("feed", ""),
            "machine_translated": bool(c.get("machine_translated")),
            "translated_from": c.get("translated_from", ""),
            "source_title": c.get("source_title", ""),
            "image_search_title": c.get("image_search_title", ""),
            "article_body": c.get("article_body", ""), "score": c.get("score", 0),
            "trend_markets": c.get("trend_markets", []),
            "trend_traffic": c.get("trend_traffic", ""),
            "trend_started_at": c["published"].isoformat() if c.get("published") else "",
            "trend_age_hours": round(max(0.0, (now - c["published"]).total_seconds() / 3600), 2) if c.get("published") else None,
            "freshness_window": ("last_hour" if c.get("published") and now - c["published"] <= timedelta(hours=cfg.get("trend_preferred_age_hours", 1)) else "last_4_hours"),
            "queued_at": now.isoformat(), "reasons": reasons}


def queue_for_approval(candidate, now, cfg, queue) -> bool:
    """Hold Google Trends candidates; queue only trends started within the last four hours."""
    if not cfg.get("approval_mode", False) or not candidate.get("trend_markets"):
        return False
    published = candidate.get("published")
    if not published:
        return True
    age_hours = (now - published).total_seconds() / 3600
    max_age = cfg.get("trend_max_age_hours", 4)
    # Trends older than the fallback window are deliberately dropped, never auto-published.
    if age_hours < -1 or age_hours > max_age:
        return True
    if len(queue) < cfg.get("max_review_items_per_run", 20):
        queue.append(review_item(candidate, now, ["approval_required"], cfg))
    return True



NATIVE_HINDI_PUBLISHER_DOMAINS = (
    "pib.gov.in", "amarujala.com", "aajtak.in", "jagran.com",
    "bhaskar.com", "livehindustan.com", "navbharattimes.indiatimes.com",
)


def has_native_hindi_publisher_evidence(candidate: dict) -> bool:
    """Recognise native Hindi publisher evidence even when clustering starts with Google News.

    A Google News cluster can retain its aggregator feed as the primary feed name
    while merging a direct Hindi publisher feed later. Treat that cluster as native
    only when the direct feed is recorded, or a known publisher source link carries
    a Hindi-script source headline. English source headlines do not bypass review.
    """
    if candidate.get("lang") != "hi":
        return False
    feed_names = [candidate.get("feed", ""), *candidate.get("merged_feeds", [])]
    if any("(direct publisher feed)" in str(name).strip().casefold()
           for name in feed_names if name):
        return True
    for source in candidate.get("sources", []) or []:
        if not isinstance(source, dict):
            continue
        host = (urllib.parse.urlsplit(str(source.get("url") or "")).hostname or "").casefold()
        known_native_domain = any(
            host == domain or host.endswith("." + domain)
            for domain in NATIVE_HINDI_PUBLISHER_DOMAINS
        )
        # Google News often wraps the original publisher URL. In that case the
        # source URL is news.google.com, but its publisher field still identifies
        # the original newsroom. Accept only a publisher in the curated country
        # registry with a genuinely Devanagari source headline; English/localised
        # aggregator headlines remain held for editorial review.
        known_registered_publisher = bool(geo.publisher_country(
            source.get("publisher", ""), source.get("url", "")
        ))
        if (known_native_domain or known_registered_publisher) and deva_ratio(source.get("title", "")) >= 0.20:
            return True
    return False


def requires_hindi_editorial_review(candidate: dict, cfg: dict) -> bool:
    """Hold aggregator-localized Hindi unless a native Hindi publisher backs the cluster.

    Google News can localise an English publisher headline into Hindi. However,
    clustering may merge a genuine direct Hindi publisher report into that same
    story. In that case the native publisher is valid provenance and the candidate
    should proceed through the normal quality, language, duplicate and freshness gates.
    """
    feed_name = str(candidate.get("feed", "")).strip().casefold()
    return (cfg.get("review_hindi_aggregator_candidates", True)
            and candidate.get("lang") == "hi"
            and feed_name.startswith("google news")
            and not has_native_hindi_publisher_evidence(candidate))


def hindi_editorial_script_reasons(candidate: dict) -> list:
    """Flag Hindi-labelled copy that is predominantly English or contains encoding damage.

    Common Latin acronyms and names remain acceptable when the surrounding text is
    genuinely written in Devanagari. This is a conservative review signal, not a rewrite.
    """
    if candidate.get("lang") != "hi":
        return []
    reasons = []
    title = normalize_text(candidate.get("title", ""))
    summary = normalize_text(candidate.get("summary", ""))
    if "\ufffd" in title or "\ufffd" in summary:
        reasons.append("hindi_text_encoding_issue")
    if title and deva_ratio(title) < 0.20 and latin_ratio(title) >= 0.55:
        reasons.append("hindi_title_script_mismatch")
    if summary and deva_ratio(summary) < 0.15 and latin_ratio(summary) >= 0.65:
        reasons.append("hindi_summary_script_mismatch")
    return sorted(set(reasons))

def attach_geo_signals(posts_doc, c, threshold) -> bool:
    """A duplicate of a published story may still prove attention in another country: record that signal."""
    new = [t for t in c.get("trend_markets", []) if t.get("country")]
    if not new:
        return False
    cid, tk = make_id(c["lang"], c["title"]), tokens(c["title"])
    for post in posts_doc["posts"]:
        if post.get("lang") != c["lang"]:
            continue
        if post.get("id") == cid or jaccard(tk, tokens(post.get("title", ""))) >= threshold:
            have = {t.get("country") for t in post.get("trend_markets", [])}
            added = [dict(t) for t in new if t["country"] not in have]
            if added:
                post["trend_markets"] = list(post.get("trend_markets", [])) + added
                return True
            return False
    return False


def known_entries(posts_doc, pub_doc) -> list:
    k = [{
        "id": p.get("id"), "lang": p.get("lang"), "title": p.get("title", ""),
        "content": tidy((p.get("source_summary") or p.get("summary") or "") + " " + (p.get("article_body") or "")),
    } for p in posts_doc["posts"]]
    # Historical IDs retain headline-level protection; archived content is not stored.
    return k + [{"id": i.get("id"), "lang": i.get("id", "")[:2], "title": i.get("title", "")} for i in pub_doc["items"]]


ID_RE = re.compile(r"^(en|hi)-[0-9a-f]{10}$")


def unpublish(root, post_id) -> dict:
    """Remove one post from the site on purpose. A copy is kept in unpublished.json; published.json keeps the id,
    so the pipeline will not regenerate it."""
    if not ID_RE.match(post_id or ""):
        raise ValueError("post id must look like en-0123456789 or hi-0123456789")
    root = Path(root); cfg = load_config(root / "config.json")
    doc = load_posts(root / "posts.json")
    post = next((p for p in doc["posts"] if p.get("id") == post_id), None)
    if post is None:
        raise KeyError(f"no post with id {post_id}")
    bak = load_json(root / "unpublished.json", {"version": 1, "items": []}, lambda d: isinstance(d, dict) and isinstance(d.get("items"), list))
    bak["items"].append({**post, "unpublished_at": datetime.now(timezone.utc).isoformat()})
    write_json(root / "unpublished.json", bak)                     # 1. backup first
    remaining = [p for p in doc["posts"] if p.get("id") != post_id]
    write_json(root / "posts.json", {"version": 1, "posts": remaining})  # 2. remove from the store
    if POST_URL_RE.match(post.get("url", "")):                      # 3. delete only its own page (path pattern validated)
        (root / post["url"]).unlink(missing_ok=True)
    render_site(root, cfg, remaining)                               # 4. refresh lists and sitemap
    return post


def purge_unreviewed_translations(root) -> list:
    """Remove unreviewed machine-translated editions from public content, preserving backups."""
    root = Path(root)
    cfg = load_config(root / "config.json")
    doc = load_posts(root / "posts.json")
    victims = [p for p in doc["posts"]
               if (p.get("machine_translated") or p.get("translated_from") == "en")
               and not p.get("translation_reviewed")]
    if not victims:
        return []
    backup = load_json(root / "unpublished.json", {"version": 1, "items": []},
                       lambda d: isinstance(d, dict) and isinstance(d.get("items"), list))
    existing = {item.get("id") for item in backup["items"]}
    now = datetime.now(timezone.utc).isoformat()
    for post in victims:
        if post.get("id") not in existing:
            backup["items"].append({**post, "unpublished_at": now,
                                    "unpublish_reason": "unreviewed_machine_translation"})
        url = post.get("url", "")
        if POST_URL_RE.match(url):
            (root / url).unlink(missing_ok=True)
    # Persist backups before changing the public post store.
    write_json(root / "unpublished.json", backup)
    victim_ids = {p["id"] for p in victims}
    remaining = [p for p in doc["posts"] if p.get("id") not in victim_ids]
    write_json(root / "posts.json", {"version": 1, "posts": remaining})
    render_site(root, cfg, remaining)
    return victims


def approve(root, item_id, now=None) -> dict:
    """Publish one reviewed item from review.json (a human decision; the quality gate is not re-run)."""
    root = Path(root); cfg = load_config(root / "config.json"); now = now or datetime.now(timezone.utc)
    rev = load_review(root / "review.json")
    it = next((i for i in rev["items"] if i["id"] == item_id), None)
    if not it:
        raise KeyError(f"no review item with id {item_id}")
    posts_doc, pub_doc = load_posts(root / "posts.json"), load_published(root / "published.json")
    c = {"title": it["title"], "keyword": it.get("keyword"), "published": parse_date(it["published_at"]), "summary": it["summary"],
         "sources": it["sources"], "lang": it["lang"], "category": it["category"], "score": it.get("score", 0),
         "market": it.get("market", "IN"), "feed_country": it.get("feed_country", ""),
         "feed": it.get("feed", ""), "trend_markets": list(it.get("trend_markets", [])),
         "machine_translated": bool(it.get("machine_translated")),
         "translation_reviewed": bool(it.get("machine_translated")),
         "translated_from": it.get("translated_from", ""), "source_title": it.get("source_title", ""),
         "image_search_title": it.get("image_search_title", ""),
         "article_body": it.get("article_body", "")}
    if len(tidy(c.get("summary", "") + "\n\n" + c.get("article_body", ""))) < cfg.get("min_article_chars", 1500):
        raise ValueError("article is below the 1,500-character minimum; add source-backed detail before approval")
    # Recheck freshness, language, sourcing and substance at approval time too;
    # an old queued topic must not be published just because it was once eligible.
    approval_reasons = check_quality(c, cfg, now)
    if approval_reasons:
        raise ValueError("approval blocked by quality checks: " + ", ".join(approval_reasons))
    if is_duplicate(c, known_entries(posts_doc, pub_doc), cfg["duplicate_similarity"]):
        raise ValueError("already published or near-duplicate of a published topic")
    post = build_post(c, now)
    if not valid_post(post):
        raise ValueError("item does not form a valid post")
    posts_doc["posts"].append(post)
    render_site(root, cfg, posts_doc["posts"])
    write_json(root / "posts.json", {"version": 1, "posts": posts_doc["posts"]})
    pub_doc["items"].append({"id": post["id"], "title": post["title"], "url": post["url"], "published_at": post["published_at"]})
    write_json(root / "published.json", pub_doc)
    rev["items"] = [i for i in rev["items"] if i["id"] != item_id]
    write_json(root / "review.json", rev)
    return post


def valid_post(p) -> bool:
    try:
        return (isinstance(p, dict) and p["lang"] in LANGS and bool(POST_URL_RE.match(p["url"]))
                and p["url"] == f"{p['lang']}/posts/{p['slug']}.html" and bool(p["title"])
                and p["category"] in CATEGORIES and parse_date(p["published_at"]) is not None
                and isinstance(p["sources"], list) and len(p["sources"]) > 0
                and all(safe_url(s.get("url")) for s in p["sources"])
                and not blocked_content(p))
    except (KeyError, TypeError, AttributeError):
        return False


# ---------------------------------------------------------------- rendering
esc = lambda s: html.escape(str(s), quote=True)


def cat_label(key, lang):
    return CATEGORIES.get(key, (key, key))[0 if lang == "en" else 1]


def ist_date(iso: str) -> str:
    return parse_date(iso).astimezone(IST).strftime("%Y-%m-%d")


def ist_datetime(iso: str) -> str:
    """Format a source-provided timestamp in IST without implying a verified update time."""
    dt = parse_date(iso)
    return dt.astimezone(IST).strftime("%Y-%m-%d %H:%M IST") if dt else ""


def canon_path(path: str) -> str:
    return "" if path == "index.html" else (path[:-10] if path.endswith("/index.html") else path)


# Stored under en/ because the Auto Blog workflow already commits that folder, so history survives between runs.
MARKET_FILE = "en/market-data.json"
# Records the clock the pages were rendered with. The "generated files are up to date" check replays that clock,
# so a story crossing a 72h/48h/7-day window boundary between two CI steps can no longer fail a build.
BUILD_INFO = "en/build-info.json"
DEFAULT_SOCIAL_IMAGE = "assets/og-default.png"   # 1200x630, used when a page has no article image
LOGO_IMAGE = "assets/logo.png"                   # 512x512, referenced by Organization schema


def iso_seconds(iso: str) -> str:
    """Normalise a stored timestamp to second precision (e.g. 2026-11-01T20:50:00+00:00)."""
    dt = parse_date(iso)
    return dt.replace(microsecond=0).isoformat() if dt else iso


def trim_text(text: str, max_chars: int) -> str:
    text = normalize_text(text)
    if len(text) <= max_chars:
        return text
    return text[:max_chars + 1].rsplit(" ", 1)[0].rstrip(" ,;:-.।") + "…"


def digest_description(cfg, p) -> str:
    """Build a unique, language-matched description led by the actual story headline."""
    explicit = normalize_text(p.get("seo_description", ""))
    if explicit:
        return trim_text(explicit, 155)
    lang = p.get("lang", "en")
    title = normalize_text(p.get("title", ""))
    # A headline-first snippet keeps two reports about the same event distinct
    # while adding useful, source-backed context from the article.
    context = ""
    for candidate in (p.get("article_body"), p.get("summary"), p.get("source_summary")):
        candidate = tidy(candidate or "")
        if len(candidate) >= 50:
            context = seo_description(candidate, 155)
            break
    if context.casefold().startswith(title.casefold()):
        context = context[len(title):].lstrip(" :-—।")
    if title and context:
        separator = " — " if lang == "en" else "। "
        budget = max(0, 155 - len(title) - len(separator))
        context = trim_text(context, budget) if budget else ""
        return trim_text(title + (separator + context if context else ""), 155)
    if title:
        if lang == "hi":
            return trim_text(f"{title} से जुड़ी अहम जानकारी और मूल स्रोतों की रिपोर्ट।", 155)
        return trim_text(f"{title}. Read the key details and original source reports.", 155)
    return "TrendPulse India: source-linked news and updates."


def org_node(cfg) -> dict:
    base = cfg["site_url"]
    return {"@type": "Organization", "@id": f"{base}/#organization", "name": cfg["site_name"], "url": f"{base}/",
            "logo": {"@type": "ImageObject", "url": f"{base}/{LOGO_IMAGE}", "width": 512, "height": 512},
            "contactPoint": {"@type": "ContactPoint", "contactType": "editorial", "email": cfg["contact_email"]}}


def website_node(cfg) -> dict:
    base = cfg["site_url"]
    return {"@type": "WebSite", "@id": f"{base}/#website", "url": f"{base}/", "name": cfg["site_name"],
            "inLanguage": ["en-IN", "hi-IN"], "publisher": {"@id": f"{base}/#organization"},
            "about": ["India news", "world news", "breaking news", "national news", "politics", "business news", "economy", "financial markets", "stock market", "sports news", "cricket", "technology news", "artificial intelligence", "science", "health", "education", "entertainment"],
            "keywords": ["India news", "latest news", "breaking news", "world news", "Hindi news", "English news", "politics", "business", "economy", "stock market", "sports", "cricket", "technology", "AI", "science", "health", "education", "entertainment"]}


def page(cfg, lang, path, title, desc, body, alternates=(), jsonld=None, noindex=False, active="", app=False, og_type="website", og_image=None, og_image_alt="", extra_head=""):
    up = "../" * path.count("/")
    L, name, base = T[lang], cfg["site_name"], cfg["site_url"]
    canonical = f"{base}/{canon_path(path)}"
    # Listing titles already include the brand; avoid repeating it in SERP titles.
    full_title = title if (title == name or title.startswith(name + " — ") or title.startswith(name + " | ") or title.endswith(" — " + name) or title.endswith(" | " + name)) else f"{title} | {name}"
    alt = "".join(f'<link rel="alternate" hreflang="{h}" href="{esc(base + "/" + canon_path(p))}">\n' for h, p in alternates)
    feeds = "".join(f'<link rel="alternate" type="application/rss+xml" title="{esc(name)} — {esc(T[l]["english"] if l == "en" else "हिंदी")} RSS" href="{esc(base)}/{l}/feed.xml">\n' for l in LANGS)
    social_image = safe_url(og_image or "")
    default_image = False
    if not social_image:
        social_image, default_image = f"{base}/{DEFAULT_SOCIAL_IMAGE}", True
    size = ('<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n' if default_image else "")
    social = (f'<meta property="og:image" content="{esc(social_image)}">\n{size}'
              f'<meta property="og:image:alt" content="{esc(og_image_alt or full_title)}">\n'
              f'<meta name="twitter:image" content="{esc(social_image)}">\n')
    ld = ""
    if jsonld:
        safe = json.dumps(jsonld, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        ld = '<script type="application/ld+json">' + safe + "</script>\n"
    cl = "en" if lang not in LANGS else lang
    nav = [("home", up + "index.html", ""), ("english", up + "en/index.html", ""), ("hindi", up + "hi/index.html", "hi"),
           ("countries", f"{up}{cl}/countries.html", ""), ("markets", f"{up}{cl}/markets.html", ""),
           ("business_finance", f"{up}{cl}/business-finance.html", ""),
           ("intelligence", f"{up}intelligence/index.html", ""), ("about", f"{up}{cl}/about.html", "")]
    navh = "".join(
        f'<li><a href="{esc(h)}"{(" hreflang=hi lang=hi" if lg else "")}{(" aria-current=page" if k == active else "")}>{esc(L[k])}</a></li>'
        for k, h, lg in nav)
    foot = "".join(f'<li><a href="{up}{cl}/{p}.html">{esc(L[p])}</a></li>' for p in INFO_PAGES)
    script = f'<script src="{up}assets/app.js" defer></script>\n'
    gtm = (
        '<!-- Google Tag Manager -->\n'
        '<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({\'gtm.start\':\n'
        'new Date().getTime(),event:\'gtm.js\'});var f=d.getElementsByTagName(s)[0],\n'
        'j=d.createElement(s),dl=l!=\'dataLayer\'?\'&l=\'+l:\'\';j.async=true;j.src=\n'
        '\'https://www.googletagmanager.com/gtm.js?id=\'+i+dl;f.parentNode.insertBefore(j,f);\n'
        "})(window,document,'script','dataLayer','GTM-PZBXD43X');</script>\n"
        '<!-- End Google Tag Manager -->\n'
    )
    gtm_noscript = (
        '<!-- Google Tag Manager (noscript) -->\n'
        f'<noscript><iframe src="https://www.googletagmanager.com/ns.html?id={GTM_CONTAINER_ID}" '
        'height="0" width="0" style="display:none;visibility:hidden"></iframe></noscript>\n'
        '<!-- End Google Tag Manager (noscript) -->\n'
    )
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
{gtm}<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b1f3a">
<meta name="msvalidate.01" content="7441647D49BF98AAA325F968D815D205">
<link rel="icon" type="image/png" sizes="512x512" href="{up}assets/logo.png">
<link rel="apple-touch-icon" href="{up}assets/logo.png">
<title>{esc(full_title)}</title>
<meta name="description" content="{esc(desc)}">
<meta name="author" content="{esc(name)}">
<meta name="robots" content="{'noindex,follow' if noindex else 'index,follow,max-snippet:-1,max-image-preview:large,max-video-preview:-1'}">
<link rel="canonical" href="{esc(canonical)}">
{alt}{feeds}<meta property="og:site_name" content="{esc(name)}">
<meta property="og:type" content="{og_type}">
<meta property="og:title" content="{esc(full_title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{esc(canonical)}">
<meta property="og:locale" content="{L['locale']}">
{extra_head}<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(full_title)}">
<meta name="twitter:description" content="{esc(desc)}">
<meta name="twitter:url" content="{esc(canonical)}">
{social}<link rel="stylesheet" href="{up}assets/style.css">
{ld}{script}</head>
<body>
{gtm_noscript}<a class="skip" href="#main">{esc(L['skip'])}</a>
<header class="site-header">
<div class="utility-bar"><div class="wrap utility-inner"><span>INDIA FIRST <i aria-hidden="true">•</i> GLOBAL PERSPECTIVE</span><span>ENGLISH <i aria-hidden="true">/</i> हिंदी</span></div></div>
<div class="wrap bar">
<a class="brand" href="{up}index.html"><span>{esc(name)}</span><small>REAL NEWS · GLOBAL CONTEXT</small></a>
<button class="menu-toggle" type="button" aria-controls="primary-navigation" aria-expanded="false" aria-label="{"मेन्यू खोलें" if lang == "hi" else "Open menu"}">
<span aria-hidden="true"></span><span aria-hidden="true"></span><span aria-hidden="true"></span>
</button>
<nav class="primary-nav" id="primary-navigation" aria-label="{esc(L['nav'])}" tabindex="-1">
<div class="mobile-menu-heading"><strong>{esc(name)}</strong><button class="menu-close" type="button" aria-label="{"मेन्यू बंद करें" if lang == "hi" else "Close menu"}">×</button></div>
<ul>{navh}</ul>
<div class="mobile-menu-footer"><a href="{up}{cl}/editorial.html">{esc(L['editorial'])}</a><a href="{up}{cl}/contact.html">{esc(L['contact'])}</a><a href="{up}{cl}/privacy.html">{esc(L['privacy'])}</a></div>
</nav>
</div></header>
<main id="main" class="wrap">
{body}
</main>
<footer class="site-footer"><div class="wrap">
<nav aria-label="{esc(L['footer'])}"><ul>{foot}</ul></nav>
<p>© {esc(name)}.</p>
</div></footer>
</body>
</html>
"""


# ---------------------------------------------------------------- RSS
def rss_xml(cfg, posts, lang) -> str:
    """RSS 2.0 feed of indexable digests. Deterministic: no wall-clock values, so --check stays stable."""
    base, L = cfg["site_url"], T[lang]
    items = sorted((p for p in posts if p["lang"] == lang and indexable(p, cfg)), key=lambda p: p["published_at"], reverse=True)[:30]
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n<channel>\n',
             f'<title>{esc(cfg["site_name"])} — {esc(L["tagline"])}</title>\n',
             f'<link>{esc(base)}/{lang}/</link>\n<description>{esc(L["feed_desc"])}</description>\n',
             f'<language>{"hi-in" if lang == "hi" else "en-in"}</language>\n',
             f'<atom:link href="{esc(base)}/{lang}/feed.xml" rel="self" type="application/rss+xml"/>\n']
    if items:
        parts.append(f'<lastBuildDate>{format_datetime(parse_date(items[0]["published_at"]))}</lastBuildDate>\n')
    for p in items:
        url = f"{base}/{p['url']}"
        parts.append(f'<item><title>{esc(p["title"])}</title><link>{esc(url)}</link><guid isPermaLink="true">{esc(url)}</guid>'
                     f'<pubDate>{format_datetime(parse_date(p["published_at"]))}</pubDate>'
                     f'<category>{esc(cat_label(p["category"], lang))}</category>'
                     f'<description>{esc(digest_description(cfg, p))}</description></item>\n')
    parts.append("</channel>\n</rss>\n")
    return "".join(parts)


# ---------------------------------------------------------------- market reference-rate pages
MARKET_IDS = {
    "XAU.24K.INR.G": ("Gold 24K (₹ per gram)", "सोना 24K (₹ प्रति ग्राम)", "₹", "gold-price-today"),
    "XAU.22K.INR.G": ("Gold 22K (₹ per gram)", "सोना 22K (₹ प्रति ग्राम)", "₹", "gold-price-today"),
    "XAG.INR.KG": ("Silver (₹ per kg)", "चाँदी (₹ प्रति किलो)", "₹", "silver-price-today"),
    "SENSEX.INR.IDX": ("Sensex (points)", "सेंसेक्स (अंक)", "", "sensex-today"),
    "NIFTY50.INR.IDX": ("Nifty 50 (points)", "निफ्टी 50 (अंक)", "", "nifty-today"),
    "NIFTYBANK.INR.IDX": ("Bank Nifty (points)", "बैंक निफ्टी (अंक)", "", "nifty-today"),
}
MARKET_PAGES = {
    "gold-price-today": {
        "ids": ["XAU.24K.INR.G", "XAU.22K.INR.G"], "kw": r"\bgold\b|सोना|सोने",
        "en": ("Gold Price Today in India: 24K and 22K Daily Reference Rate", "Gold price today in India (24K and 22K)", "Daily reference rates for gold in India:"),
        "hi": ("आज का सोने का भाव: 24K और 22K दैनिक संदर्भ दर", "भारत में आज का सोने का भाव (24K और 22K)", "भारत में सोने के दैनिक संदर्भ मान:")},
    "silver-price-today": {
        "ids": ["XAG.INR.KG"], "kw": r"\bsilver\b|चाँदी|चांदी",
        "en": ("Silver Price Today in India: Daily Reference Rate per kg", "Silver price today in India", "Daily reference rate for silver in India:"),
        "hi": ("आज का चाँदी का भाव: प्रति किलो दैनिक संदर्भ दर", "भारत में आज का चाँदी का भाव", "भारत में चाँदी का दैनिक संदर्भ मान:")},
    "sensex-today": {
        "ids": ["SENSEX.INR.IDX"], "kw": r"\bsensex\b|सेंसेक्स",
        "en": ("Sensex Today: Daily Reference Value and Recent History", "Sensex today", "Daily reference value of the Sensex:"),
        "hi": ("आज का सेंसेक्स: दैनिक संदर्भ मान और हालिया इतिहास", "आज का सेंसेक्स", "सेंसेक्स का दैनिक संदर्भ मान:")},
    "nifty-today": {
        "ids": ["NIFTY50.INR.IDX", "NIFTYBANK.INR.IDX"], "kw": r"\bnifty\b|निफ्टी",
        "en": ("Nifty 50 and Bank Nifty Today: Daily Reference Values", "Nifty 50 and Bank Nifty today", "Daily reference values of the Nifty indices:"),
        "hi": ("आज का निफ्टी 50 और बैंक निफ्टी: दैनिक संदर्भ मान", "आज का निफ्टी 50 और बैंक निफ्टी", "निफ्टी सूचकांकों के दैनिक संदर्भ मान:")},
}
MARKET_TEXT = {
    "en": {"hub_title": "Gold, Silver, Sensex and Nifty: Daily Reference Rates for India",
           "hub_h1": "Daily market reference rates", "hub_lead": "Gold, silver, Sensex and Nifty values as last collected from the data provider.",
           "recent": "Recent daily values", "date": "Date", "change": "Change", "latest": "Latest", "as_of": "as of",
           "related": "Related digests", "none": "No related digests in the last few days.",
           "about": "About this data", "all_markets": "All market rates",
           "disclaimer": "Daily reference prices, not live trading quotes. Gold and silver are IBJA benchmarks; Nifty indices are from NSE, as described by the data provider. General information only, not investment advice.",
           "source": "Data source", "empty": "Market reference rates have not been collected yet. They appear here after the next scheduled data update.",
           "desc_tail": "Reference values, not live quotes.", "instrument": "Instrument"},
    "hi": {"hub_title": "सोना, चाँदी, सेंसेक्स और निफ्टी: भारत के लिए दैनिक संदर्भ दरें",
           "hub_h1": "दैनिक बाज़ार संदर्भ दरें", "hub_lead": "डेटा प्रदाता से अंतिम बार एकत्र किए गए सोना, चाँदी, सेंसेक्स और निफ्टी के मान।",
           "recent": "हाल के दैनिक मान", "date": "तारीख़", "change": "बदलाव", "latest": "ताज़ा", "as_of": "तारीख़",
           "related": "संबंधित डाइजेस्ट", "none": "पिछले कुछ दिनों में कोई संबंधित डाइजेस्ट नहीं।",
           "about": "इस डेटा के बारे में", "all_markets": "सभी बाज़ार दरें",
           "disclaimer": "ये दैनिक संदर्भ कीमतें हैं, लाइव ट्रेडिंग भाव नहीं। सोना और चाँदी IBJA बेंचमार्क पर आधारित हैं; Nifty सूचकांक NSE से हैं। यह सामान्य जानकारी है, निवेश सलाह नहीं।",
           "source": "डेटा स्रोत", "empty": "बाज़ार की संदर्भ दरें अभी एकत्र नहीं हुई हैं। अगले निर्धारित अपडेट के बाद वे यहाँ दिखेंगी।",
           "desc_tail": "संदर्भ मान, लाइव भाव नहीं।", "instrument": "साधन"},
}
MARKET_MAX_HISTORY = 90


def fmt_in(value: float) -> str:
    """Format a number with Indian digit grouping and two decimals (e.g. 1,23,456.70)."""
    sign = "-" if value < 0 else ""
    whole, frac = f"{abs(value):.2f}".split(".")
    if len(whole) > 3:
        head, tail, groups = whole[:-3], whole[-3:], []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{sign}{whole}.{frac}"


def load_market(path) -> dict:
    return load_json(path, {"version": 1, "provider_status": "unknown", "series": {}},
                     lambda d: isinstance(d, dict) and isinstance(d.get("series"), dict))


def market_observations(payload) -> dict:
    """Return {instrument_id: {date, value, change_pct}} for observations we are willing to publish."""
    out = {}
    rows = payload.get("observations") if isinstance(payload, dict) else None
    for row in rows or []:
        if not isinstance(row, dict) or row.get("instrument_id") not in MARKET_IDS:
            continue
        value, day = row.get("value"), row.get("date")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) == float("inf"):
            continue
        if row.get("filled_from") is not None or row.get("status") not in ("final", "provisional", "estimated"):
            continue
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        change = row.get("change_pct")
        change = float(change) if isinstance(change, (int, float)) and not isinstance(change, bool) and change == change else None
        out[row["instrument_id"]] = {"date": day, "value": float(value), "change_pct": change}
    return out


def update_market(root, cfg, fetcher, now=None) -> int:
    """Fetch the daily reference rates (free, no key) and merge them into en/market-data.json. Never raises."""
    if not cfg.get("market_enabled", True):
        return 0
    root = Path(root)
    try:
        payload = json.loads(fetcher(cfg["market_endpoint"]))
        observed = market_observations(payload)
    except Exception as exc:                          # network, JSON or schema problems must not break the pipeline
        log.warning("market data update skipped: %s", exc)
        return 0
    status = "unknown"
    try:
        meta = json.loads(fetcher(cfg["market_meta_endpoint"]))
        if isinstance(meta, dict) and isinstance(meta.get("status"), str):
            status = meta["status"]
    except Exception as exc:
        log.info("market metadata unavailable: %s", exc)
    if not observed:
        log.warning("market data update: no publishable observations")
        return 0
    (root / MARKET_FILE).parent.mkdir(parents=True, exist_ok=True)
    doc = load_market(root / MARKET_FILE)
    for inst, obs in observed.items():
        series = [r for r in doc["series"].get(inst, []) if isinstance(r, dict) and r.get("date") != obs["date"]]
        series.append(obs)
        series.sort(key=lambda r: r["date"])
        doc["series"][inst] = series[-MARKET_MAX_HISTORY:]
    doc["provider_status"] = status
    doc["updated"] = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
    write_json(root / MARKET_FILE, doc)
    return len(observed)


def _market_latest(market, inst):
    series = (market.get("series") or {}).get(inst) or []
    return series[-1] if series else None


def _market_rows(market, ids, limit=30):
    dates = sorted({r["date"] for i in ids for r in market["series"].get(i, [])}, reverse=True)[:limit]
    by = {i: {r["date"]: r for r in market["series"].get(i, [])} for i in ids}
    return dates, by


def _fmt_value(inst, row, lang) -> str:
    unit = MARKET_IDS[inst][2]
    return f"{unit}{fmt_in(row['value'])}"


def _fmt_change(row) -> str:
    c = row.get("change_pct") if row else None
    return "—" if c is None else f"{'+' if c > 0 else ''}{c:.2f}%"


def market_pages(cfg, market, posts, now=None) -> dict:
    """Static, crawlable reference-rate pages (hub + one per asset) for both languages.

    Asset pages exist only when real data has been collected; with no data only a noindex hub is produced.
    """
    base, files = cfg["site_url"], {}
    has_data = any(market["series"].get(i) for i in MARKET_IDS)
    today = (now or datetime.now(timezone.utc)).date()
    for lang in LANGS:
        L, M = T[lang], MARKET_TEXT[lang]
        li = 1 if lang == "hi" else 0
        crumbs_home = {"@type": "ListItem", "position": 1, "name": L["home"], "item": f"{base}/{lang}/"}
        hub_path = f"{lang}/markets.html"
        alternates_hub = [("en", "en/markets.html"), ("hi", "hi/markets.html")]
        source_html = f'{esc(M["source"])}: <a href="https://snapdata.dev/docs/" rel="noopener noreferrer">snapdata.dev</a>'
        if not has_data:
            body = (f'<article class="post market-page market-empty"><header class="market-hub-hero"><p class="market-eyebrow">MARKET INTELLIGENCE</p>'
                         f'<h1>{esc(M["hub_h1"])}</h1><p>{esc(M["empty"])}</p></header>'
                         f'<p class="notice">{esc(M["disclaimer"])}</p></article>')
            files[hub_path] = page(cfg, lang, hub_path, M["hub_title"], M["hub_lead"], body, alternates_hub, noindex=True, active="markets")
            continue
        newest = max(r["date"] for i in MARKET_IDS for r in market["series"].get(i, [])[-1:])
        newest_day = datetime.strptime(newest, "%Y-%m-%d").date()
        # Allow a week for weekends/holidays/provider delays; older observations must not look current.
        market_stale = any(
            (today - datetime.strptime(_market_latest(market, inst)["date"], "%Y-%m-%d").date()) > timedelta(days=7)
            for inst in MARKET_IDS if _market_latest(market, inst)
        )
        stale_notice = (
            "Market data is delayed. These are the last available reference values, not current rates."
            if lang == "en" else
            "बाज़ार डेटा अपडेट नहीं है। ये अंतिम उपलब्ध संदर्भ दरें हैं, वर्तमान दरें नहीं।"
        )
        freshness_label = ("STALE DATA · LAST AVAILABLE" if lang == "en" else "पुराना डेटा · अंतिम उपलब्ध")
        rows = ""
        for inst, (en_l, hi_l, _u, slug) in MARKET_IDS.items():
            last = _market_latest(market, inst)
            if last:
                rows += (f'<tr><th scope="row"><a href="{slug}.html">{esc((en_l, hi_l)[li])}</a></th><td>{esc(_fmt_value(inst, last, lang))}</td>'
                         f'<td>{esc(_fmt_change(last))}</td><td><time datetime="{esc(last["date"])}">{esc(last["date"])}</time></td></tr>')
        market_kicker = "बाज़ार की नब्ज़ • भारत" if lang == "hi" else "INDIA MARKET INTELLIGENCE"
        market_updated = f'{esc(M["as_of"])} {esc(newest)}'
        freshness_html = f'<p class="notice market-stale-notice" role="status">{esc(stale_notice)}</p>' if market_stale else ""
        freshness_badge = freshness_label if market_stale else M["latest"]
        body = (f'<article class="post market-page market-hub">'
                f'<header class="market-hub-hero"><p class="market-eyebrow">{esc(market_kicker)}</p>'
                f'<h1>{esc(M["hub_h1"])}</h1><p>{esc(M["hub_lead"])}</p>'
                f'<div class="market-hero-meta"><span>{esc(M["as_of"])} · {esc(newest)}</span><span class="market-data-badge">● {esc(freshness_badge)}</span></div></header>'
                f'{freshness_html}<section class="market-data-section" aria-label="{esc(M["instrument"])}">'
                f'<div class="market-section-heading"><div><p class="market-section-kicker">MARKET WATCH</p><h2>{esc(M["latest"])}</h2></div>'
                f'<span class="market-section-count">{len(rows.split("<tr>")) - 1} {("assets" if lang == "en" else "एसेट")}</span></div>'
                f'<div class="table-wrap market-data-table"><table><thead><tr><th scope="col">{esc(M["instrument"])}</th><th scope="col">{esc(M["latest"])}</th>'
                f'<th scope="col">{esc(M["change"])}</th><th scope="col">{esc(M["date"])}</th></tr></thead><tbody>{rows}</tbody></table></div></section>'
                f'<section class="market-about"><h2>{esc(M["about"])}</h2><p class="notice">{esc(M["disclaimer"])}</p><p class="market-source">{source_html}</p></section></article>')
        series_names = [(en_l, hi_l)[li] for _i, (en_l, hi_l, _u, _s) in MARKET_IDS.items() if market["series"].get(_i)]
        first_day = min(r["date"] for i in MARKET_IDS for r in market["series"].get(i, [])[:1])
        graph = [org_node(cfg), website_node(cfg),
                 {"@type": "Dataset", "name": M["hub_title"], "description": M["hub_lead"] + " " + M["disclaimer"] + (" Original TrendPulse compilation and analysis are licensed under CC BY 4.0; underlying third-party market data remains subject to its provider terms." if lang == "en" else " TrendPulse की मूल संकलित सामग्री और विश्लेषण CC BY 4.0 के अंतर्गत लाइसेंस प्राप्त हैं; तृतीय-पक्ष बाज़ार डेटा पर उसके प्रदाता की शर्तें लागू होती हैं।"), "url": f"{base}/{canon_path(hub_path)}",
                  "creator": {"@id": f"{base}/#organization"}, "license": "https://creativecommons.org/licenses/by/4.0/",
                  "inLanguage": "hi-IN" if lang == "hi" else "en-IN", "isBasedOn": "https://snapdata.dev/docs/",
                  "temporalCoverage": f"{first_day}/{newest}", "variableMeasured": series_names,
                  "publisher": {"@id": f"{base}/#organization"}},
                 {"@type": "BreadcrumbList", "itemListElement": [crumbs_home, {"@type": "ListItem", "position": 2, "name": M["hub_h1"], "item": f"{base}/{canon_path(hub_path)}"}]}]
        desc = trim_text(f'{M["hub_lead"]} {M["desc_tail"]}', 158)
        files[hub_path] = page(cfg, lang, hub_path, M["hub_title"], desc, body, alternates_hub,
                               jsonld={"@context": "https://schema.org", "@graph": graph}, noindex=market_stale, active="markets")
        for slug, spec in MARKET_PAGES.items():
            ids = [i for i in spec["ids"] if market["series"].get(i)]
            if not ids:
                continue
            title, h1, lead = spec[lang]
            path = f"{lang}/{slug}.html"
            latest = {i: _market_latest(market, i) for i in ids}
            page_day = max(v["date"] for v in latest.values())
            page_stale = any(
                (today - datetime.strptime(v["date"], "%Y-%m-%d").date()) > timedelta(days=7)
                for v in latest.values()
            )
            page_freshness_html = (
                f'<p class="notice market-stale-notice" role="status">{esc(stale_notice)}</p>'
                if page_stale else ""
            )
            page_freshness_badge = freshness_label if page_stale else M["latest"]
            parts = [f'{(MARKET_IDS[i][0], MARKET_IDS[i][1])[li].split(" (")[0]} {_fmt_value(i, latest[i], lang)}' for i in ids]
            desc = trim_text(f'{lead} {"; ".join(parts)} ({M["as_of"]} {page_day}). {M["desc_tail"]}', 158)
            dates, by = _market_rows(market, ids)
            head = "".join(f'<th scope="col">{esc((MARKET_IDS[i][0], MARKET_IDS[i][1])[li])}</th><th scope="col">{esc(M["change"])}</th>' for i in ids)
            trs = ""
            for d in dates:
                cells = "".join(
                    (f'<td>{esc(_fmt_value(i, by[i][d], lang))}</td><td>{esc(_fmt_change(by[i][d]))}</td>' if d in by[i] else "<td>—</td><td>—</td>") for i in ids)
                trs += f'<tr><th scope="row"><time datetime="{esc(d)}">{esc(d)}</time></th>{cells}</tr>'
            latest_html = "".join(f'<li><strong>{esc((MARKET_IDS[i][0], MARKET_IDS[i][1])[li])}</strong>: {esc(_fmt_value(i, latest[i], lang))} <small>({esc(_fmt_change(latest[i]))})</small></li>' for i in ids)
            kw = re.compile(spec["kw"], re.I)
            rel = [p for p in sorted(posts, key=lambda p: p["published_at"], reverse=True)
                   if p["lang"] == lang and indexable(p, cfg) and kw.search(p["title"] + " " + (p.get("source_summary") or ""))][:5]
            rel_html = ("<ul>" + "".join(f'<li><a href="{esc(p["url"].split("/", 1)[1])}">{esc(p["title"])}</a></li>' for p in rel) + "</ul>") if rel else f'<p>{esc(M["none"])}</p>'
            body = (f'<article class="post market-page market-detail"><header class="market-detail-hero">'
                    f'<nav aria-label="breadcrumb"><a href="markets.html">← {esc(M["all_markets"])}</a></nav>'
                    f'<p class="market-eyebrow">MARKET INTELLIGENCE</p><h1>{esc(h1)}</h1>'
                    f'<p class="market-detail-updated">{esc(page_freshness_badge)} · {esc(M["as_of"])} <time datetime="{esc(page_day)}">{esc(page_day)}</time></p>'
                    f'<ul class="market-latest-list">{latest_html}</ul></header>'
                    f'{page_freshness_html}<p class="notice market-disclosure">{esc(M["disclaimer"])}</p><section class="market-data-section"><h2>{esc(M["recent"])}</h2>'
                    f'<div class="table-wrap market-data-table"><table><thead><tr><th scope="col">{esc(M["date"])}</th>{head}</tr></thead><tbody>{trs}</tbody></table></div></section>'
                    f'<section class="market-related"><h2>{esc(M["related"])}</h2>{rel_html}</section>'
                    f'<section class="market-about"><h2>{esc(M["about"])}</h2><p class="market-source">{source_html}</p></section></article>')
            graph = [org_node(cfg), website_node(cfg),
                     {"@type": "WebPage", "name": h1, "url": f"{base}/{canon_path(path)}", "inLanguage": "hi-IN" if lang == "hi" else "en-IN",
                      "dateModified": page_day, "isPartOf": {"@id": f"{base}/#website"}, "publisher": {"@id": f"{base}/#organization"}},
                     {"@type": "BreadcrumbList", "itemListElement": [
                         crumbs_home,
                         {"@type": "ListItem", "position": 2, "name": M["hub_h1"], "item": f"{base}/{canon_path(hub_path)}"},
                         {"@type": "ListItem", "position": 3, "name": h1, "item": f"{base}/{canon_path(path)}"}]}]
            files[path] = page(cfg, lang, path, title, desc, body, [("en", f"en/{slug}.html"), ("hi", f"hi/{slug}.html")],
                               jsonld={"@context": "https://schema.org", "@graph": graph}, noindex=page_stale, active="markets")
    return files


def is_machine_translated(p) -> bool:
    """Identify Hindi editions produced from an English source candidate."""
    return bool(
        p.get("machine_translated")
        or p.get("translated_from") == "en"
        or (p.get("lang") == "hi" and p.get("image_search_title")
            and p.get("image_search_title") != p.get("title"))
    )


# ---------------------------------------------------------------- country intelligence (attribution, sections, pages)
T["en"].update({
    "countries": "Countries",
    "countries_title": "News and Trends by Country: India, USA, UK, Canada, Australia, UAE",
    "countries_h1": "News and trends by country",
    "countries_lead": "Stories are grouped by four separate signals: where they trend, where the event happened, where publishers are based, and which regional feed edition collected them. These signals are not interchangeable.",
    "geo_trending": "Trending in", "geo_event": "Event country", "geo_source": "Source country", "geo_edition": "Feed edition", "geo_edition_help": "The country this feed was configured to cover; it does not claim the event happened there or the publisher is based there.",
    "geo_trending_help": "Where attention is measurable: the story appears in that country's Google Trends feed, or at least two publishers based there reported it.",
    "geo_event_help": "Where the events appear to have happened, inferred from place names in the headline and summary. It can be wrong or unknown.",
    "geo_source_help": "Where the reporting publishers are based. Publishers we cannot place are not counted.",
    "geo_unknown": "Not determined", "geo_none": "No measurable signal yet", "geo_inferred": "inferred",
    "geo_panel": "Where this story sits", "geo_method": "Country labels remain separate: a story can trend in one country, happen in another, be reported from a third, and be collected by a feed configured for a fourth.",
    "ev_trends": "Appears in the Google Trends feed for {country}", "ev_coverage": "Reported by {n} publishers based in {country}: {names}",
    "country_page_title": "{name} News and Trending Topics: Latest Source-Linked Digests",
    "country_h1": "{name}: trends and news",
    "country_desc": "Source-linked digests about {name}: what is trending there, what happened there and what {name}-based publishers report, with links to every original article.",
    "country_lenses": "Four separate signals: trending (measured attention), event (where it happened), source (where the publisher is based) and feed edition (the regional feed that collected the story).",
    "sec_trending": "Trending in {name}", "sec_event": "Happening in {name}", "sec_source": "Reported by publishers based in {name}", "sec_edition": "Stories collected from {name}-focused feeds",
    "sec_empty": "No stories in the current window.", "country_thin": "Few stories are available for {name} right now. This page fills as more coverage is collected.",
    "hub_counts": "{t} trending · {e} events · {s} from local publishers · {f} feed-edition stories", "hub_all": "All countries", "hub_none": "No fresh stories yet",
    "strip_title": "Explore by country", "strip_multi": "Trending in several countries",
    "intel": "Story intelligence", "intel_note": "Built only from the sources collected for this digest. It adds no facts, quotes or analysis of its own.",
    "intel_reach": "Cross-border reach", "intel_reach_multi": "Publishers in {n} countries covered this story: {names}.",
    "intel_reach_single": "Coverage collected so far comes from publishers in {names} only; there is no cross-border signal yet.",
    "intel_reach_unknown": "The countries of the reporting publishers could not be determined.",
    "intel_agree": "Details reported by more than one publisher", "intel_agree_none": "No specific figure or name is shared by two or more of the collected sources.",
    "intel_single": "Figures reported by one publisher only", "intel_single_note": "Treat these as unconfirmed until another source reports them.",
    "intel_hedged": "Cautious wording in the sources", "intel_hedged_text": "{names} used cautious wording (such as reportedly, allegedly or expected), so parts of this story may not be settled.",
    "intel_next": "What the sources say happens next", "intel_next_none": "The collected sources do not state a next step.",
    "intel_matter": "Why it may matter", "intel_matter_text": "The collected sources do not explain wider impact and this digest does not speculate. Follow the original reports for analysis.",
})
T["hi"].update({
    "countries": "देश",
    "countries_title": "देश के अनुसार समाचार और ट्रेंड: भारत, अमेरिका, ब्रिटेन, कनाडा, ऑस्ट्रेलिया, यूएई",
    "countries_h1": "देश के अनुसार समाचार और ट्रेंड",
    "countries_lead": "ख़बरों को चार अलग संकेतों से रखा जाता है: कहाँ ट्रेंड हो रही हैं, घटना कहाँ हुई, प्रकाशक कहाँ के हैं और किस देश-केंद्रित फ़ीड ने उन्हें जुटाया। ये संकेत एक-दूसरे के विकल्प नहीं हैं।",
    "geo_trending": "ट्रेंडिंग", "geo_event": "घटना का देश", "geo_source": "स्रोत का देश", "geo_edition": "फ़ीड संस्करण", "geo_edition_help": "यह उस देश को बताता है जिसके लिए फ़ीड कॉन्फ़िगर की गई है; यह घटना या प्रकाशक का देश नहीं बताता।",
    "geo_trending_help": "जहाँ ध्यान मापा जा सकता है: ख़बर उस देश के Google Trends फ़ीड में है, या वहाँ के कम से कम दो प्रकाशकों ने उसे रिपोर्ट किया।",
    "geo_event_help": "घटना कहाँ हुई, यह शीर्षक और सार में आए स्थान-नामों से अनुमानित है। यह ग़लत या अज्ञात हो सकता है।",
    "geo_source_help": "रिपोर्ट करने वाले प्रकाशक कहाँ के हैं। जिन प्रकाशकों का देश तय नहीं हो सका, उन्हें गिना नहीं जाता।",
    "geo_unknown": "तय नहीं", "geo_none": "अभी कोई मापने योग्य संकेत नहीं", "geo_inferred": "अनुमानित",
    "geo_panel": "यह ख़बर कहाँ की है", "geo_method": "देश के संकेत अलग रखे जाते हैं: ख़बर एक देश में ट्रेंड कर सकती है, दूसरे में घट सकती है, तीसरे देश के प्रकाशक उसे रिपोर्ट कर सकते हैं और चौथे देश के लिए बनी फ़ीड उसे जुटा सकती है।",
    "ev_trends": "{country} के Google Trends फ़ीड में दिखी", "ev_coverage": "{country} के {n} प्रकाशकों ने रिपोर्ट किया: {names}",
    "country_page_title": "{name} के समाचार और ट्रेंडिंग विषय: स्रोत-लिंक वाले डाइजेस्ट",
    "country_h1": "{name}: ट्रेंड और समाचार",
    "country_desc": "{name} से जुड़े स्रोत-लिंक वाले डाइजेस्ट: वहाँ क्या ट्रेंड कर रहा है, क्या हुआ और {name} के प्रकाशक क्या रिपोर्ट कर रहे हैं, हर मूल लेख के लिंक के साथ।",
    "country_lenses": "चार अलग संकेत: ट्रेंडिंग (जहाँ ध्यान मापा गया), घटना (जहाँ हुई), स्रोत (प्रकाशक कहाँ का है) और फ़ीड संस्करण (किस क्षेत्रीय फ़ीड ने ख़बर जुटाई)।",
    "sec_trending": "{name} में ट्रेंडिंग", "sec_event": "{name} में घटनाएँ", "sec_source": "{name} के प्रकाशकों की रिपोर्ट", "sec_edition": "{name} पर केंद्रित फ़ीड से जुटाई गई खबरें",
    "sec_empty": "इस समय कोई ख़बर नहीं।", "country_thin": "{name} के लिए अभी कम ख़बरें उपलब्ध हैं। अधिक कवरेज जुड़ने पर यह पन्ना भरेगा।",
    "hub_counts": "{t} ट्रेंडिंग · {e} घटनाएँ · {s} स्थानीय प्रकाशकों से · {f} देश-केंद्रित फ़ीड से", "hub_all": "सभी देश", "hub_none": "अभी कोई ताज़ा ख़बर नहीं",
    "strip_title": "देश के अनुसार देखें", "strip_multi": "कई देशों में ट्रेंडिंग",
    "intel": "ख़बर का विश्लेषण-सार", "intel_note": "यह केवल इस डाइजेस्ट के लिए एकत्र स्रोतों से बना है। इसमें अपने तथ्य, उद्धरण या विश्लेषण नहीं जोड़े गए।",
    "intel_reach": "सीमा-पार पहुँच", "intel_reach_multi": "{n} देशों के प्रकाशकों ने यह ख़बर कवर की: {names}।",
    "intel_reach_single": "अब तक एकत्र कवरेज केवल {names} के प्रकाशकों से है; अभी सीमा-पार संकेत नहीं है।",
    "intel_reach_unknown": "रिपोर्ट करने वाले प्रकाशकों के देश तय नहीं हो सके।",
    "intel_agree": "एक से अधिक प्रकाशकों द्वारा बताए गए विवरण", "intel_agree_none": "एकत्र स्रोतों में दो या अधिक में साझा कोई ख़ास आँकड़ा या नाम नहीं मिला।",
    "intel_single": "केवल एक प्रकाशक द्वारा बताए गए आँकड़े", "intel_single_note": "दूसरे स्रोत से पुष्टि होने तक इन्हें अपुष्ट मानें।",
    "intel_hedged": "स्रोतों में सतर्क भाषा", "intel_hedged_text": "{names} ने सतर्क भाषा (जैसे कथित, संभावना, बताया जा रहा) का इस्तेमाल किया, इसलिए ख़बर के कुछ हिस्से तय नहीं हो सकते।",
    "intel_next": "स्रोत आगे क्या होने की बात कहते हैं", "intel_next_none": "एकत्र स्रोतों में अगला कदम नहीं बताया गया।",
    "intel_matter": "यह क्यों मायने रख सकती है", "intel_matter_text": "एकत्र स्रोत व्यापक असर नहीं समझाते और यह डाइजेस्ट अटकल नहीं लगाता। विश्लेषण के लिए मूल रिपोर्टें पढ़ें।",
})


def _names(codes, lang):
    return ", ".join(geo.country_name(c, lang) for c in codes)


def geo_line(p, lang):
    """Compact, always-separated country labels for cards."""
    L, a = T[lang], geo.attribute(p)
    parts = []
    if a["trending_in"]:
        parts.append(f'<span class="geo-k">{esc(L["geo_trending"])}</span> {esc(_names(a["trending_in"], lang))}')
    event = _names(a["event_countries"], lang) if a["event_countries"] else L["geo_unknown"]
    parts.append(f'<span class="geo-k">{esc(L["geo_event"])}</span> {esc(event)}')
    if a["source_countries"]:
        parts.append(f'<span class="geo-k">{esc(L["geo_source"])}</span> {esc(_names(a["source_countries"], lang))}')
    return '<p class="geo-line">' + ' <span aria-hidden="true">·</span> '.join(parts) + "</p>"


def attribution_panel(p, lang):
    L, a = T[lang], geo.attribute(p)
    ev_lines = []
    for e in a["trending_evidence"]:
        name = geo.country_name(e["country"], lang)
        if e["signal"] == "google_trends":
            ev_lines.append(esc(L["ev_trends"].format(country=name)))
        else:
            n = len([x for x in e["detail"].split(", ") if x])
            ev_lines.append(esc(L["ev_coverage"].format(n=n, country=name, names=e["detail"])))
    trending = (f'<dd><strong>{esc(_names(a["trending_in"], lang))}</strong><ul>' + "".join(f"<li>{x}</li>" for x in ev_lines) + "</ul></dd>"
                if a["trending_in"] else f'<dd>{esc(L["geo_none"])}</dd>')
    if a["event_countries"]:
        tag = "" if a["event_confidence"] == "high" else f' <span class="editorial-muted">({esc(L["geo_inferred"])})</span>'
        event = f'<dd><strong>{esc(_names(a["event_countries"], lang))}</strong>{tag}</dd>'
    else:
        event = f'<dd>{esc(L["geo_unknown"])}</dd>'
    if a["source_countries"]:
        items = "".join(f"<li>{esc(geo.country_name(c, lang))}: {esc(', '.join(n))}</li>" for c, n in a["source_countries"].items())
        source = f"<dd><ul>{items}</ul></dd>"
    else:
        source = f'<dd>{esc(L["geo_unknown"])}</dd>'
    return (f'<section class="geo-panel" aria-labelledby="geo-title"><h2 id="geo-title">{esc(L["geo_panel"])}</h2><dl>'
            f'<dt>{esc(L["geo_trending"])}</dt>{trending}<dd class="editorial-muted">{esc(L["geo_trending_help"])}</dd>'
            f'<dt>{esc(L["geo_event"])}</dt>{event}<dd class="editorial-muted">{esc(L["geo_event_help"])}</dd>'
            f'<dt>{esc(L["geo_source"])}</dt>{source}<dd class="editorial-muted">{esc(L["geo_source_help"])}</dd></dl>'
            f'<p class="editorial-muted">{esc(L["geo_method"])}</p></section>')


_NUM_RE = re.compile(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?%?(?![\w])")
_ENT_RE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b")
_HEDGE_RE = re.compile(r"\b(reportedly|allegedly|alleged|unconfirmed|claims?|claimed|likely|could|may|might|expected to|sources said|is believed|appears to)\b|कथित|संभावना|बताया जा रहा|माना जा रहा|आरोप", re.I)
_NEXT_RE = re.compile(r"\b(will|scheduled|expected to|set to|to be held|is due|due on|later this|next week|next month)\b|आगामी|अगले (?:सप्ताह|महीने)|होगा|होगी", re.I)


def story_intel_panel(p, lang, attributed):
    """Evidence-only story intelligence: cross-publisher agreement, single-source figures, hedging, stated next steps."""
    L, a = T[lang], geo.attribute(p)
    texts = {}
    for s in p.get("sources", []):
        pub = normalize_text(s.get("publisher", ""))
        if pub:
            texts[pub] = (texts.get(pub, "") + " " + s.get("title", "") + " " + attributed.get(pub.casefold(), "")).strip()
    pub_lower = {k.casefold() for k in texts}
    num_by_pub, ent_by_pub = {}, {}
    for pub, text in texts.items():
        nums = {n for n in _NUM_RE.findall(text) if not re.fullmatch(r"(?:19|20)\d\d", n) and len(n.replace(",", "").replace(".", "")) >= 2}
        num_by_pub[pub] = nums
        ents = {e for e in _ENT_RE.findall(text) if e.casefold() not in pub_lower and not e.startswith(("The ", "A ", "An "))} if lang == "en" else set()
        ent_by_pub[pub] = ents

    def shared(by_pub):
        counts = {}
        for pub, items in by_pub.items():
            for item in items:
                counts.setdefault(item, set()).add(pub)
        return counts
    nums, ents = shared(num_by_pub), shared(ent_by_pub)
    agree = sorted([k for k, v in {**nums, **ents}.items() if len(v) >= 2], key=lambda k: (-len({**nums, **ents}[k]), k))[:6]
    single_nums = sorted(((k, next(iter(v))) for k, v in nums.items() if len(v) == 1)) if len(texts) >= 2 else []
    agree_html = ("<ul>" + "".join(f"<li>{esc(k)} <span class=\"editorial-muted\">({len({**nums, **ents}[k])})</span></li>" for k in agree) + "</ul>"
                  if agree else f'<p class="editorial-muted">{esc(L["intel_agree_none"])}</p>')
    single_html = ""
    if single_nums:
        single_html = (f'<h3>{esc(L["intel_single"])}</h3><ul>' + "".join(f"<li>{esc(k)} — {esc(pub)}</li>" for k, pub in single_nums[:4])
                       + f'</ul><p class="editorial-muted">{esc(L["intel_single_note"])}</p>')
    hedged = [pub for pub, text in texts.items() if _HEDGE_RE.search(text)]
    hedged_html = (f'<h3>{esc(L["intel_hedged"])}</h3><p>{esc(L["intel_hedged_text"].format(names=", ".join(hedged[:4])))}</p>' if hedged else "")
    nxt = []
    for pub, snippet in attributed.items():
        for sentence in re.split(r"(?<=[.!?।])\s+", snippet or ""):
            if _NEXT_RE.search(sentence) and len(sentence) > 25:
                nxt.append((pub, sentence)); break
        if len(nxt) >= 2:
            break
    display = {normalize_text(s.get("publisher", "")).casefold(): normalize_text(s.get("publisher", "")) for s in p.get("sources", [])}
    next_html = ("<ul>" + "".join(f'<li><strong>{esc(display.get(pub, pub))}</strong>: {esc(_short_attributed_text(sent, max_words=24))}</li>' for pub, sent in nxt) + "</ul>"
                 if nxt else f'<p class="editorial-muted">{esc(L["intel_next_none"])}</p>')
    countries = list(a["source_countries"])
    if len(countries) >= 2:
        reach = L["intel_reach_multi"].format(n=len(countries), names=_names(countries, lang))
    elif countries:
        reach = L["intel_reach_single"].format(names=_names(countries, lang))
    else:
        reach = L["intel_reach_unknown"]
    return (f'<section class="story-intel" aria-labelledby="intel-title"><h2 id="intel-title">{esc(L["intel"])}</h2>'
            f'<p class="editorial-muted">{esc(L["intel_note"])}</p>'
            f'<h3>{esc(L["intel_reach"])}</h3><p>{esc(reach)}</p>'
            f'<h3>{esc(L["intel_agree"])}</h3>{agree_html}{single_html}{hedged_html}'
            f'<h3>{esc(L["intel_next"])}</h3>{next_html}'
            f'<h3>{esc(L["intel_matter"])}</h3><p class="editorial-muted">{esc(L["intel_matter_text"])}</p></section>')


def _country_membership(cfg, posts, lang, now):
    """{code: {'trending': [...], 'event': [...], 'source': [...], 'archive': [...]}} for one language."""
    cutoff = now - timedelta(hours=cfg.get("max_age_hours", 72))
    out = {c: {"trending": [], "event": [], "source": [], "edition": [], "archive": []} for c in geo.FOCUS}
    for p in sorted((q for q in posts if q["lang"] == lang), key=lambda q: q["published_at"], reverse=True):
        dt = parse_date(p["published_at"])
        if not dt:
            continue
        a = geo.attribute(p)
        fresh = cutoff <= dt <= now + timedelta(hours=1)
        if fresh and not (indexable(p, cfg) or reader_visible(p, cfg)):
            continue
        touched = set()
        for key, codes in (("trending", a["trending_in"]), ("event", a["event_countries"]), ("source", list(a["source_countries"]))):
            for code in codes:
                if code in out:
                    touched.add(code)
                    if fresh:
                        out[code][key].append(p)
        # Feed edition is the configured regional feed, not event or publisher country.
        edition = str(p.get("feed_country") or "").upper()
        if edition in out:
            touched.add(edition)
            if fresh:
                out[edition]["edition"].append(p)
        if not fresh:
            for code in touched:
                out[code]["archive"].append(p)
    return out


def country_pages(cfg, posts, now=None) -> dict:
    """Hub plus one page per focus country and language. Thin pages are noindex and left out of the sitemap."""
    now, base, files = now or datetime.now(timezone.utc), cfg["site_url"], {}
    min_items = cfg.get("country_page_min_items", 4)
    for lang in LANGS:
        L = T[lang]
        members = _country_membership(cfg, posts, lang, now)
        hub_cards, indexable_pages = [], 0
        for code in geo.FOCUS:
            info, name, slug = members[code], geo.country_name(code, lang), geo.COUNTRIES[code]["slug"]
            path = f"{lang}/country/{slug}.html"
            distinct = {p["id"] for key in ("trending", "event", "source", "edition", "archive") for p in info[key]}
            fresh_ids = {p["id"] for key in ("trending", "event", "source", "edition") for p in info[key]}
            indexable_ids = {p["id"] for key in ("trending", "event", "source", "edition", "archive")
                             for p in info[key] if indexable(p, cfg)}
            indexable_fresh_ids = {p["id"] for key in ("trending", "event", "source", "edition")
                                   for p in info[key] if indexable(p, cfg)}
            # Reader-visible briefs contribute to coverage counts and page content,
            # but only search-ready stories can make a country landing page indexable.
            thin = len(indexable_ids) < min_items or len(indexable_fresh_ids) < 2
            indexable_pages += 0 if thin else 1

            def section(key, title_key):
                items = info[key][:8]
                inner = ('<div class="grid">' + "".join(card(p, "../../", True) for p in items) + "</div>") if items else f'<p class="empty">{esc(L["sec_empty"])}</p>'
                return f'<section aria-labelledby="sec-{key}"><h2 id="sec-{key}">{esc(L[title_key].format(name=name))}</h2>{inner}</section>'
            archive = ""
            if info["archive"]:
                archive = (f'<section aria-labelledby="sec-archive"><h2 id="sec-archive">{esc(L["archive"])}</h2><ul class="archive-list">'
                           + "".join(f'<li><a href="../../{esc(p["url"])}">{esc(p["title"])}</a> <time datetime="{esc(p["published_at"])}">{ist_date(p["published_at"])}</time></li>'
                                     for p in info["archive"][:24]) + "</ul></section>")
            notice = f'<p class="notice">{esc(L["country_thin"].format(name=name))}</p>' if thin else ""
            body = (f'<article class="country-page"><nav aria-label="breadcrumb"><a href="../countries.html">{esc(L["hub_all"])}</a></nav>'
                    f'<h1>{esc(L["country_h1"].format(name=name))}</h1><p>{esc(L["country_lenses"])}</p>{notice}'
                    f'{section("trending", "sec_trending")}{section("event", "sec_event")}{section("source", "sec_source")}{section("edition", "sec_edition")}{archive}</article>')
            title = L["country_page_title"].format(name=name)
            desc = trim_text(L["country_desc"].format(name=name), 158)
            listed = (info["trending"] + info["event"] + info["source"] + info["edition"])[:10]
            graph = [org_node(cfg), website_node(cfg),
                     {"@type": "CollectionPage", "name": title, "url": f"{base}/{canon_path(path)}", "inLanguage": "hi-IN" if lang == "hi" else "en-IN",
                      "isPartOf": {"@id": f"{base}/#website"},
                      "mainEntity": {"@type": "ItemList", "numberOfItems": len(listed),
                                     "itemListElement": [{"@type": "ListItem", "position": i, "url": f"{base}/{p['url']}"} for i, p in enumerate(listed, 1)]}},
                     {"@type": "BreadcrumbList", "itemListElement": [
                         {"@type": "ListItem", "position": 1, "name": L["home"], "item": f"{base}/{lang}/"},
                         {"@type": "ListItem", "position": 2, "name": L["countries_h1"], "item": f"{base}/{canon_path(lang + '/countries.html')}"},
                         {"@type": "ListItem", "position": 3, "name": name, "item": f"{base}/{canon_path(path)}"}]}]
            files[path] = page(cfg, lang, path, title, desc, body, [(l, f"{l}/country/{slug}.html") for l in LANGS],
                               jsonld={"@context": "https://schema.org", "@graph": graph}, noindex=thin, active="countries")
            top = (info["trending"] or info["event"] or info["source"] or info["edition"] or [None])[0]
            counts = L["hub_counts"].format(t=len(info["trending"]), e=len(info["event"]), s=len(info["source"]), f=len(info["edition"])) if top else L["hub_none"]
            lead = f'<p class="country-story"><a href="../{esc(top["url"])}">{esc(top["title"])}</a></p>' if top else ""
            flags = {"IN": "🇮🇳", "US": "🇺🇸", "GB": "🇬🇧", "CA": "🇨🇦", "AU": "🇦🇺", "AE": "🇦🇪"}
            hub_cards.append(
                f'<article class="card country-card"><div class="country-card-top">'
                f'<span class="country-flag" aria-hidden="true">{flags.get(code, "🌍")}</span>'
                f'<span class="country-card-arrow" aria-hidden="true">↗</span></div>'
                f'<h3><a href="country/{slug}.html">{esc(name)}</a></h3>'
                f'<p class="src">{esc(counts)}</p>{lead}</article>')
        hub_path = f"{lang}/countries.html"
        kicker = "दुनिया की खबरें • देश के नज़रिए से" if lang == "hi" else "GLOBAL NEWS • COUNTRY BY COUNTRY"
        guide_title = "कवरेज संकेतों को समझें" if lang == "hi" else "How to read country coverage"
        directory_title = "देश चुनें" if lang == "hi" else "Explore countries"
        directory_note = "ताज़ा कवरेज और देश-वार खबरें देखें।" if lang == "hi" else "Browse the latest coverage and stories by country."
        hub_body = (
            f'<article class="country-page country-hub">'
            f'<header class="country-hub-hero"><p class="country-hub-kicker">{esc(kicker)}</p>'
            f'<h1>{esc(L["countries_h1"])}</h1><p>{esc(L["countries_lead"])}</p></header>'
            f'<section class="geo-guide" aria-labelledby="geo-guide-title">'
            f'<div class="geo-guide-heading"><h2 id="geo-guide-title">{esc(guide_title)}</h2></div>'
            f'<dl class="geo-defs"><dt>{esc(L["geo_trending"])}</dt><dd>{esc(L["geo_trending_help"])}</dd>'
            f'<dt>{esc(L["geo_event"])}</dt><dd>{esc(L["geo_event_help"])}</dd>'
            f'<dt>{esc(L["geo_source"])}</dt><dd>{esc(L["geo_source_help"])}</dd>'
            f'<dt>{esc(L["geo_edition"])}</dt><dd>{esc(L["geo_edition_help"])}</dd></dl></section>'
            f'<section class="country-directory" aria-labelledby="country-directory-title">'
            f'<div class="country-directory-heading"><h2 id="country-directory-title">{esc(directory_title)}</h2>'
            f'<p>{esc(directory_note)}</p></div><div class="grid country-grid">{"".join(hub_cards)}</div></section></article>')
        hub_desc = trim_text(L["countries_lead"], 158)
        files[hub_path] = page(cfg, lang, hub_path, L["countries_title"], hub_desc, hub_body, [(l, f"{l}/countries.html") for l in LANGS],
                               jsonld={"@context": "https://schema.org", "@graph": [org_node(cfg), website_node(cfg), {
                                   "@type": "CollectionPage", "name": L["countries_title"], "url": f"{base}/{canon_path(hub_path)}",
                                   "inLanguage": "hi-IN" if lang == "hi" else "en-IN", "isPartOf": {"@id": f"{base}/#website"}}]},
                               noindex=indexable_pages == 0, active="countries")
    return files


def home_country_strip(cfg, lang, posts, up, now):
    """'Explore by country' chips plus stories trending in several countries; added to the existing homepage."""
    L, members = T[lang], _country_membership(cfg, posts, lang, now)
    chips = ""
    for code in geo.FOCUS:
        info = members[code]
        n = len({p["id"] for key in ("trending", "event", "source") for p in info[key]})
        chips += (f'<a class="country-chip" href="{up}{lang}/country/{geo.COUNTRIES[code]["slug"]}.html">'
                  f'<strong>{esc(geo.country_name(code, lang))}</strong><span>{n}</span></a>')
    chips += f'<a class="country-chip country-chip-all" href="{up}{lang}/countries.html"><strong>{esc(L["hub_all"])}</strong></a>'
    chips += f'<a class="country-chip country-chip-all" href="{up}{lang}/trends.html"><strong>{esc(L["tr_link"])}</strong></a>'
    strip = f'<section class="country-strip" aria-labelledby="country-strip-title"><h2 id="country-strip-title">{esc(L["strip_title"])}</h2><div class="country-chips">{chips}</div></section>'
    multi, seen = [], set()
    for code in geo.FOCUS:
        for p in members[code]["trending"]:
            if p["id"] not in seen and len(geo.attribute(p)["trending_in"]) >= 2:
                seen.add(p["id"]); multi.append(p)
    multi = sorted(multi, key=lambda p: (-len(geo.attribute(p)["trending_in"]), p["published_at"]), reverse=False)[:3]
    multi_html = ""
    if multi:
        multi_html = (f'<section aria-labelledby="multi-trend"><h2 id="multi-trend">{esc(L["strip_multi"])}</h2><div class="grid">'
                      + "".join(card(p, up, True) for p in multi) + "</div></section>")
    return strip, multi_html


# ---------------------------------------------------------------- trend intelligence (real data only)
T["en"].update({
    "trends": "Trend intelligence",
    "trends_title": "Trend Intelligence: What Is Rising, Steady or Fading Across India, USA, UK, Canada, Australia and UAE",
    "trends_h1": "Trend intelligence",
    "trends_desc": "Week-over-week movement of the stories TrendPulse has published, by country, category and recurring topic, computed from real publication data.",
    "trends_method": "Computed from the {n} stories TrendPulse published between {start} and {end}. It measures coverage that passed our quality checks, not search volume or total news output. Windows compare the last 7 days with the 7 days before.",
    "trends_sparse": "Not enough data yet: fewer than {n} stories fall in these windows, so no trend states are shown.",
    "trends_stale": "Coverage is stale: the latest qualifying story was published on {date}, more than 48 hours ago. Treat these movements as historical coverage, not a live trend snapshot.",
    "tr_country": "Country comparison", "tr_category": "Category momentum", "tr_topics": "Recurring and emerging topics",
    "tr_cols_country": "Country", "tr_cols_cat": "Category", "tr_cols_topic": "Topic", "tr_cur": "Last 7 days", "tr_prev": "Previous 7 days",
    "tr_state": "Trend", "tr_trending": "Trending in", "tr_event": "Events", "tr_source": "Local publishers",
    "tr_first": "First seen", "tr_last": "Last seen", "tr_total": "Stories", "tr_where": "Trending in",
    "st_emerging": "Emerging", "st_rising": "Rising", "st_declining": "Declining", "st_steady": "Steady", "st_insufficient": "Not enough data", "st_recurring": "Recurring",
    "tr_topics_none": "No topic has appeared in more than one published story in the last 14 days, so none is shown as recurring.",
    "tr_rule": "How states are decided: Emerging = none in the previous window and at least 3 now; otherwise fewer than 4 stories across both windows = not enough data; Rising = at least 1.5 times the previous window and 2 or more stories higher; Declining = the reverse.",
    "tr_link": "Trend intelligence",
})
T["hi"].update({
    "trends": "ट्रेंड विश्लेषण",
    "trends_title": "ट्रेंड विश्लेषण: भारत, अमेरिका, ब्रिटेन, कनाडा, ऑस्ट्रेलिया और यूएई में क्या बढ़ रहा है, स्थिर है या घट रहा है",
    "trends_h1": "ट्रेंड विश्लेषण",
    "trends_desc": "TrendPulse द्वारा प्रकाशित ख़बरों का साप्ताहिक बदलाव, देश, श्रेणी और बार-बार आने वाले विषय के अनुसार, वास्तविक प्रकाशन-डेटा से।",
    "trends_method": "यह {start} से {end} के बीच TrendPulse द्वारा प्रकाशित {n} ख़बरों से निकाला गया है। यह हमारी गुणवत्ता-जाँच पास कर चुकी कवरेज को मापता है, खोज की मात्रा या कुल समाचार को नहीं। पिछले 7 दिनों की तुलना उससे पहले के 7 दिनों से की गई है।",
    "trends_sparse": "अभी पर्याप्त डेटा नहीं: इन अवधियों में {n} से कम ख़बरें हैं, इसलिए कोई ट्रेंड स्थिति नहीं दिखाई गई।",
    "trends_stale": "कवरेज पुरानी है: आख़िरी योग्य ख़बर {date} को प्रकाशित हुई थी, यानी 48 घंटे से अधिक पहले। इन बदलावों को लाइव ट्रेंड नहीं, ऐतिहासिक कवरेज समझें।",
    "tr_country": "देशों की तुलना", "tr_category": "श्रेणी के अनुसार गति", "tr_topics": "बार-बार आने वाले और उभरते विषय",
    "tr_cols_country": "देश", "tr_cols_cat": "श्रेणी", "tr_cols_topic": "विषय", "tr_cur": "पिछले 7 दिन", "tr_prev": "उससे पहले के 7 दिन",
    "tr_state": "रुझान", "tr_trending": "ट्रेंडिंग", "tr_event": "घटनाएँ", "tr_source": "स्थानीय प्रकाशक",
    "tr_first": "पहली बार", "tr_last": "आख़िरी बार", "tr_total": "ख़बरें", "tr_where": "ट्रेंडिंग देश",
    "st_emerging": "उभरता", "st_rising": "बढ़ता", "st_declining": "घटता", "st_steady": "स्थिर", "st_insufficient": "पर्याप्त डेटा नहीं", "st_recurring": "बार-बार",
    "tr_topics_none": "पिछले 14 दिनों में कोई विषय एक से अधिक प्रकाशित ख़बर में नहीं आया, इसलिए कोई बार-बार आने वाला विषय नहीं दिखाया गया।",
    "tr_rule": "स्थिति कैसे तय होती है: उभरता = पिछली अवधि में शून्य और अब कम से कम 3; अन्यथा दोनों अवधियों में 4 से कम ख़बरें = पर्याप्त डेटा नहीं; बढ़ता = पिछली अवधि का कम से कम 1.5 गुना और 2 या अधिक ख़बरें ज़्यादा; घटता = इसका उलटा।",
    "tr_link": "ट्रेंड विश्लेषण",
})
TREND_MIN_STORIES = 10


def trend_state(cur: int, prev: int) -> str:
    if prev == 0 and cur >= 3:
        return "emerging"
    if cur + prev < 4:
        return "insufficient"
    if cur >= 1.5 * prev and cur - prev >= 2:
        return "rising"
    if prev >= 1.5 * cur and prev - cur >= 2:
        return "declining"
    return "steady"


def trend_intel(cfg, posts, lang, now) -> dict:
    """Week-over-week coverage movement by country, category and keyword, from real publication timestamps."""
    cur_start, prev_start = now - timedelta(days=7), now - timedelta(days=14)
    rows = []
    for p in posts:
        if p["lang"] != lang or not (indexable(p, cfg) or reader_visible(p, cfg)):
            continue
        dt = parse_date(p["published_at"])
        if dt and prev_start < dt <= now + timedelta(hours=1):
            rows.append((p, dt, dt > cur_start))
    country = {c: {"cur": 0, "prev": 0, "trending": 0, "event": 0, "source": 0} for c in geo.FOCUS}
    category, topics = {}, {}
    for p, dt, is_cur in rows:
        a = geo.attribute(p)
        touched = {}
        for dim, codes in (("trending", a["trending_in"]), ("event", a["event_countries"]), ("source", list(a["source_countries"]))):
            for code in codes:
                if code in country:
                    touched[code] = True
                    if is_cur:
                        country[code][dim] += 1
        for code in touched:
            country[code]["cur" if is_cur else "prev"] += 1
        cat = p.get("category", "trending")
        if cat == "trending":
            cat = infer_trending_category(p)
        bucket = category.setdefault(cat, {"cur": 0, "prev": 0})
        bucket["cur" if is_cur else "prev"] += 1
        kw = normalize_text(p.get("keyword") or "").casefold()
        if kw:
            t = topics.setdefault(kw, {"label": normalize_text(p["keyword"]), "cur": 0, "prev": 0, "first": dt, "last": dt, "countries": [], "latest": p})
            t["cur" if is_cur else "prev"] += 1
            t["first"], t["last"] = min(t["first"], dt), max(t["last"], dt)
            if dt >= t["last"]:
                t["latest"] = p
            for code in a["trending_in"]:
                if code not in t["countries"]:
                    t["countries"].append(code)
    for c in country.values():
        c["state"] = trend_state(c["cur"], c["prev"])
    for c in category.values():
        c["state"] = trend_state(c["cur"], c["prev"])
    topic_rows = []
    for t in topics.values():
        total = t["cur"] + t["prev"]
        if total < 2:
            continue
        state = trend_state(t["cur"], t["prev"])
        if state in ("insufficient", "steady"):
            state = "emerging" if t["prev"] == 0 and t["cur"] >= 2 else "recurring"
        t["state"], t["total"] = state, total
        topic_rows.append(t)
    topic_rows.sort(key=lambda t: (-t["total"], -t["last"].timestamp()))
    dates = [dt for _p, dt, _c in rows]
    return {"stories": len(rows), "start": min(dates) if dates else None, "end": max(dates) if dates else None,
            "country": country, "category": category, "topics": topic_rows[:15]}


def trend_pages(cfg, posts, now=None) -> dict:
    now, base, files = now or datetime.now(timezone.utc), cfg["site_url"], {}
    for lang in LANGS:
        L, path = T[lang], f"{lang}/trends.html"
        data = trend_intel(cfg, posts, lang, now)
        sparse = data["stories"] < TREND_MIN_STORIES
        stale = bool(data["end"] and now - data["end"] > timedelta(hours=48))
        stale_notice = (
            f'<p class="notice">{esc(L["trends_stale"].format(date=ist_date(data["end"].isoformat())))}</p>'
            if stale else ""
        )
        state = lambda key: f'<span class="trend-state trend-{key}">{esc(L["st_" + key])}</span>'
        if sparse:
            inner = stale_notice + f'<p class="notice">{esc(L["trends_sparse"].format(n=TREND_MIN_STORIES))}' + '</p>'
        else:
            method = L["trends_method"].format(n=data["stories"], start=ist_date(data["start"].isoformat()), end=ist_date(data["end"].isoformat()))
            crows = "".join(
                f'<tr><th scope="row"><a href="country/{geo.COUNTRIES[c]["slug"]}.html">{esc(geo.country_name(c, lang))}</a></th><td>{v["cur"]}</td><td>{v["prev"]}</td>'
                f'<td>{v["trending"]} / {v["event"]} / {v["source"]}</td><td>{state(v["state"])}</td></tr>' for c, v in data["country"].items())
            catrows = "".join(
                f'<tr><th scope="row">{esc(cat_label(c, lang))}</th><td>{v["cur"]}</td><td>{v["prev"]}</td><td>{state(v["state"])}</td></tr>'
                for c, v in sorted(data["category"].items(), key=lambda kv: -(kv[1]["cur"] + kv[1]["prev"])))
            if data["topics"]:
                trows = "".join(
                    f'<tr><th scope="row"><a href="{esc(t["latest"]["url"].split("/", 1)[1])}">{esc(t["label"])}</a></th><td>{t["total"]}</td>'
                    f'<td>{ist_date(t["first"].isoformat())}</td><td>{ist_date(t["last"].isoformat())}</td>'
                    f'<td>{esc(_names(t["countries"], lang)) or "—"}</td><td>{state(t["state"])}</td></tr>' for t in data["topics"])
                topics_html = (f'<div class="table-wrap" style="overflow-x:auto"><table><thead><tr><th scope="col">{esc(L["tr_cols_topic"])}</th><th scope="col">{esc(L["tr_total"])}</th>'
                               f'<th scope="col">{esc(L["tr_first"])}</th><th scope="col">{esc(L["tr_last"])}</th><th scope="col">{esc(L["tr_where"])}</th><th scope="col">{esc(L["tr_state"])}</th></tr></thead><tbody>{trows}</tbody></table></div>')
            else:
                topics_html = f'<p class="editorial-muted">{esc(L["tr_topics_none"])}</p>'
            inner = (stale_notice + f'<p>{esc(method)}</p><p class="editorial-muted">{esc(L["tr_rule"])}</p>'
                     f'<h2>{esc(L["tr_country"])}</h2><div class="table-wrap" style="overflow-x:auto"><table><thead><tr><th scope="col">{esc(L["tr_cols_country"])}</th>'
                     f'<th scope="col">{esc(L["tr_cur"])}</th><th scope="col">{esc(L["tr_prev"])}</th>'
                     f'<th scope="col">{esc(L["tr_trending"])} / {esc(L["tr_event"])} / {esc(L["tr_source"])}</th><th scope="col">{esc(L["tr_state"])}</th></tr></thead><tbody>{crows}</tbody></table></div>'
                     f'<h2>{esc(L["tr_category"])}</h2><div class="table-wrap" style="overflow-x:auto"><table><thead><tr><th scope="col">{esc(L["tr_cols_cat"])}</th>'
                     f'<th scope="col">{esc(L["tr_cur"])}</th><th scope="col">{esc(L["tr_prev"])}</th><th scope="col">{esc(L["tr_state"])}</th></tr></thead><tbody>{catrows}</tbody></table></div>'
                     f'<h2>{esc(L["tr_topics"])}</h2>{topics_html}')
        body = f'<article class="country-page"><h1>{esc(L["trends_h1"])}</h1>{inner}</article>'
        graph = [org_node(cfg), website_node(cfg), {"@type": "WebPage", "name": L["trends_title"], "url": f"{base}/{canon_path(path)}",
                 "inLanguage": "hi-IN" if lang == "hi" else "en-IN", "isPartOf": {"@id": f"{base}/#website"}}]
        files[path] = page(cfg, lang, path, L["trends_title"], trim_text(L["trends_desc"], 158), body, [(l, f"{l}/trends.html") for l in LANGS],
                           jsonld={"@context": "https://schema.org", "@graph": graph}, noindex=sparse, active="countries")
    return files


# ---------------------------------------------------------------- crawlable category archives (internal-link paths)
T["en"].update({
    "cat_title": "{cat} News: Latest Source-Linked Digests",
    "cat_h1": "{cat}: latest digests",
    "cat_desc": "{n} source-linked {cat} digests from {start} to {end}, each with links to the original reports.",
    "cat_page": "Page {n}", "cat_pages_nav": "Pages", "cat_prev": "Previous", "cat_next": "Next",
    "cat_thin": "There are few stories in this category so far. It fills as more coverage is collected.",
})
T["hi"].update({
    "cat_title": "{cat} समाचार: ताज़ा स्रोत-लिंक डाइजेस्ट",
    "cat_h1": "{cat}: ताज़ा डाइजेस्ट",
    "cat_desc": "{start} से {end} तक {cat} के {n} स्रोत-लिंक डाइजेस्ट, हर मूल रिपोर्ट के लिंक के साथ।",
    "cat_page": "पृष्ठ {n}", "cat_pages_nav": "पृष्ठ", "cat_prev": "पिछला", "cat_next": "अगला",
    "cat_thin": "इस श्रेणी में अभी कम ख़बरें हैं। अधिक कवरेज जुड़ने पर यह भरेगा।",
})


def category_path(lang: str, cat: str, n: int = 1) -> str:
    return f"{lang}/category/{cat}.html" if n == 1 else f"{lang}/category/{cat}-{n}.html"


def category_groups(cfg, posts) -> dict:
    """{(lang, category): [posts newest first]} for stories that are allowed into the index."""
    groups = {}
    for p in sorted(posts, key=lambda q: q["published_at"], reverse=True):
        if not indexable(p, cfg):
            continue
        cat = editorial_category_post(p)["category"]
        if cat in CATEGORIES:
            groups.setdefault((p["lang"], cat), []).append(p)
    return groups


def _pagination(lang, cat, current, total):
    L = T[lang]
    if total <= 1:
        return ""
    # Link every archive page so crawlers can discover older stories directly.
    parts = []
    for n in range(1, total + 1):
        name = category_path(lang, cat, n).rsplit("/", 1)[1]
        if n == current:
            parts.append(f'<span class="page-current" aria-current="page">{n}</span>')
        else:
            parts.append(f'<a href="{name}" aria-label="{esc(L["cat_page"].format(n=n))}">{n}</a>')
    prev_link = (f'<a rel="prev" href="{category_path(lang, cat, current - 1).rsplit("/", 1)[1]}">{esc(L["cat_prev"])}</a>' if current > 1 else "")
    next_link = (f'<a rel="next" href="{category_path(lang, cat, current + 1).rsplit("/", 1)[1]}">{esc(L["cat_next"])}</a>' if current < total else "")
    return f'<nav class="pagination" aria-label="{esc(L["cat_pages_nav"])}">{prev_link}{"".join(parts)}{next_link}</nav>'


def category_pages(cfg, posts, now=None):
    """Paginated category archives. They give every indexable story at least one crawlable inbound link.

    A category with fewer than category_page_min_items stories is still generated as a crawl path but is noindex and
    stays out of the sitemap, so the thin-content protections are unchanged. Returns (files, index, sitemap_rows).
    """
    base, files, index, sitemap_rows = cfg["site_url"], {}, {}, []
    size, min_items = max(5, int(cfg.get("category_page_size", 40))), int(cfg.get("category_page_min_items", 5))
    for (lang, cat), items in sorted(category_groups(cfg, posts).items()):
        L, label = T[lang], cat_label(cat, lang)
        chunks = [items[i:i + size] for i in range(0, len(items), size)]
        thin = len(items) < min_items
        start_day, end_day = ist_date(items[-1]["published_at"]), ist_date(items[0]["published_at"])
        index[(lang, cat)] = {"pages": len(chunks), "indexable": not thin, "count": len(items), "lastmod": end_day}
        for n, chunk in enumerate(chunks, 1):
            path = category_path(lang, cat, n)
            suffix = f" — {L['cat_page'].format(n=n)}" if n > 1 else ""
            title = L["cat_title"].format(cat=label) + suffix
            desc = trim_text(L["cat_desc"].format(n=len(items), cat=label, start=start_day, end=end_day) + suffix, 158)
            notice = f'<p class="notice">{esc(L["cat_thin"])}</p>' if thin else ""
            body = (f'<article class="country-page"><nav aria-label="breadcrumb"><a href="../index.html">{esc(L["home"])}</a> '
                    f'<span aria-hidden="true">›</span> {esc(label)}</nav><h1>{esc(L["cat_h1"].format(cat=label))}{esc(suffix)}</h1>{notice}'
                    f'<div class="grid">{"".join(card(p, "../../", True) for p in chunk)}</div>{_pagination(lang, cat, n, len(chunks))}</article>')
            graph = [org_node(cfg), website_node(cfg),
                     {"@type": "CollectionPage", "name": title, "url": f"{base}/{canon_path(path)}", "inLanguage": "hi-IN" if lang == "hi" else "en-IN",
                      "isPartOf": {"@id": f"{base}/#website"},
                      "mainEntity": {"@type": "ItemList", "numberOfItems": len(chunk),
                                     "itemListElement": [{"@type": "ListItem", "position": i, "url": f"{base}/{p['url']}"} for i, p in enumerate(chunk, 1)]}},
                     {"@type": "BreadcrumbList", "itemListElement": [
                         {"@type": "ListItem", "position": 1, "name": L["home"], "item": f"{base}/{lang}/"},
                         {"@type": "ListItem", "position": 2, "name": label, "item": f"{base}/{canon_path(path)}"}]}]
            files[path] = page(cfg, lang, path, title, desc, body, jsonld={"@context": "https://schema.org", "@graph": graph},
                               noindex=thin, active="english" if lang == "en" else "hindi")
            if not thin:
                sitemap_rows.append((path, end_day))
    return files, index, sitemap_rows


def card(p, up, compact=False, priority=False):
    L = T[p["lang"]]
    category = p.get("category", "trending")
    cat = cat_label(category, p["lang"])
    names = ", ".join(dict.fromkeys(s["publisher"] for s in p["sources"]))
    # Search across the reporting publishers too, not only the digest text.
    text = f"{p['title']} {tidy(p['summary'])} {cat} {names}".casefold()
    image_path = p.get("image_path", "")
    if re.fullmatch(r"assets/news-images/[a-f0-9]{20}\.(?:jpg|png|webp|gif|svg)", image_path):
        visual = f'<img class="card-image" src="{esc(up + image_path)}" alt="{esc(p["title"])}" width="640" height="360" loading="{"eager" if priority else "lazy"}" decoding="async"{" fetchpriority=\"high\"" if priority else ""} data-fallback-category="{esc(category)}" data-fallback-label="{esc(cat)}">'
    else:
        visual = f'<div class="card-image card-image-fallback cat-{esc(category)}" aria-hidden="true"><span>{esc(cat)}</span></div>'
    translation_badge = (' <span class="badge badge-translation">हिंदी संस्करण</span>'
                          if is_machine_translated(p) else "")
    # Archive pages remain browsable when full story context is unavailable.
    # Make that limitation visible on the card instead of implying the teaser
    # is a complete summary. Prefer whichever stored detail field is richer.
    detail_candidates = [tidy(p.get("source_summary", "")), tidy(p.get("article_body", ""))]
    detail_text = max(detail_candidates, key=lambda value: len(value.split()))
    detail_badge = (' <span class="badge badge-detail">कम विवरण</span>' if p["lang"] == "hi"
                    else ' <span class="badge badge-detail">Limited detail</span>') if len(detail_text.split()) < 60 else ""
    return (f'<article class="card{" compact" if compact else ""}" lang="{p["lang"]}" data-cat="{esc(category)}" data-text="{esc(text)}">'
            f'<a class="card-visual" href="{esc(up + p["url"])}" tabindex="-1" aria-hidden="true">{visual}</a>'
            f'<p class="meta"><span class="badge badge-{esc(category)}">{esc(cat)}</span>{translation_badge}{detail_badge} <time datetime="{esc(p["published_at"])}">{ist_date(p["published_at"])}</time></p>'
            f'<h3><a href="{esc(up + p["url"])}">{esc(p["title"])}</a></h3>'
            f'<p>{esc(tidy(p["summary"]))}</p><p class="src">{esc(L["sources"])}: {esc(names)}</p>{geo_line(p, p["lang"])}'
            f'<a class="more" href="{esc(up + p["url"])}">{esc(L["read_more"])}<span class="sr"> — {esc(p["title"])}</span></a></article>')



def trend_topic_relevant(post) -> bool:
    """Hide trend cards whose headline does not support the displayed search phrase."""
    keyword = normalize_text(post.get("keyword", "")).casefold()
    headline = tokens(post.get("title", ""))
    if not keyword or not headline:
        return False
    raw = tokens(keyword)
    if "lottery" in raw or "sambad" in raw:
        return "lottery" in headline or "sambad" in headline
    aliases = {
        "ban": "bangladesh", "zim": "zimbabwe", "nz": "zealand",
        "aus": "australia", "ind": "india", "wi": "west",
    }
    stop = {"vs", "v", "the", "in", "and", "to", "of", "for", "a", "an", "team", "match", "live"}
    expanded = set()
    for token in raw:
        if token in stop:
            continue
        expanded.update(tokens(token))
        expanded.update(tokens(aliases.get(token, token)))
    overlap = len(expanded & headline)
    # Require two matching entities for longer multi-part queries (e.g. team vs team),
    # so a single generic word like "Delhi" cannot make an unrelated story look relevant.
    required = 2 if len(expanded) >= 3 else 1
    return overlap >= required


def trend_topic_card(p, up, lang, posts=()):
    """Render a localized Google Trends card while preserving official names."""
    keyword = normalize_text(p.get("keyword", ""))
    if not keyword:
        return ""
    display_keyword = keyword
    display_title = normalize_text(p.get("title", ""))
    card_lang = "en"
    if lang == "hi":
        # Common search phrases and current high-traffic headlines use reviewed
        # Hindi wording; the local Argos model remains the fallback for new topics.
        keyword_hi = {
            "oman vs nepal": "ओमान बनाम नेपाल",
            "inter kashi vs odisha": "इंटर काशी बनाम ओडिशा",
            "ban vs zim": "बांग्लादेश बनाम ज़िम्बाब्वे",
            "everton vs chelsea": "एवर्टन बनाम चेल्सी",
        }
        title_hi = {
            "inter kashi vs odisha fc, northeast united vs kerala blasters in isl; preliminary rounds in asian para games: indian sports live, october 17":
                "आईएसएल में इंटर काशी और ओडिशा एफसी, नॉर्थईस्ट यूनाइटेड और केरल ब्लास्टर्स के मुकाबले; एशियन पैरा गेम्स के प्रारंभिक दौर की अपडेट।",
            "zimbabwe look to extend recent dominance over bangladesh":
                "ज़िम्बाब्वे की कोशिश होगी कि वह बांग्लादेश के खिलाफ हालिया बढ़त बरकरार रखे।",
            "everton vs chelsea live! premier league match updates, news and score":
                "एवर्टन और चेल्सी के बीच प्रीमियर लीग मुकाबले की लाइव अपडेट, खबरें और स्कोर।",
            "australia wary of new-look new zealand ahead of t20i series":
                "टी20 अंतरराष्ट्रीय सीरीज़ से पहले ऑस्ट्रेलिया की नज़र न्यूज़ीलैंड की नई टीम पर है।",
            "pakistan, sri lanka look to find the right mix as world cup countdown begins":
                "विश्व कप की उलटी गिनती शुरू होने के साथ पाकिस्तान और श्रीलंका सही संयोजन तलाश रहे हैं।",
            "míchel makes major changes to ajax's line-up in groningen":
                "ग्रोनिंगन में मुकाबले के लिए मिचेल ने अजाक्स की टीम में बड़े बदलाव किए।",
            "juventus squad: boga returns":
                "जुवेंटस की टीम में बोगा की वापसी हुई है।",
        }
        display_keyword = keyword_hi.get(keyword.casefold(), translate_to_hindi(keyword))
        translated_title = title_hi.get(display_title.casefold(), translate_to_hindi(display_title))
        # Never silently present an English-only headline as Hindi when the
        # offline translation model is unavailable. Keep the story link useful.
        if translated_title and (deva_ratio(translated_title) >= 0.20 or not display_title):
            display_title = translated_title
        else:
            display_title = "इस ट्रेंड से जुड़ी खबर पढ़ें।"
        card_lang = "hi"
    search_url = "https://www.google.com/search?hl=" + ("hi" if lang == "hi" else "en") + "&q=" + urllib.parse.quote(keyword)
    # On the Hindi page, prefer a real Hindi digest for the same trend.
    # Fall back to Hindi search only when no matching Hindi article exists.
    hindi_match = None
    if lang == "hi":
        hindi_match = next((
            candidate for candidate in posts
            if candidate.get("lang") == "hi"
            and normalize_text(candidate.get("keyword", "")).casefold() == keyword.casefold()
            and candidate.get("article_body")
            and deva_ratio(candidate.get("title", "")) >= 0.20
        ), None)
    if lang == "hi" and hindi_match:
        article_url = up + hindi_match["url"]
        read_label = "हिंदी में लेख पढ़ें"
    elif lang == "hi":
        article_url = search_url
        read_label = "हिंदी में संबंधित खबर खोजें"
    else:
        article_url = up + p["url"]
        read_label = T[lang]["trend_read"]
    trend_codes = []
    for signal in p.get("trend_markets") or []:
        code = signal.get("country") if isinstance(signal, dict) else signal
        if code and code not in trend_codes:
            trend_codes.append(code)
    if not trend_codes and p.get("market", "IN"):
        trend_codes.append(p.get("market", "IN"))
    market_label = ", ".join(geo.country_name(code, lang) for code in trend_codes)
    kicker = f"Google Trends · {market_label}" if market_label else "Google Trends"
    return (f'<article class="trend-topic-card" lang="{card_lang}">'
            f'<p class="trend-kicker">{esc(kicker)}</p>'
            f'<h3><a href="{esc(article_url)}">{esc(display_keyword)}</a></h3>'
            f'<p class="trend-related">{esc(display_title)}</p>'
            f'<p class="trend-actions"><a class="more" href="{esc(article_url)}">{esc(read_label)}</a> '
            f'<a class="more" href="{esc(search_url)}" target="_blank" rel="noopener noreferrer">{esc(T[lang]["trend_search"])}</a></p>'
            f'</article>')


def infer_trending_category(post):
    """Classify Google Trends-led stories only when the headline has a strong topic signal."""
    existing = post.get("category", "trending")
    if existing != "trending":
        return existing
    text = normalize_text(" ".join((post.get("keyword") or "", post.get("title") or "", post.get("summary") or "")).casefold())
    # Python regex word boundaries do not reliably treat Devanagari combining marks
    # as word characters. Check common Hindi AI terms explicitly before English rules.
    if re.search(r"(कृत्रिम बुद्धिमत्ता|जनरेटिव एआई|एआई एजेंट|बड़ा भाषा मॉडल|मशीन लर्निंग|डीप लर्निंग|डीपफेक|इंडियाएआई|(?:^|\\s)एआई(?:\\s|$))", text):
        return "ai"
    rules = [
        ("ai", r"\b(artificial intelligence|generative ai|agentic ai|ai agent|ai agents|multi[- ]agent|large language model|\bllm\b|foundation model|frontier model|reasoning model|multimodal ai|rag|retrieval augmented generation|vector database|embeddings?|coding agent|ai coding|ai chip|ai accelerator|gpu|npu|tpu|ai inference|synthetic media|deepfake|robotics|humanoid robot|indiaai|indic llm|machine learning|deep learning|chatgpt|openai|gemini|claude|anthropic|copilot|mistral|llama|grok|perplexity|कृत्रिम बुद्धिमत्ता|जनरेटिव एआई|एआई एजेंट|बड़ा भाषा मॉडल|मशीन लर्निंग|डीप लर्निंग|डीपफेक|रोबोटिक्स|इंडियाएआई)\b"),
        ("markets", r"\b(stock market|share market|sensex|nifty|nifty 50|bank nifty|ipo|share price|stock price|stocks|equities|market indices|market index|bull market|bear market|intraday|ipo listing|market cap|mutual fund|etf|bond yield|rupee|inflation|gdp|repo rate|rbi policy|शेयर बाजार|स्टॉक मार्केट|सेंसेक्स|निफ्टी|बैंक निफ्टी|आईपीओ|शेयर भाव|शेयर कीमत|म्यूचुअल फंड|महंगाई|जीडीपी|रेपो रेट|रुपया)\b"),
        ("gaming", r"\b(gta\s*6|playstation|ps5|ps4|xbox|nintendo|steam|video game|gaming|esports|fortnite|minecraft|valorant|pubg|free fire|pokemon unite|वीडियो गेम|गेमिंग|प्लेस्टेशन|एक्सबॉक्स|निनटेंडो|फोर्टनाइट|माइनक्राफ्ट|पबजी|फ्री फायर)\b"),
        ("sports", r"\b(cricket|ipl|icc|fifa|football|soccer|tennis|badminton|hockey|olympics|world cup|test match|t20|odi|vs\.?\s+[a-z]|premier league|la liga|serie a|bundesliga|champions league|grand slam|masters|nba|nfl|wpl|bcci|world no\.?\s*1|zverev|djokovic|messi|ronaldo|क्रिकेट|आईपीएल|फुटबॉल|टेनिस|बैडमिंटन|हॉकी|ओलंपिक|विश्व कप|कबड्डी|गोल्फ|ओडीआई|टी20)\b"),
        ("entertainment", r"\b(movie|movies|film|films|cinema|bollywood|hollywood|actor|actress|singer|album|box office|netflix|prime video|ott|web series|streaming|music composer|celebrity|trailer|film review|फिल्म|फ़िल्म|अभिनेता|अभिनेत्री|सिनेमा|बॉलीवुड|गायक|गायिका|ओटीटी|वेब सीरीज|मनोरंजन)\b"),
        ("technology", r"\b(artificial intelligence|\bai\b|chatgpt|openai|google gemini|iphone|smartphone|android|software|cybersecurity|semiconductor|chip|laptop|robotics|technology|tech|coloros|one ui|5g|whatsapp|app update|कृत्रिम बुद्धिमत्ता|चैटजीपीटी|स्मार्टफोन|मोबाइल फोन|सॉफ्टवेयर|साइबर सुरक्षा|सेमीकंडक्टर|लैपटॉप|रोबोटिक्स|तकनीक|टेक्नोलॉजी|व्हाट्सऐप|ऐप अपडेट|5जी)\b"),
        ("business", r"\b(stock market|sensex|nifty|share price|shares|stocks|ipo|rbi|reserve bank|inflation|gdp|economy|earnings|revenue|banking|business|company|tariff|trade deal|quarterly profit|q[1-4] results|market close|investing|rupee|bond yields|bank|शेयर|बैंक|बाजार|कारोबार|कंपनी|तिमाही|निवेश|मुनाफा|आईपीओ|महंगाई|अर्थव्यवस्था|जीडीपी|रुपया|टैरिफ|व्यापार|शेयर बाजार)\b"),
        ("politics", r"\b(election|parliament|lok sabha|rajya sabha|political|politics|prime minister|chief minister|minister|government|bjp|congress|bill passed|cabinet|lawmakers|senator|president|white house|marco rubio|donald trump|sanctions|governor|court order|राजनीति|चुनाव|संसद|प्रधानमंत्री|मुख्यमंत्री|सरकार|मंत्री|विधायक|सांसद|लोकसभा|राज्यसभा|भाजपा|कांग्रेस|विधेयक|कैबिनेट|राष्ट्रपति)\b"),
        ("science", r"\b(nasa|perseverance rover|mars rover|spacecraft|satellite|astronomy|astronomical|physics|scientists|scientific|species|marine life|research study|climate research|जैव विविधता|अंतरिक्ष|उपग्रह|वैज्ञानिक|अनुसंधान)\b"),
        ("health", r"\b(health|healthcare|disease|illness|virus|hospital|doctor|cancer|diabetes|vaccine|medical|vitamin|deficiency|outbreak|mental health|स्वास्थ्य|बीमारी|रोग|अस्पताल|डॉक्टर|टीका|कैंसर|मधुमेह|विटामिन|कमी)\b"),
    ]
    for category, pattern in rules:
        if re.search(pattern, text, re.I):
            return category
    return post.get("category", "trending")


def editorial_category_post(post):
    """Apply conservative topic routing consistently across articles and archives."""
    classified = dict(post)
    current = classified.get("category", "trending")
    inferred = infer_trending_category({**classified, "category": "trending"})
    if inferred in {"ai", "markets"} and current in {"trending", "technology", "business"}:
        classified["category"] = inferred
    elif current == "trending":
        classified["category"] = inferred
    return classified



def homepage_india_priority(post) -> int:
    """Soft India-first homepage signal; preserves global stories and their visibility.

    Evidence order: measured India trend, India event attribution, then known Indian
    publisher coverage. Unknown geography remains neutral rather than being guessed.
    """
    attribution = geo.attribute(post)
    # Only Google Trends is direct attention evidence. geo.trending_in also
    # includes multi-publisher coverage, which belongs in the lower publisher tier.
    if any(
        item.get("country") == "IN" and item.get("signal") == "google_trends"
        for item in attribution.get("trending_evidence", [])
    ):
        return 3
    # Event geography is inferred from story text; ignore low-confidence matches.
    if (
        "IN" in attribution.get("event_countries", [])
        and attribution.get("event_confidence") in {"high", "medium"}
    ):
        return 2
    # A single Indian publisher can syndicate international coverage. Require
    # multiple India-based publishers before using publisher coverage as a signal.
    if len(attribution.get("source_countries", {}).get("IN", [])) >= 2:
        return 1
    return 0


def opportunity_radar_section(lang: str, path: str) -> str:
    """Render useful homepage discovery routes without inventing live trend or product data."""
    if lang != "en":
        return ""
    base = "" if path.startswith("en/") else "en/"
    cards = [
        ("01", "INDIA TREND RADAR", "India’s emerging topics", "Explore Google Trends in India and discover the topics attracting attention.", "trends.html", "Explore trends"),
        ("02", "MARKET & ECONOMY WATCH", "What is moving Indian markets?", "Follow Indian market reference data and the business developments behind the numbers.", "markets.html", "Open market watch"),
        ("03", "INDIA STORY TRACKER", "India-linked coverage in one place", "Browse source-linked coverage of stories connected to India.", "country/india.html", "Explore India coverage"),
        ("04", "ORIGINAL EXPLAINERS", "Understand the story behind the headlines", "Read evidence-led explainers with source links, context and what to watch next.", "explainers/uk-civil-service-pension-crisis.html", "Read the explainer"),
    ]
    items = "".join(
        f'<article class="radar-card"><span class="radar-index">{number}</span>'
        f'<p class="radar-kicker">{esc(kicker)}</p><h3>{esc(title)}</h3>'
        f'<p>{esc(description)}</p><a href="{base}{href}">{esc(action)} <span aria-hidden="true">→</span></a></article>'
        for number, kicker, title, description, href, action in cards
    )
    return (
        '<section class="opportunity-radar" aria-labelledby="opportunity-radar-title">'
        '<div class="radar-heading"><div><p class="radar-eyebrow">BEYOND THE HEADLINES</p>'
        '<h2 id="opportunity-radar-title">India Opportunity Radar</h2>'
        '<p>Useful places to explore what is changing across India — without leaving the news behind.</p>'
        '</div></div><div class="radar-grid">' + items + '</div></section>'
    )


def list_page(cfg, scope, posts, path, alternates=(), now=None, cat_index=None):
    """Render a fresh 72-hour news list plus a clearly labelled older archive."""
    lang = scope if scope in LANGS else "en"
    L, up = T[lang], "../" * path.count("/")
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=cfg.get("max_age_hours", 72))
    all_items = []
    for original in posts:
        if scope != "all" and original["lang"] != scope:
            continue
        post = editorial_category_post(original)
        all_items.append(post)
    all_items.sort(key=lambda p: p["published_at"], reverse=True)
    dated = [(p, parse_date(p["published_at"])) for p in all_items]
    items = [p for p, dt in dated if dt and cutoff <= dt <= now + timedelta(hours=1)]
    items = items[:cfg["max_list_items"]]
    # Keep older published Hindi/English stories discoverable in the archive.
    # The indexability gate controls search indexing, not whether readers can browse
    # an already-published story from the site archive.
    archive_items = [p for p, dt in dated if dt and dt < cutoff][:cfg.get("max_list_items", 60)]
    # Only genuinely recent, substantive stories enter the public homepage and its filters.
    visible_items = [p for p in items if reader_visible(p, cfg)]
    # The Pulse is an editorial ranking based on the pipeline's freshness/source-coverage
    # score. It is deliberately not described as "most read" or "most popular".
    top = sorted(
        visible_items,
        key=lambda p: (homepage_india_priority(p), p.get("score", 0), p.get("published_at", "")),
        reverse=True,
    )[:3]
    featured_ids = {p.get("id") or p.get("url") for p in top}
    latest_items = sorted(
        (p for p in visible_items if (p.get("id") or p.get("url")) not in featured_ids),
        key=lambda p: (homepage_india_priority(p), p.get("published_at", "")),
        reverse=True,
    )
    # Render every category on both language pages. Filtering is client-side
    # across fresh stories and the archive, so older Hindi stories remain usable.
    cats = list(CATEGORIES)
    # Crawlable category URLs also provide shareable filter states.
    def chip_href(c):
        # A real, crawlable category archive when one exists; the script still filters in place and keeps ?cat= for sharing.
        return f"{up}{category_path(lang, c)}" if (cat_index or {}).get((lang, c)) else f"?cat={c}"
    btns = f'<a class="cat-btn" data-cat="all" href="?cat=all" aria-current="true">{esc(L["all"])}</a>' + "".join(
        f'<a class="cat-btn" data-cat="{c}" href="{chip_href(c)}">{esc(cat_label(c, lang))}</a>' for c in cats)
    pulse = ""
    if top:
        pulse = (
            '<section class="pulse-section" aria-labelledby="pulse-title">'
            '<div class="pulse-heading"><div>'
            f'<p class="pulse-kicker">TRENDPULSE</p><h2 id="pulse-title">{esc(L["top_stories"])}</h2>'
            f'<p class="pulse-note">{esc(L["pulse_note"])}</p>'
            '</div></div>'
            '<div class="grid pulse-grid">'
            + "".join(card(p, up, True, priority=(i == 0)) for i, p in enumerate(top))
            + "</div></section>"
        )

    if latest_items:
        grid = '<div class="grid" id="grid">' + "".join(card(p, up) for p in latest_items) + "</div>"
        latest_section = f'<section aria-labelledby="latest"><h2 id="latest">{esc(L["latest"])}</h2>{grid}</section>'
    elif not top:
        grid = f'<div id="grid"></div><p class="empty">{esc(L["empty"])}</p>'
        latest_section = f'<section aria-labelledby="latest"><h2 id="latest">{esc(L["latest"])}</h2>{grid}</section>'
    else:
        # When all fresh stories are already in the Pulse, avoid an empty Latest heading.
        latest_section = ""
    archive = ""
    if archive_items:
        archive = (f'<section aria-labelledby="archive"><h2 id="archive">{esc(L["archive"])}</h2>'
                   f'<div class="grid">' + "".join(card(p, up) for p in archive_items) + "</div></section>")
    country_strip, multi_country = home_country_strip(cfg, lang, posts, up, now) if scope in ("all", "en", "hi") else ("", "")
    hero = (
        f'<section class="hero hero-home" aria-labelledby="home-hero-title">'
        f'<div class="hero-copy"><p class="hero-eyebrow">INDIA FIRST <span aria-hidden="true">·</span> GLOBAL PERSPECTIVE</p>'
        f'<h1 id="home-hero-title">{esc(L["hero_title"])}</h1>'
        f'<p class="hero-lead">{esc(L["hero_text"])}</p>'
        f'<div class="hero-actions"><a class="hero-cta hero-cta-primary" href="{up}{("hi" if lang == "hi" else "en")}/index.html">{esc("ताज़ा खबरें पढ़ें" if lang == "hi" else "Explore the latest")}</a>'
        f'<a class="hero-cta hero-cta-secondary" href="{up}{("en" if lang == "hi" else "hi")}/index.html">{esc("English edition" if lang == "hi" else "हिंदी संस्करण")}</a>'
        f'<a class="hero-cta hero-cta-secondary" href="{up}{lang}/business-finance.html">{esc(L["business_finance"])}</a></div>'
        f'<p class="hero-proof"><span>✓</span> {esc("मूल स्रोतों के लिंक" if lang == "hi" else "Original source links")} <span aria-hidden="true">·</span> {esc("अंग्रेज़ी और हिंदी" if lang == "hi" else "English and Hindi")} <span aria-hidden="true">·</span> {esc("नियमित अपडेट" if lang == "hi" else "Scheduled updates")}</p></div>'
        f'<div class="hero-aside" aria-label="{esc("देशों और TrendPulse की विशेषताओं को देखें" if lang == "hi" else "Explore countries and TrendPulse features")}">'
        f'<div class="hero-country-panel"><p class="hero-panel-kicker">{esc("वैश्विक कवरेज" if lang == "hi" else "GLOBAL COVERAGE")}</p>{country_strip}</div>'
        f'<div class="hero-feature-list">'
        f'<div class="hero-feature"><span class="hero-feature-index">01</span><div><strong>{esc("भारत की नब्ज़" if lang == "hi" else "India, in focus")}</strong><small>{esc("देश की अहम खबरें और उनका संदर्भ" if lang == "hi" else "The stories and context that matter at home")}</small></div></div>'
        f'<div class="hero-feature"><span class="hero-feature-index">02</span><div><strong>{esc("दुनिया से जुड़ाव" if lang == "hi" else "India in a connected world")}</strong><small>{esc("वे वैश्विक घटनाएँ जिनका भारत पर असर है" if lang == "hi" else "Global developments with an India connection")}</small></div></div>'
        f'<div class="hero-feature"><span class="hero-feature-index">03</span><div><strong>{esc("हर खबर का मूल स्रोत" if lang == "hi" else "Go beyond the headline")}</strong><small>{esc("रिपोर्ट पढ़ें, संदर्भ जाँचें, खुद राय बनाएँ" if lang == "hi" else "Open original reports. Check the context. Make up your own mind.")}</small></div></div>'
        f'</div></div></section>'
        if scope in ("all", "en", "hi") else
        f'<section class="hero"><h1>{esc(L["hero_title"])}</h1><p>{esc(L["hero_text"])}</p></section>'
    )
    business_finance_promo = ""
    if scope in ("all", "en", "hi"):
        promo_kicker = "व्यापार · बाज़ार · अर्थव्यवस्था" if lang == "hi" else "BUSINESS · MARKETS · ECONOMY"
        promo_title = "बिज़नेस और वित्त की जानकारी" if lang == "hi" else "Business & Finance Intelligence"
        promo_text = (
            "भारत को प्रभावित करने वाली कंपनियों, बाज़ार की चाल और आर्थिक फैसलों को एक जगह समझें।"
            if lang == "hi" else
            "Follow the companies, market moves and economic decisions shaping India and the wider world."
        )
        promo_link = "बिज़नेस और वित्त देखें" if lang == "hi" else "Explore Business & Finance"
        business_finance_promo = (
            '<section class="business-finance-promo" aria-labelledby="business-finance-promo-title">'
            '<div class="business-finance-promo-copy">'
            f'<p class="business-finance-promo-kicker">{esc(promo_kicker)}</p>'
            f'<h2 id="business-finance-promo-title">{esc(promo_title)}</h2>'
            f'<p>{esc(promo_text)}</p>'
            '</div>'
            f'<a class="business-finance-promo-link" href="{up}{lang}/business-finance.html">{esc(promo_link)} <span aria-hidden="true">→</span></a>'
            '</section>'
        )
    market_snapshot = ""
    if scope in ("all", "en", "hi"):
        # One shared ticker is rendered on the root, English and Hindi homepages.
        market_script = "../assets/market-ticker.js" if path.startswith(("en/", "hi/")) else "assets/market-ticker.js"
        market_label = "बाज़ार" if lang == "hi" else "MARKET"
        market_note = "दैनिक अपडेट" if lang == "hi" else "DAILY SNAPSHOT"
        market_aria = "भारतीय बाज़ार का दैनिक स्नैपशॉट" if lang == "hi" else "Indian market daily snapshot"
        market_loading = "बाज़ार की कीमतें लोड हो रही हैं…" if lang == "hi" else "Loading market prices…"
        market_date = "दैनिक संदर्भ दरें" if lang == "hi" else "Daily reference rates"
        market_disclaimer = (
            "ये दैनिक संदर्भ कीमतें हैं, लाइव ट्रेडिंग भाव नहीं। सोना और चाँदी IBJA बेंचमार्क पर आधारित हैं; Nifty सूचकांक NSE से हैं। "
            if lang == "hi" else
            "Daily reference prices, not live trading quotes. Gold and silver are IBJA benchmarks; Nifty indices are from NSE. "
        )
        market_source = "डेटा स्रोत" if lang == "hi" else "Data source"
        market_snapshot = (
            f'<section class="market-strip" aria-label="{esc(market_aria)}">'
            '<div class="market-strip-label"><span class="market-strip-dot" aria-hidden="true"></span>'
            f'<strong>{esc(market_label)}</strong><span class="market-strip-note">{esc(market_note)}</span></div>'
            '<div class="market-ticker-viewport"><div id="market-ticker" class="market-ticker" '
            f'aria-live="polite" aria-label="{esc(market_aria)}">'
            f'<span class="market-ticker-loading">{esc(market_loading)}</span>'
            '</div></div>'
            f'<span id="market-ticker-date" class="market-strip-date">{esc(market_date)}</span>'
            '</section>'
            f'<p class="market-strip-disclaimer">{esc(market_disclaimer)}'
            f'<a href="https://snapdata.dev/docs/" target="_blank" rel="noopener noreferrer">{esc(market_source)}</a>.</p>'
            f'<script src="{market_script}" defer></script>'
        )
    body = f"""{market_snapshot}{hero}{business_finance_promo}
{multi_country}
<section class="tools category-tools" aria-label="{esc(L['cats_label'])}">
  <div class="category-heading"><span class="category-kicker">TRENDPULSE</span><strong>{esc(L['categories'])}</strong><span class="category-hint">{esc(L['cats_label'])}</span></div>
  <label class="category-search" for="story-search"><span class="sr">{esc(L['search'])}</span><input id="story-search" type="search" placeholder="{esc(L['search_ph'])}" autocomplete="off" aria-label="{esc(L['search_ph'])}"></label>
  <nav id="categories" aria-label="{esc(L['cats_label'])}" class="cats">{btns}</nav>
  <p id="search-status" class="category-hint" role="status" aria-live="polite"></p>
</section>
{pulse}
{opportunity_radar_section(lang, path)}
{latest_section}
{archive}"""
    title = L["home_all_title"] if scope == "all" else L["home_lang_title"]
    desc = L["home_all_desc"] if scope == "all" else L["home_lang_desc"]
    graph = [org_node(cfg), website_node(cfg)]
    if len(visible_items) >= 2:
        graph.append({
            "@type": "CollectionPage",
            "name": title,
            "url": f'{cfg["site_url"]}/{canon_path(path)}',
            "inLanguage": "hi-IN" if lang == "hi" else "en-IN",
            "isPartOf": {"@id": f'{cfg["site_url"]}/#website'},
            "mainEntity": {
                "@type": "ItemList",
                "itemListOrder": "https://schema.org/ItemListOrderDescending",
                "numberOfItems": len(visible_items),
                "itemListElement": [
                    {"@type": "ListItem", "position": i, "url": f'{cfg["site_url"]}/{post["url"]}'}
                    for i, post in enumerate(visible_items, 1)
                ]
            }
        })
    list_jsonld = {"@context": "https://schema.org", "@graph": graph}
    return page(cfg, lang, path, title, desc, body, alternates, jsonld=list_jsonld,
                active={"all": "home"}.get(scope, scope), app=True)


def source_domain_kind(url):
    """Classify a source URL by its host only; this is a discovery signal, not content verification."""
    host = host_of(safe_url(url) or "").casefold().split(":")[0].rstrip(".")
    if not host:
        return ("", "")
    if (host.endswith((".gov.in", ".gov", ".nic.in"))
            or host in {"pib.gov.in", "rbi.org.in", "sebi.gov.in"}):
        return (host, "public")
    if host == "nseindia.com" or host.endswith(".nseindia.com") or host == "bseindia.com" or host.endswith(".bseindia.com"):
        return (host, "exchange")
    return (host, "publisher")


AGGREGATOR_HOSTS = {
    "news.google.com", "news.yahoo.com", "msn.com", "bing.com",
    "flipboard.com", "smartnews.com",
}


def source_link_kind(url):
    """Classify the URL route, not the truth or editorial role of the linked content."""
    domain, official_kind = source_domain_kind(url)
    if not domain:
        return "invalid"
    host = domain.casefold()
    if host in AGGREGATOR_HOSTS or any(host.endswith("." + item) for item in AGGREGATOR_HOSTS):
        return "aggregator"
    if official_kind in {"public", "exchange"}:
        return official_kind
    return "publisher"


def publisher_domain_alignment(source):
    """Check only curated publisher/domain pairs; unknown pairs remain explicitly unverified."""
    url = safe_url(source.get("url", ""))
    if not url:
        return "invalid"
    host = host_of(url).casefold().split(":")[0].removeprefix("www.")
    publisher = normalize_text(source.get("publisher", "")).casefold()
    for domain, canonical in PUBLISHER_HOST_LABELS.items():
        if host == domain or host.endswith("." + domain):
            return "aligned" if publisher == canonical.casefold() else "mismatch"
    return "unverified"




def source_document_role(source):
    """Infer a cautious source-page role from URL patterns; never verify document authenticity."""
    url = safe_url(source.get("url", ""))
    if not url:
        return "unknown"
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    path = urllib.parse.unquote(parsed.path or "").casefold()
    _, official_kind = source_domain_kind(url)
    document_path = bool(
        re.search(r"\.(?:pdf|docx?|xlsx?|csv|xml|zip)$", path)
        or re.search(r"/(?:orders?|judg(?:e)?ments?|notifications?|gazette|circulars?|filings?|annual[-_]?reports?|press[-_]?releases?|press[-_]?information|tenders?)(?:/|$|[-_])", path)
    )
    if official_kind in {"public", "exchange"}:
        return "likely_primary_record" if document_path else "official_page_unclassified"
    known_news_hosts = set(PUBLISHER_HOST_LABELS)
    if any(host == item or host.endswith("." + item) for item in known_news_hosts):
        return "secondary_news_report"
    return "unknown"



def source_headline_overlap(sources, threshold=0.72, min_shared=4):
    """Find close headline wording across different publishers; not proof of syndication."""
    matches = {}
    for i, left in enumerate(sources):
        left_publisher = normalize_text(left.get("publisher", "")).casefold()
        left_tokens = tokens(normalize_text(left.get("title", "")))
        if len(left_tokens) < min_shared:
            continue
        for j in range(i + 1, len(sources)):
            right = sources[j]
            right_publisher = normalize_text(right.get("publisher", "")).casefold()
            if not left_publisher or not right_publisher or left_publisher == right_publisher:
                continue
            right_tokens = tokens(normalize_text(right.get("title", "")))
            if len(left_tokens & right_tokens) >= min_shared and jaccard(left_tokens, right_tokens) >= threshold:
                matches.setdefault(i, set()).add(normalize_text(right.get("publisher", "")))
                matches.setdefault(j, set()).add(normalize_text(left.get("publisher", "")))
    return {index: sorted(names, key=str.casefold) for index, names in matches.items()}


def coverage_snapshot(sources, title, lang):
    """Show source breadth, official-domain links and headline wording without claiming fact verification."""
    L = T[lang]
    labels = {
        "en": {
            "websites": "Distinct source websites",
            "official": "Public authority / regulator domains",
            "exchange": "Exchange / market-operator domains",
            "official_title": "Official-domain links",
            "exchange_title": "Exchange and market-operator links",
            "none": "No government, regulator or exchange-domain link was found in this digest. This does not mean an official record does not exist.",
            "domain_note": "Route labels identify publisher websites, aggregators and known public/exchange domains; they do not establish whether an individual page is a primary document or secondary reporting. A domain label is a URL-based clue, not proof that the linked page is authentic, current or supports every claim. Publisher count does not prove independent reporting; syndication may overlap.",
            "authority": "Public authority / regulator",
            "market": "Exchange / market operator",
            "aggregator": "Aggregator link", "publisher_site": "Publisher website",
            "invalid": "Invalid URL", "identity_aligned": "Publisher label matches curated domain",
            "identity_mismatch": "Publisher label/domain mismatch — review",
            "identity_unverified": "Publisher/domain pair not in curated checks",
            "link_not_checked": "URL format checked; live link status not checked.",
            "wording_overlap": "Possible repeated headline wording with",
            "wording_overlap_stat": "Sources with overlapping headline wording",
            "wording_overlap_note": "Close headline wording can indicate syndicated or repeated copy, but this automated signal does not prove syndication, copying, common ownership or independent reporting.",
            "role_likely_primary_record": "Likely primary-record route · page authenticity not verified",
            "role_official_page_unclassified": "Official-domain page · document role unclassified",
            "role_secondary_news_report": "Known news-publisher site · secondary reporting",
            "role_unknown": "Source role unclassified",
            "primary_role_stat": "Likely primary-record routes",
            "role_note": "These roles are cautious URL-pattern clues. A likely primary-record route is not proof that the file is authentic, current or relevant; official domains can host ordinary pages, and unknown sources remain unclassified.",
        },
        "hi": {
            "websites": "अलग-अलग स्रोत वेबसाइट",
            "official": "सरकारी / नियामक डोमेन",
            "exchange": "एक्सचेंज / बाजार संचालक डोमेन",
            "official_title": "आधिकारिक डोमेन के लिंक",
            "exchange_title": "एक्सचेंज और बाजार संचालक के लिंक",
            "none": "इस डाइजेस्ट में सरकारी, नियामक या एक्सचेंज डोमेन का लिंक नहीं मिला। इसका अर्थ यह नहीं कि आधिकारिक रिकॉर्ड मौजूद नहीं है।",
            "domain_note": "रूट लेबल प्रकाशक वेबसाइट, एग्रीगेटर और ज्ञात सरकारी/एक्सचेंज डोमेन पहचानते हैं; इससे यह तय नहीं होता कि कोई पेज मूल दस्तावेज़ है या द्वितीयक रिपोर्टिंग। डोमेन केवल URL-आधारित संकेत है, पेज की प्रामाणिकता, नवीनता या हर दावे की पुष्टि नहीं। प्रकाशकों की संख्या स्वतंत्र रिपोर्टिंग का प्रमाण नहीं; सिंडिकेशन में सामग्री साझा हो सकती है।",
            "authority": "सरकारी / नियामक स्रोत",
            "market": "एक्सचेंज / बाजार संचालक",
            "aggregator": "न्यूज़ एग्रीगेटर लिंक", "publisher_site": "प्रकाशक की वेबसाइट",
            "invalid": "अमान्य URL", "identity_aligned": "प्रकाशक लेबल curated डोमेन से मेल खाता है",
            "identity_mismatch": "प्रकाशक लेबल और डोमेन में अंतर — जाँचें",
            "identity_unverified": "प्रकाशक/डोमेन जोड़ी की curated जाँच नहीं हुई",
            "link_not_checked": "URL का प्रारूप जाँचा गया; लाइव लिंक की स्थिति नहीं।",
            "wording_overlap": "इनके साथ सुर्खियों की भाषा मिलती-जुलती है",
            "wording_overlap_stat": "मिलती-जुलती सुर्खियों वाले स्रोत",
            "wording_overlap_note": "सुर्खियों की क़रीबी भाषा सिंडिकेशन या दोहराई गई सामग्री का संकेत हो सकती है, लेकिन यह स्वचालित संकेत सिंडिकेशन, कॉपी, साझा स्वामित्व या स्वतंत्र रिपोर्टिंग साबित नहीं करता।",
            "role_likely_primary_record": "संभावित मूल रिकॉर्ड का URL · प्रामाणिकता की पुष्टि नहीं",
            "role_official_page_unclassified": "आधिकारिक डोमेन का पेज · दस्तावेज़ की भूमिका अस्पष्ट",
            "role_secondary_news_report": "ज्ञात समाचार प्रकाशक की साइट · द्वितीयक रिपोर्टिंग",
            "role_unknown": "स्रोत की भूमिका वर्गीकृत नहीं",
            "primary_role_stat": "संभावित मूल रिकॉर्ड वाले URL",
            "role_note": "ये URL-पैटर्न पर आधारित सावधानीपूर्ण संकेत हैं। संभावित मूल रिकॉर्ड का URL फ़ाइल की प्रामाणिकता, नवीनता या प्रासंगिकता साबित नहीं करता; आधिकारिक डोमेन पर सामान्य पेज भी हो सकते हैं और अज्ञात स्रोतों को वर्गीकृत नहीं किया जाता।",
        },
    }[lang]
    publishers = {normalize_text(s.get("publisher", "")).casefold()
                  for s in sources if normalize_text(s.get("publisher", ""))}
    domains = {source_domain_kind(s.get("url", ""))[0] for s in sources}
    domains.discard("")
    official = [(s, source_domain_kind(s.get("url", ""))[1]) for s in sources]
    public_links = [(s, kind) for s, kind in official if kind == "public"]
    exchange_links = [(s, kind) for s, kind in official if kind == "exchange"]
    route_counts = {kind: sum(1 for source in sources if source_link_kind(source.get("url", "")) == kind)
                    for kind in ("aggregator", "publisher", "public", "exchange", "invalid")}
    identity_mismatches = sum(1 for source in sources if publisher_domain_alignment(source) == "mismatch")
    different_count = 0
    wording_overlaps = source_headline_overlap(sources)
    rows = []
    for source_index, source in enumerate(sources):
        source_title = normalize_text(source.get("title", "")) or normalize_text(source.get("publisher", ""))
        overlap = jaccard(tokens(source_title), tokens(title))
        is_close = overlap >= 0.4
        different_count += int(not is_close)
        label = L["similar_wording"] if is_close else L["different_wording"]
        domain, kind = source_domain_kind(source.get("url", ""))
        route = source_link_kind(source.get("url", ""))
        alignment = publisher_domain_alignment(source)
        route_label = labels["aggregator"] if route == "aggregator" else labels["authority"] if route == "public" else labels["market"] if route == "exchange" else labels["publisher_site"] if route == "publisher" else labels["invalid"]
        identity_label = labels["identity_aligned"] if alignment == "aligned" else labels["identity_mismatch"] if alignment == "mismatch" else labels["identity_unverified"]
        origin = labels["authority"] if kind == "public" else labels["market"] if kind == "exchange" else ""
        rows.append(
            f'<li><strong>{esc(normalize_text(source.get("publisher", "Publisher")))}</strong>'
            f'<span class="coverage-wording">{esc(label)}</span>'
            f'<span class="coverage-headline">{esc(source_title)}</span>'
            f'<span class="coverage-domain">{esc(domain)}{(" · " + esc(origin)) if origin else ""}</span>'
            f'<span class="coverage-domain">{esc(route_label)} · {esc(identity_label)}</span>'
            + f'<span class="coverage-domain">{esc(labels["role_" + source_document_role(source)])}</span>'
            + (f'<span class="coverage-domain">{esc(labels["wording_overlap"])} {esc(", ".join(wording_overlaps[source_index]))}</span>' if source_index in wording_overlaps else "")
            + '</li>'
        )
    stats = (
        f'<div class="coverage-stat"><strong>{len(publishers)}</strong><span>{esc(L["publisher_count"])}</span></div>'
        f'<div class="coverage-stat"><strong>{len(sources)}</strong><span>{esc(L["source_link_count"])}</span></div>'
        f'<div class="coverage-stat"><strong>{len(domains)}</strong><span>{esc(labels["websites"])}</span></div>'
        f'<div class="coverage-stat"><strong>{len(public_links) + len(exchange_links)}</strong><span>{esc(labels["official"])}</span></div>'
        f'<div class="coverage-stat"><strong>{different_count}</strong><span>{esc(L["different_wording"])}</span></div>'
        f'<div class="coverage-stat"><strong>{route_counts["aggregator"]}</strong><span>{esc(labels["aggregator"])}</span></div>'
        f'<div class="coverage-stat"><strong>{route_counts["invalid"]}</strong><span>{esc(labels["invalid"])}</span></div>'
        f'<div class="coverage-stat"><strong>{identity_mismatches}</strong><span>{esc(labels["identity_mismatch"])}</span></div>'
        f'<div class="coverage-stat"><strong>{len(wording_overlaps)}</strong><span>{esc(labels["wording_overlap_stat"])}</span></div>'
        f'<div class="coverage-stat"><strong>{sum(1 for source in sources if source_document_role(source) == "likely_primary_record")}</strong><span>{esc(labels["primary_role_stat"])}</span></div>'
    )
    rows_html = "".join(rows)
    official_html = ""
    if public_links:
        official_html += f'<h3>{esc(labels["official_title"])}</h3><ul class="coverage-source-list">' + "".join(
            f'<li><strong>{esc(normalize_text(s.get("publisher", "Source")))}</strong>: '
            f'<a href="{esc(safe_url(s.get("url", "")) or "")}" rel="noopener noreferrer">{esc(normalize_text(s.get("title", "")) or esc(source_domain_kind(s.get("url", ""))[0]))}</a></li>'
            for s, _ in public_links) + "</ul>"
    if exchange_links:
        official_html += f'<h3>{esc(labels["exchange_title"])}</h3><ul class="coverage-source-list">' + "".join(
            f'<li><strong>{esc(normalize_text(s.get("publisher", "Source")))}</strong>: '
            f'<a href="{esc(safe_url(s.get("url", "")) or "")}" rel="noopener noreferrer">{esc(normalize_text(s.get("title", "")) or esc(source_domain_kind(s.get("url", ""))[0]))}</a></li>'
            for s, _ in exchange_links) + "</ul>"
    if not official_html:
        official_html = f'<p class="coverage-method">{esc(labels["none"])}</p>'
    checklist = (
        f'<aside class="reader-checklist"><h3>{esc(L["reader_checklist"])}</h3><ul>'
        f'<li>{esc(L["check_date"])}</li><li>{esc(L["check_primary"])}</li>'
        f'<li>{esc(L["check_independent"])}</li></ul></aside>'
    )
    return (
        f'<section class="coverage-panel" aria-labelledby="coverage-title">'
        f'<h2 id="coverage-title">{esc(L["coverage_snapshot"])}</h2>'
        f'<div class="coverage-stats">{stats}</div>'
        f'<h3>{esc(L["headline_wording"])}</h3><ul class="coverage-source-list">{rows_html}</ul>'
        f'<p class="coverage-method">{esc(L["coverage_method"])}</p>'
        f'<p class="coverage-method">{esc(labels["wording_overlap_note"])}</p>'
        f'<h3>{esc(labels["official_title"])}</h3>{official_html}'
        f'<p class="coverage-method">{esc(labels["domain_note"])}</p>'
        f'<p class="coverage-method">{esc(labels["role_note"])}</p>'
        f'<p class="coverage-method">{esc(labels["link_not_checked"])}</p></section>{checklist}'
    )


def editorial_context_panel(post, lang):
    """Add a cautious category lens and a repeat-headline signal; never infer event outcomes."""
    L = T[lang]
    category = post.get("category", "other")
    context_key = "context_" + category if "context_" + category in L else "context_default"
    sources = post.get("sources", [])
    stop = {
        "en": {"the", "and", "for", "with", "from", "after", "over", "into", "has", "have", "was", "were", "are", "will", "this", "that", "india", "indian", "new", "latest", "live", "update", "report", "reports"},
        "hi": {"और", "का", "की", "के", "में", "से", "पर", "को", "है", "हैं", "था", "थी", "थे", "यह", "वह", "एक", "अब", "बाद", "लिए", "भारत", "भारतीय", "नई", "नया", "अपडेट", "रिपोर्ट"},
    }[lang]
    publisher_terms = {}
    for source in sources:
        publisher = normalize_text(source.get("publisher", "")).casefold()
        if not publisher:
            continue
        publisher_terms.setdefault(publisher, set()).update(
            term for term in tokens(source.get("title", ""))
            if term not in stop and not term.isdigit() and len(term) >= 2
        )
    term_counts = {}
    for terms in publisher_terms.values():
        for term in terms:
            term_counts[term] = term_counts.get(term, 0) + 1
    repeated = sorted((term for term, count in term_counts.items() if count >= 2),
                      key=lambda term: (-term_counts[term], -len(term), term))[:5]
    if repeated:
        signal_html = '<ul class="headline-signal-list">' + "".join(f'<li>{esc(term)}</li>' for term in repeated) + '</ul>'
    else:
        signal_html = f'<p class="editorial-muted">{esc(L["headline_signals_empty"])}</p>'
    return (
        f'<section class="editorial-context" aria-labelledby="context-title">'
        f'<h2 id="context-title">{esc(L["context_title"])}</h2><p>{esc(L[context_key])}</p>'
        f'<p class="editorial-muted">{esc(L["context_method"])}</p>'
        f'<h3>{esc(L["watch_title"])}</h3><ul class="watch-list">'
        f'<li>{esc(L["watch_primary"])}</li><li>{esc(L["watch_record"])}</li><li>{esc(L["watch_followup"])}</li></ul>'
        f'<h3>{esc(L["headline_signals"])}</h3>{signal_html}'
        f'<p class="editorial-muted">{esc(L["headline_signals_note"])}</p></section>'
    )


def story_timeline_panel(post, posts, lang):
    """Link prior same-language/category stories using conservative headline overlap."""
    L = T[lang]
    stop = {
        "en": {"the", "and", "for", "with", "from", "after", "over", "into", "has", "have", "was", "were", "are", "will", "this", "that", "india", "indian", "new", "latest", "live", "update", "report", "reports"},
        "hi": {"और", "का", "की", "के", "में", "से", "पर", "को", "है", "हैं", "था", "थी", "थे", "यह", "वह", "एक", "अब", "बाद", "लिए", "भारत", "भारतीय", "नई", "नया", "अपडेट", "रिपोर्ट"},
    }[lang]
    current_tokens = tokens(post.get("title", "")) - stop
    current_date = parse_date(post.get("published_at", ""))
    matches = []
    if len(current_tokens) >= 2 and current_date:
        for candidate in posts:
            if candidate.get("id") == post.get("id") or candidate.get("lang") != lang:
                continue
            if candidate.get("category") != post.get("category"):
                continue
            candidate_date = parse_date(candidate.get("published_at", ""))
            if not candidate_date or candidate_date >= current_date:
                continue
            candidate_tokens = tokens(candidate.get("title", "")) - stop
            shared = len(current_tokens & candidate_tokens)
            similarity = jaccard(current_tokens, candidate_tokens)
            if shared >= 2 and similarity >= 0.18:
                matches.append((candidate_date, similarity, candidate))
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if matches:
        items = "".join(
            f'<li><time datetime="{esc(item[2]["published_at"])}">{esc(ist_date(item[2]["published_at"]))}</time> '
            f'<a href="{esc(item[2]["url"].rsplit("/", 1)[-1])}">{esc(item[2]["title"])}</a></li>'
            for item in matches[:3]
        )
        content = f'<ul class="story-timeline-list">{items}</ul>'
    else:
        content = f'<p>{esc(L["timeline_empty"])}</p>'
    return (
        f'<section class="story-timeline" aria-labelledby="timeline-title">'
        f'<h2 id="timeline-title">{esc(L["timeline_title"])}</h2>{content}'
        f'<p class="editorial-muted">{esc(L["timeline_note"])}</p></section>'
    )


def source_attribution_label(source, lang):
    """Describe a source URL conservatively; never present domain classification as fact verification."""
    labels = {
        "en": {
            "public": "Government / regulator domain",
            "exchange": "Exchange / market-operator domain",
            "aggregator": "News aggregator link",
            "publisher": "Publisher website",
            "invalid": "Invalid source URL",
            "aligned": "Publisher label matches known domain",
            "mismatch": "Publisher label does not match known domain",
            "unverified": "Publisher/domain pairing not in curated checks",
        },
        "hi": {
            "public": "सरकारी / नियामक डोमेन",
            "exchange": "एक्सचेंज / बाजार संचालक डोमेन",
            "aggregator": "न्यूज़ एग्रीगेटर का लिंक",
            "publisher": "प्रकाशक की वेबसाइट",
            "invalid": "अमान्य स्रोत URL",
            "aligned": "प्रकाशक का नाम ज्ञात डोमेन से मेल खाता है",
            "mismatch": "प्रकाशक का नाम ज्ञात डोमेन से मेल नहीं खाता",
            "unverified": "प्रकाशक/डोमेन जोड़ी की curated जाँच उपलब्ध नहीं",
        },
    }[lang]
    route = source_link_kind(source.get("url", ""))
    alignment = publisher_domain_alignment(source)
    route_label = labels.get(route, labels["invalid"])
    alignment_label = labels.get(alignment, labels["unverified"])
    return route_label + " · " + alignment_label



def duplicate_story_signal(sources, lang):
    """Show a cautious reader notice only for close headlines across publishers."""
    overlaps = source_headline_overlap(sources)
    if not overlaps:
        return ""
    if lang == "hi":
        heading = "कुछ स्रोतों की सुर्खियों की भाषा मिलती-जुलती है"
        note = ("यह केवल सुर्खियों की भाषा का संकेत है। इससे यह साबित नहीं होता कि खबरें कॉपी की गई हैं, "
                "एक ही एजेंसी से आई हैं या उनकी रिपोर्टिंग स्वतंत्र नहीं है।")
        item = lambda publisher, others: (
            f'<li><strong>{esc(publisher)}</strong> की सुर्खी इनकी सुर्खियों से मिलती है: '
            f'{esc(", ".join(others))}</li>'
        )
    else:
        heading = "Some sources use closely similar headlines"
        note = ("This is a headline-wording signal only. It does not prove that reports were copied, "
                "came from the same wire service, or are not independently reported.")
        item = lambda publisher, others: (
            f'<li><strong>{esc(publisher)}</strong> uses wording similar to: '
            f'{esc(", ".join(others))}</li>'
        )
    rows = []
    for index in sorted(overlaps):
        publisher = normalize_text(sources[index].get("publisher", "")) or ("स्रोत" if lang == "hi" else "Source")
        rows.append(item(publisher, overlaps[index]))
    return (
        f'<aside class="editorial-muted duplicate-story-signal">'
        f'<h3>{esc(heading)}</h3><ul>{"".join(rows)}</ul>'
        f'<p>{esc(note)}</p></aside>'
    )

def article_alternates(post, posts):
    """Return reciprocal hreflang links only for a confidently matched translated article pair."""
    lang = post.get("lang")
    if lang == "en":
        english = post
        matches = [
            candidate for candidate in posts
            if candidate.get("lang") == "hi"
            and candidate.get("machine_translated")
            and candidate.get("translated_from") == "en"
            and normalize_text(candidate.get("source_title", "")).casefold()
                == normalize_text(english.get("title", "")).casefold()
            and {s.get("url") for s in candidate.get("sources", [])}
                & {s.get("url") for s in english.get("sources", [])}
        ]
        hindi = matches[0] if len(matches) == 1 else None
    elif lang == "hi" and post.get("machine_translated") and post.get("translated_from") == "en":
        hindi = post
        matches = [
            candidate for candidate in posts
            if candidate.get("lang") == "en"
            and normalize_text(candidate.get("title", "")).casefold()
                == normalize_text(hindi.get("source_title", "")).casefold()
            and {s.get("url") for s in candidate.get("sources", [])}
                & {s.get("url") for s in hindi.get("sources", [])}
        ]
        english = matches[0] if len(matches) == 1 else None
    else:
        return []
    if not english or not hindi:
        return []
    return [("en", english["url"]), ("hi", hindi["url"])]


def article_page(cfg, p, posts, cat_index=None):
    p = editorial_category_post(p)
    posts = [editorial_category_post(q) for q in posts]
    lang, L, path = p["lang"], T[p["lang"]], p["url"]
    rel = [q for q in posts if q["lang"] == lang and q["category"] == p["category"] and q["id"] != p["id"]]
    rel = sorted(rel, key=lambda q: q["published_at"], reverse=True)[:3]
    # Keep publisher-provided snippets attached to their own source links.
    # These are excerpts from feeds/publisher metadata, not independently verified facts.
    attributed = {}
    article_body = tidy(p.get("article_body", ""))
    has_story_detail = bool(tidy(p.get("source_summary", "")) or article_body)
    sources = p["sources"]
    fallback_digest = article_body.startswith((
        "Event-specific details could not be verified",
        "उपलब्ध स्रोतों से इस मैच के विशिष्ट विवरण की पुष्टि नहीं हो सकी",
    ))
    if fallback_digest:
        # A transparent fallback must not still list preview/result headlines as if
        # they substantiate this event. Keep only sources anchored to the article title.
        matched = [
            source for source in sources
            if jaccard(tokens(source.get("title", "")), tokens(p.get("title", ""))) >= 0.4
            and not source_is_preview(source.get("title", ""))
            and not source_is_unanchored_result_for_highlights(
                p.get("title", ""), source.get("title", "")
            )
        ]
        if matched:
            sources = matched
    happened_raw = p.get("source_summary") or p["summary"]
    happened_parts = [tidy(part) for part in re.split(r"\n\s*\n", happened_raw) if tidy(part)]
    if article_body: happened_parts = [tidy(part) for part in re.split(r"\n\s*\n", article_body) if tidy(part)]
    for part in happened_parts:
        match = re.match(r"^([^:]{2,100}):\s+(.+)$", part, re.S)
        if match:
            publisher_key = normalize_text(match.group(1)).casefold()
            snippet = normalize_text(match.group(2))
            if snippet and publisher_key not in attributed:
                attributed[publisher_key] = snippet
    src_items = []
    for source in sources:
        publisher = normalize_text(source["publisher"])
        snippet = attributed.get(publisher.casefold(), "")
        detail = f'<p class="source-detail">{esc(_short_attributed_text(snippet, max_words=22))}</p>' if snippet and not article_body else ""
        feed_time = source.get("feed_timestamp", "")
        parsed_feed_time = parse_date(feed_time)
        timestamp = (
            f'<small class="source-time">{esc(L["feed_timestamp"])}: '
            f'<time datetime="{esc(parsed_feed_time.isoformat())}">{esc(ist_datetime(feed_time))}</time></small>'
            if parsed_feed_time else ""
        )
        attribution = source_attribution_label(source, lang)
        src_items.append(f'<li><strong>{esc(publisher)}</strong>: <a href="{esc(source["url"])}" rel="noopener noreferrer">{esc(source["title"] or publisher)}</a><small class="source-attribution">{esc(attribution)}</small>{detail}{timestamp}</li>')
    srcs = "".join(src_items)
    if not happened_parts and has_story_detail:
        happened_parts = [tidy(p["summary"])]
    happened_html = "".join(render_paragraph(part, lang) for part in happened_parts)
    detail_notice = ""
    if not has_story_detail:
        notice = ("इस खबर का विस्तृत सारांश अभी उपलब्ध नहीं है। उपलब्ध रिपोर्टों के लिए नीचे दिए गए मूल स्रोत खोलें।"
                  if lang == "hi" else
                  "A detailed story summary is not available yet. Open the original reports below for the available coverage.")
        detail_notice = f'<p class="editorial-muted source-limitation">{esc(notice)}</p>'
    pubs = {s["publisher"].casefold() for s in sources}
    differ = [s["publisher"] for s in sources if s["title"] and jaccard(tokens(s["title"]), tokens(p["title"])) < 0.4]
    unc = f'<li>{esc(L["un_headline"])}</li>'
    if len(pubs) < 2:
        unc += f'<li>{esc(L["un_single"])}</li>'
    if differ:
        unc += f'<li>{esc(L["un_differ"].format(names=", ".join(dict.fromkeys(differ))))}</li>'
    fs = f'<h2>{esc(L["what_happened"])}</h2>{happened_html}{detail_notice}'
    # Keep technical source-intelligence diagnostics out of the reader-facing article.
    context_html = editorial_context_panel(p, lang)
    timeline_html = story_timeline_panel(p, posts, lang)
    rl = ""
    if rel:
        rl = f'<h2>{esc(L["related"])}</h2><ul>' + "".join(f'<li><a href="{esc(q["url"].rsplit("/", 1)[-1])}">{esc(q["title"])}</a></li>' for q in rel) + "</ul>"
    hero_path = p.get("image_path", "")
    hero = (f'<figure class="post-hero"><img src="../../{esc(hero_path)}" alt="{esc(p["title"])}" loading="eager" fetchpriority="high" decoding="async"></figure>'
            if re.fullmatch(r"assets/news-images/[a-f0-9]{20}\.(?:jpg|png|webp|gif|svg)", hero_path) else "")
    translation_notice = (
        '<p class="translation-note">यह हिंदी संस्करण अंग्रेज़ी स्रोतों पर आधारित है। मूल रिपोर्टें नीचे पढ़ें।</p>'
        if is_machine_translated(p) else ""
    )
    translation_badge = (
        ' <span class="badge badge-translation">हिंदी संस्करण</span>'
        if is_machine_translated(p) else ""
    )
    crumb_cat = editorial_category_post(p)["category"]
    crumb_info = (cat_index or {}).get((lang, crumb_cat))
    crumb_link = bool(crumb_info and crumb_info["indexable"])  # only an indexable archive appears in the breadcrumb and its schema
    crumbs = (f'<a href="../index.html">{esc(L["home"])}</a>'
              + (f' <span aria-hidden="true">›</span> <a href="../category/{crumb_cat}.html">{esc(cat_label(crumb_cat, lang))}</a>' if crumb_link else ""))
    body = (f'<article class="post"><nav aria-label="breadcrumb">{crumbs}</nav>'
            f'<h1>{esc(p["title"])}</h1>{hero}<p class="meta"><span class="badge">{esc(cat_label(p["category"], lang))}</span>{translation_badge} '
            f'{esc(L["published"])}: <time datetime="{esc(p["published_at"])}">{ist_date(p["published_at"])}</time>'
            + (f' · {esc(L["digest_updated"])}: <time datetime="{esc(p["generated_at"])}">{ist_date(p["generated_at"])}</time>' if parse_date(p.get("generated_at", "")) else '') + '</p>'
            f'{translation_notice}{fs}<h2>{esc(L["each_source"])}</h2><ul>{srcs}</ul>'f'{duplicate_story_signal(sources, lang)}'f'<p class="source-attribution-note">{esc("URL/domain labels are source-type clues, not proof that a page is authentic or that its claims are verified." if lang == "en" else "URL/डोमेन लेबल केवल स्रोत के प्रकार का संकेत हैं; ये पेज की प्रामाणिकता या दावों की पुष्टि नहीं करते।")}</p>'f'<h2>{esc(L["unconfirmed"])}</h2><ul>{unc}</ul>{rl}</article>')
    canonical = f"{cfg['site_url']}/{p['url']}"
    description = digest_description(cfg, p)
    base = cfg["site_url"]
    published_iso = iso_seconds(p["published_at"])
    modified = iso_seconds(p.get("generated_at") or p["published_at"])
    if parse_date(modified) < parse_date(published_iso):
        modified = published_iso
    has_hero = bool(re.fullmatch(r"assets/news-images/[a-f0-9]{20}\.(?:jpg|png|webp|gif|svg)", hero_path))
    section = cat_label(p["category"], lang)
    ld = {
        "@context": "https://schema.org",
        "@graph": [
            org_node(cfg),
            {"@type": "Article", "headline": p["title"][:110], "description": description, "url": canonical,
             "datePublished": published_iso, "dateModified": modified,
             "inLanguage": "hi-IN" if lang == "hi" else "en-IN",
             "articleSection": section,
             "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
             "author": {"@type": "Organization", "name": cfg["site_name"], "url": f"{base}/"},
             "publisher": {"@id": f"{base}/#organization"},
             "isBasedOn": [source["url"] for source in sources],
             "isAccessibleForFree": True,
             "image": [f"{base}/{hero_path}" if has_hero else f"{base}/{DEFAULT_SOCIAL_IMAGE}"]},
            {"@type": "BreadcrumbList", "itemListElement": (
                [{"@type": "ListItem", "position": 1, "name": L["home"], "item": f"{base}/{lang}/"}]
                + ([{"@type": "ListItem", "position": 2, "name": cat_label(crumb_cat, lang), "item": f"{base}/{canon_path(category_path(lang, crumb_cat))}"}] if crumb_link else [])
                + [{"@type": "ListItem", "position": 3 if crumb_link else 2, "name": p["title"], "item": canonical}])}
        ]
    }
    extra = (f'<meta property="article:published_time" content="{esc(published_iso)}">\n'
             f'<meta property="article:modified_time" content="{esc(modified)}">\n'
             f'<meta property="article:section" content="{esc(section)}">\n')
    alternates = article_alternates(p, posts)
    return page(cfg, lang, path, p.get("seo_title") or p["title"], description, body, alternates=alternates, jsonld=ld, og_type="article",
                noindex=not indexable(p, cfg),
                og_image=(f"{base}/{hero_path}" if has_hero else None),
                og_image_alt=p["title"], extra_head=extra)


def sitemap_xml(cfg, posts, market_paths=(), market_day=None, extra_urls=()) -> str:
    base = cfg["site_url"]
    latest_day = max((ist_date(p.get("generated_at") or p["published_at"]) for p in posts if indexable(p, cfg)), default=None)
    urls = [("", latest_day), ("en/", latest_day), ("hi/", latest_day)] + [(f"{l}/{pg}.html", None) for l in LANGS for pg in INFO_PAGES]
    # Callers pass sitemap rows as (path, lastmod) pairs. Wrapping each
    # pair again creates a tuple URL and crashes during URL construction.
    urls += list(market_paths)
    urls += list(extra_urls)
    urls += [(p["url"], ist_date(p.get("generated_at") or p["published_at"])) for p in sorted(posts, key=lambda p: p["url"]) if indexable(p, cfg)]
    rows = []
    image_by_url = {p["url"]: p for p in posts if indexable(p, cfg)}
    for url_path, modified in urls:
        post = image_by_url.get(url_path)
        image_path = (post or {}).get("image_path", "")
        image_markup = ""
        if re.fullmatch(r"assets/news-images/[a-f0-9]{20}\.(?:jpg|png|webp|gif|svg)", image_path):
            image_markup = (f"<image:image><image:loc>{esc(base + '/' + image_path)}</image:loc>"
                            f"<image:title>{esc(post.get('title', '')[:180])}</image:title></image:image>")
        rows.append(f"  <url><loc>{esc(base + '/' + url_path)}</loc>"
                    + (f"<lastmod>{modified}</lastmod>" if modified else "")
                    + image_markup + "</url>\n")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
            + "".join(rows) + "</urlset>\n")



def news_sitemap_xml(cfg, posts, now=None) -> str:
    """Google News sitemap for indexable multi-source stories from the last 48 hours."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    cutoff = now_utc - timedelta(hours=48)
    eligible = []
    for post in posts:
        if not valid_post(post) or not indexable(post, cfg):
            continue
        source_urls = {safe_url(source.get("url")) for source in post.get("sources", [])}
        source_urls.discard(None)
        if len(source_urls) < 2:
            continue
        title = normalize_text(post.get("title", ""))
        summary = tidy(post.get("source_summary") or post.get("summary", ""))
        if not title or CLICKBAIT_RE.search(title) or SPECULATION_RE.search(title + " " + summary):
            continue
        published = parse_date(post.get("published_at", ""))
        if not published or published < cutoff or published > now_utc:
            continue
        eligible.append((published, post))
    eligible.sort(key=lambda item: item[0], reverse=True)
    rows = []
    for published, post in eligible[:1000]:
        language = "hi" if post["lang"] == "hi" else "en"
        rows.append(
            "  <url><loc>" + esc(cfg["site_url"] + "/" + canon_path(post["url"])) + "</loc>"
            "<news:news><news:publication><news:name>" + esc(cfg["site_name"]) +
            "</news:name><news:language>" + language + "</news:language></news:publication>"
            "<news:publication_date>" + esc(published.isoformat(timespec="seconds")) +
            "</news:publication_date><news:title>" + esc(normalize_text(post["title"])) +
            "</news:title></news:news></url>\n"
        )
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
            + "".join(rows) + "</urlset>\n")


def global_intelligence_page(cfg) -> str:
    """Render the premium Global Intelligence Lab page as a separate product surface."""
    base = cfg["site_url"]
    title = "Global Intelligence Lab | Premium Market Research & Strategy"
    desc = ("Premium global market intelligence, competitor analysis and strategic research "
            "for business leaders evaluating Dubai, the United States, India and worldwide opportunities.")
    body = f"""
<div class="global-intelligence gi-reference-layout" data-contact-email="{esc(cfg['contact_email'])}" data-lead-endpoint="{esc(cfg.get('lead_api_url', ''))}">
  <section class="gi-hero gi-reference-hero">
    <div class="gi-hero-copy">
      <p class="gi-pill"><span>♛</span> Global Intelligence Lab</p>
      <h1>See the Market<br><em>Before You Enter It.</em></h1>
      <p class="gi-lead">Get decision-focused market intelligence, competitor analysis and strategic insights for the markets that matter to your business.</p>
      <div class="gi-benefit-row">
        <div><b>▥</b><strong>3D Analytics<br>& Insights</strong></div>
        <div><b>◎</b><strong>Global Market<br>Comparison</strong></div>
        <div><b>♧</b><strong>Evidence-led<br>Research</strong></div>
        <div><b>ϟ</b><strong>Actionable<br>Strategies</strong></div>
      </div>
      <a class="gi-button gi-button-primary gi-main-cta" href="#gi-request-form">Request a Private Research Brief <span>→</span></a>
    </div>
    <div class="gi-visual gi-reference-visual" role="img" aria-label="Illustrative holographic global market globe with USA, Dubai and India opportunity markers">
      <div class="gi-city-skyline gi-skyline-back"></div><div class="gi-city-skyline gi-skyline-front"></div>
      <div class="gi-orbit gi-orbit-one"></div><div class="gi-orbit gi-orbit-two"></div>
      <div class="gi-globe gi-three-globe" aria-hidden="true"><div class="gi-three-globe-stage"></div><div class="gi-globe-shine"></div><span class="gi-globe-fallback"></span></div>
      <div class="gi-map-label gi-label-usa"><span>🇺🇸</span><b>USA</b><small>Market Trends</small></div>
      <div class="gi-map-label gi-label-dubai"><span>🇦🇪</span><b>Dubai</b><small>Business Hub</small></div>
      <div class="gi-map-label gi-label-india"><span>🇮🇳</span><b>India</b><small>Growth Opportunities</small></div>
      <div class="gi-platform"><span></span><span></span><span></span></div>
    </div>
    <form class="gi-request-form gi-hero-form" id="gi-request-form" novalidate>
      <div class="gi-form-trap" aria-hidden="true"><label for="gi-website">Leave this field empty</label><input id="gi-website" name="website" tabindex="-1" autocomplete="off"></div>
      <div class="gi-form-title"><b>▥</b><h2>Request a Research</h2></div>
      <p>Tell us your business requirement and get a customized research proposal.</p>
      <label for="gi-name">Full Name *</label><input id="gi-name" name="name" autocomplete="name" maxlength="120" required placeholder="Your full name">
      <label for="gi-email">Business Email *</label><input id="gi-email" name="email" type="email" autocomplete="email" maxlength="254" required placeholder="you@company.com">
      <label for="gi-company">Company Name</label><input id="gi-company" name="company" autocomplete="organization" maxlength="160" placeholder="Your company">
      <label for="gi-service">Select Research Type</label><select id="gi-service" name="service" maxlength="120" required><option value="">Select Research Type</option><option>Global market intelligence</option><option>Competitor intelligence</option><option>Market entry strategy</option><option>Investment & feasibility</option><option>City & location analysis</option><option>Executive research mandate</option></select>
      <label for="gi-brief">Your Requirement Details...</label><textarea id="gi-brief" name="brief" rows="3" maxlength="4000" required placeholder="Describe your business decision and research needs"></textarea>
      <label class="gi-market-label" for="gi-region">Target Market</label><select id="gi-region" name="region" aria-label="Target market" maxlength="120" required><option value="">Select target market</option><option>Dubai / UAE</option><option>United States</option><option>India</option><option>Dubai vs USA vs India</option><option>Multi-country / Global</option><option>Other</option></select>
      <button class="gi-button gi-button-primary gi-submit" type="submit">Submit Your Inquiry <span>→</span></button>
      <p class="gi-form-note">♙ Your enquiry is sent by email. Please do not include confidential or sensitive information.</p>
      <p class="gi-form-status" id="gi-form-status" role="status" aria-live="polite"></p>
    </form>
  </section>

  <section class="gi-section gi-services-section" id="capabilities">
    <div class="gi-centered-heading"><h2>Our Premium Research Services</h2><p>In-depth analysis. Strategic intelligence. Global advantage.</p></div>
    <div class="gi-capability-grid">
      <article class="gi-capability"><div class="gi-service-art gi-service-globe">🌐 <span>↗</span></div><h3>Global Market<br>Intelligence</h3><p>Country & industry comparisons</p><a href="#gi-request-form">Explore Research →</a></article>
      <article class="gi-capability"><div class="gi-service-art gi-service-chess">♞ <span>♟</span></div><h3>Competitor<br>Intelligence</h3><p>Know your competitors, find market gaps</p><a href="#gi-request-form">Explore Research →</a></article>
      <article class="gi-capability"><div class="gi-service-art gi-service-growth">↗<span>▥</span></div><h3>Market Entry<br>Strategy</h3><p>Plan your expansion with confidence</p><a href="#gi-request-form">Explore Research →</a></article>
      <article class="gi-capability"><div class="gi-service-art gi-service-invest">▤<span>▤</span></div><h3>Investment &<br>Feasibility</h3><p>Analyze risks & opportunities</p><a href="#gi-request-form">Explore Research →</a></article>
      <article class="gi-capability"><div class="gi-service-art gi-service-city">▥<span>⌂</span></div><h3>City & Location<br>Analysis</h3><p>Discover high-potential markets</p><a href="#gi-request-form">Explore Research →</a></article>
      <article class="gi-capability"><div class="gi-service-art gi-service-dashboard">▣<span>▤</span></div><h3>Executive Research<br>Mandate</h3><p>Custom research for strategic decisions</p><a href="#gi-request-form">Explore Research →</a></article>
    </div>
  </section>

  <section class="gi-report-trust-section" id="reports">
    <div class="gi-report-section">
      <div class="gi-report-title-row"><div><h2>▤ <em>Featured Premium Reports</em></h2><p>Real insights. Real business value.</p></div><a href="#gi-request-form">View All Reports →</a></div>
      <div class="gi-report-grid">
        <article class="gi-report-card"><div class="gi-report-art gi-art-global"><span class="gi-report-tag">♛ Premium</span><span class="gi-report-city">DUBAI</span></div><div class="gi-report-copy"><h3>Dubai vs USA vs India</h3><p>Market Comparison Report</p><a href="reports/dubai-usa-india.html">Explore Report →</a></div></article>
        <article class="gi-report-card"><div class="gi-report-art gi-art-city"><span class="gi-report-tag">♛ Premium</span><span class="gi-report-city">PUNE</span></div><div class="gi-report-copy"><h3>Pune Business Opportunity</h3><p>City Intelligence Report</p><a href="reports/pune-business-opportunity.html">Explore Report →</a></div></article>
        <article class="gi-report-card"><div class="gi-report-art gi-art-world"><span class="gi-report-tag">♛ Premium</span><span class="gi-world-map">◉</span></div><div class="gi-report-copy"><h3>Global Market Trends 2026</h3><p>Strategic Outlook Report</p><a href="reports/global-market-outlook.html">Explore Report →</a></div></article>
      </div>
      <p class="gi-concept-note">Report titles shown as premium research concepts; commissioned findings are prepared to a defined scope and evidence base.</p>
    </div>
    <aside class="gi-trust-panel"><h2>♧ Why Choose TrendPulse?</h2><ul><li>Geographic scope defined for each engagement</li><li>Custom data visualizations where suitable</li><li>Source-attributed analysis and stated assumptions</li><li>Confidentiality terms agreed per engagement</li><li>Research scope tailored to your decision</li></ul><div class="gi-trust-foot">◎ <span><b>Built for Business Decisions</b><small>Research briefs for founders, investors and leadership teams</small></span></div></aside>
  </section>

  <footer class="gi-metrics-footer"><div class="gi-footer-brand"><strong>TrendPulse Global Intelligence</strong><span>Independent research briefs shaped around your business decision, target markets and evidence requirements.</span></div></footer>
  <p class="gi-disclaimer">Illustrative page artwork is not a live market-data feed. Geographic coverage, data availability and visualization depth are confirmed in the agreed research scope.</p>
</div>
"""
    graph = {"@context": "https://schema.org", "@graph": [
        org_node(cfg), website_node(cfg),
        {"@type": "WebPage", "name": title, "description": desc,
         "url": f"{base}/intelligence/", "inLanguage": "en",
         "isPartOf": {"@id": f"{base}/#website"},
         "publisher": {"@id": f"{base}/#organization"}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": f"{base}/en/"},
            {"@type": "ListItem", "position": 2, "name": "Global Intelligence Lab", "item": f"{base}/intelligence/"}]}
    ]}
    extra_head = ('<link rel="stylesheet" href="../assets/global-intelligence.css">\n'
                  '<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.module.js","three/":"https://cdn.jsdelivr.net/npm/three@0.128.0/"}}</script>\n'
                  '<script type="module" src="../assets/global-globe.js?v=5"></script>\n'
                  '<script src="../assets/global-intelligence.js" defer></script>\n')
    return page(cfg, "en", "intelligence/index.html", title, desc, body,
                alternates=(), jsonld=graph, active="intelligence", extra_head=extra_head)


def global_intelligence_report_pages(cfg) -> dict:
    """Render report landing pages describing scoped deliverables, not completed research."""
    base = cfg["site_url"]
    reports = [
        ("dubai-usa-india", "Dubai vs USA vs India | Global Market Comparison",
         "A decision-focused comparison for businesses evaluating expansion across the UAE, United States and India.",
         "Founders, investors, family offices and expansion leaders",
         ["Which market best fits the business model and target customer?", "How do operating conditions, customer access and competitive intensity differ?", "What regulatory, cost and execution risks should be validated before entry?"],
         ["Executive decision brief and comparison scorecard", "Country and sector landscape with dated source notes", "Competitor and customer-positioning framework", "Risk register, assumptions and validation checklist", "Recommended next-step research plan"],
         ["Three markets: Dubai / UAE, United States and India", "One agreed industry, customer segment and business model", "Geography, sector and decision criteria confirmed during scoping"],
         "This is a report specification, not a published market finding. Findings, data coverage and recommendations are produced only after a client brief and evidence review."),
        ("pune-business-opportunity", "Pune Business Opportunity | City Intelligence Report",
         "A location and demand assessment for businesses considering a launch, expansion or investment in Pune.",
         "Retail groups, service businesses, real-estate operators and market-entry teams",
         ["Which customer segments and localities warrant deeper investigation?", "What competitor formats and price positions are visible?", "Which demand, access and operating assumptions need field validation?"],
         ["City and locality screening framework", "Competitor mapping template and positioning review", "Customer-segment and demand indicators with source dates", "Opportunity / risk matrix by shortlisted location", "Site-validation checklist and decision brief"],
         ["Pune city and mutually agreed surrounding catchments", "One sector, format or investment thesis", "Locality shortlist and data availability confirmed during scoping"],
         "Locality rankings are not pre-claimed. The commissioned report will distinguish public datasets, estimates, client assumptions and items requiring on-ground validation."),
        ("global-market-outlook", "Global Market Outlook | Strategic Intelligence Report",
         "A tailored strategic outlook connecting global developments to a defined industry and business decision.",
         "Executives, strategy teams, investors and international operators",
         ["Which structural trends could materially affect the selected industry?", "Where are policy, technology, capital and customer shifts emerging?", "What scenarios and early indicators should leadership monitor?"],
         ["Industry trend map and dated evidence register", "Market and policy developments by selected geography", "Opportunity, uncertainty and risk assessment", "Scenario framework and indicators to monitor", "Executive implications and research priorities"],
         ["Geographies selected with the client", "One defined industry or cross-sector question", "Time horizon, decision context and evidence standards agreed in advance"],
         "This page describes a customizable research mandate, not a live forecast or investment recommendation. Any forward-looking assessment will state its assumptions and uncertainty.")
    ]
    files = {}
    for slug, heading, desc, audience, questions, deliverables, scope, note in reports:
        path = "intelligence/reports/" + slug + ".html"
        def list_items(values):
            return "".join("<li>" + esc(value) + "</li>" for value in values)
        body = f"""
<div class="global-intelligence gi-report-detail">
  <nav class="gi-report-breadcrumb" aria-label="Breadcrumb"><a href="../index.html">Global Intelligence Lab</a><span> / </span><span>{esc(heading)}</span></nav>
  <header class="gi-detail-hero"><p class="gi-eyebrow">♛ PREMIUM RESEARCH MANDATE</p><h1>{esc(heading)}</h1>
    <p class="gi-detail-lead">{esc(desc)}</p><p class="gi-detail-audience"><strong>Designed for:</strong> {esc(audience)}</p>
    <a class="gi-button gi-button-primary" href="../index.html#gi-request-form">Request a Private Proposal <span>→</span></a>
  </header>
  <section class="gi-preview-board" aria-label="Illustrative report preview">
    <div class="gi-preview-heading"><div><p class="gi-eyebrow">SAMPLE REPORT EXPERIENCE</p><h2>How your intelligence brief is structured</h2><p>Preview of the analysis format. No market values or rankings are being represented here.</p></div><span class="gi-preview-stamp">FORMAT PREVIEW</span></div>
    <div class="gi-preview-layout">
      <div class="gi-preview-chart">
        <div class="gi-preview-chart-head"><strong>Decision comparison framework</strong><span>Illustrative · not market data</span></div>
        <div class="gi-preview-axis"><span>Research dimensions</span><span>Evidence status</span></div>
        <div class="gi-preview-row"><b>Market demand</b><span class="gi-evidence-track"><i></i></span><em>To assess</em></div>
        <div class="gi-preview-row"><b>Competitive intensity</b><span class="gi-evidence-track"><i></i></span><em>To assess</em></div>
        <div class="gi-preview-row"><b>Operating environment</b><span class="gi-evidence-track"><i></i></span><em>To assess</em></div>
        <div class="gi-preview-row"><b>Execution risk</b><span class="gi-evidence-track"><i></i></span><em>To assess</em></div>
        <div class="gi-preview-foot">Evidence is populated only after scope approval and source validation.</div>
      </div>
      <div class="gi-preview-map">
        <p class="gi-eyebrow">RESEARCH WORKFLOW</p><h3>From question to decision</h3>
        <div class="gi-preview-step"><b>01</b><span><strong>Define</strong><small>Decision, sector and geography</small></span></div>
        <div class="gi-preview-step"><b>02</b><span><strong>Evidence</strong><small>Sources, dates and assumptions</small></span></div>
        <div class="gi-preview-step"><b>03</b><span><strong>Compare</strong><small>Opportunities, gaps and risks</small></span></div>
        <div class="gi-preview-step"><b>04</b><span><strong>Recommend</strong><small>Options and validation actions</small></span></div>
      </div>
    </div>
    <div class="gi-preview-table-wrap"><h3>Example report comparison matrix</h3><table class="gi-preview-table"><thead><tr><th>Decision lens</th><th>Evidence reviewed</th><th>Client output</th></tr></thead><tbody><tr><td>Demand & customer</td><td>Sources and indicators to be validated</td><td>Segment opportunity brief</td></tr><tr><td>Competition</td><td>Competitor set to be defined</td><td>Positioning and gap analysis</td></tr><tr><td>Costs & operations</td><td>Comparable cost inputs to be sourced</td><td>Assumption and risk register</td></tr><tr><td>Market readiness</td><td>Regulatory and execution checks</td><td>Entry decision checklist</td></tr></tbody></table></div>
  </section>
  <div class="gi-detail-grid">
    <section class="gi-detail-panel"><p class="gi-eyebrow">01 / DECISION FRAMEWORK</p><h2>Questions this research is built to answer</h2><ul>{list_items(questions)}</ul></section>
    <section class="gi-detail-panel"><p class="gi-eyebrow">02 / CLIENT DELIVERABLES</p><h2>What your commissioned report can include</h2><ul>{list_items(deliverables)}</ul></section>
    <section class="gi-detail-panel"><p class="gi-eyebrow">03 / RESEARCH SCOPE</p><h2>Defined around your business decision</h2><ul>{list_items(scope)}</ul></section>
    <section class="gi-detail-panel gi-detail-method"><p class="gi-eyebrow">04 / EVIDENCE STANDARD</p><h2>Clear sources. Explicit assumptions.</h2><p>Research scope is agreed before work begins. Evidence is dated and attributed; estimates are labeled; gaps and limitations are made visible. Final depth depends on the agreed brief and available evidence.</p><p class="gi-detail-note">{esc(note)}</p></section>
  </div>
  <section class="gi-detail-cta"><div><p class="gi-eyebrow">PRIVATE CLIENT ENQUIRY</p><h2>Turn your question into a research brief.</h2><p>Share the decision, market and industry you need to evaluate. TrendPulse will use that brief to define a proposed scope and deliverables.</p></div><a class="gi-button gi-button-primary" href="../index.html#gi-request-form">Discuss This Report <span>→</span></a></section>
  <p class="gi-disclaimer">No market statistics, rankings, client results or completed-report claims are presented on this concept page. Research findings are not available until a specific engagement is scoped and completed.</p>
</div>
"""
        graph = {"@context": "https://schema.org", "@type": "WebPage", "name": heading, "description": desc,
                 "url": f"{base}/{path}", "inLanguage": "en", "isPartOf": {"@id": f"{base}/#website"},
                 "publisher": {"@id": f"{base}/#organization"}}
        extra_head = ('<link rel="stylesheet" href="../../assets/global-intelligence.css">\n'
                      '<script src="../../assets/global-intelligence.js" defer></script>\n')
        files[path] = page(cfg, "en", path, heading, desc, body, jsonld=graph,
                           active="intelligence", extra_head=extra_head)
    return files


def business_finance_pages(cfg, posts):
    """Bilingual business and finance hub built only from existing, quality-approved stories."""
    files = {}
    base = cfg["site_url"]
    copy = {
        "en": {
            "title": "Business & Finance Intelligence | TrendPulse India",
            "desc": "Business news, company developments, stock markets, the economy and financial services, with source links and India-focused context.",
            "h1": "Business & Finance Intelligence",
            "lead": "Follow the business decisions, company developments and financial forces shaping India and global markets. Explore source-linked coverage with clear context.",
            "topics": "Explore business and finance",
            "business": "Business & companies",
            "business_text": "Corporate announcements, company developments, earnings and industry news.",
            "markets": "Stock markets & economy",
            "markets_text": "Market developments, economic policy, listed companies and financial trends.",
            "reference": "Daily market reference",
            "reference_text": "Gold, silver, Sensex and Nifty reference data, with freshness notices and historical context.",
            "latest": "Latest business and finance coverage",
            "guide": "How to use this hub",
            "guide_intro": "Start with the topic that matters, check the original reporting, and use market reference pages for dated context rather than treating reference prices as live quotes.",
            "sources_title": "Check the original sources",
            "sources_text": "Open the publisher report and, where relevant, compare it with company announcements or official filings.",
            "market_title": "Understand market references",
            "market_text": "Check the displayed update date and freshness note before relying on gold, silver or index reference data.",
            "standards_title": "Read our editorial standards",
            "standards_text": "See how source links, summaries, corrections and unconfirmed details are handled.",
            "about_link": "About TrendPulse",
            "editorial_link": "Editorial policy",
            "market_link": "Market reference data",
            "empty": "No qualifying business or finance stories are available yet. Check back as new coverage passes our editorial quality checks.",
            "note": "We link readers to original publishers and distinguish reported developments from official filings, company announcements and market data. Reference rates are not live trading quotes or investment advice.",
            "business_link": "Browse business news",
            "markets_link": "Browse market and economy news",
            "reference_link": "View market reference data",
        },
        "hi": {
            "title": "बिज़नेस और वित्तीय इंटेलिजेंस | TrendPulse India",
            "desc": "व्यापार समाचार, कंपनियों के घटनाक्रम, शेयर बाज़ार, अर्थव्यवस्था और वित्तीय सेवाएँ — स्रोत लिंक और भारत-केंद्रित संदर्भ के साथ।",
            "h1": "बिज़नेस और वित्तीय इंटेलिजेंस",
            "lead": "भारत और वैश्विक बाज़ारों को प्रभावित करने वाले कारोबारी फैसलों, कंपनियों के घटनाक्रम और वित्तीय बदलावों को समझें। मूल स्रोतों के लिंक और स्पष्ट संदर्भ के साथ खबरें पढ़ें।",
            "topics": "बिज़नेस और वित्त के विषय",
            "business": "बिज़नेस और कंपनियाँ",
            "business_text": "कंपनी घोषणाएँ, कॉर्पोरेट घटनाक्रम, नतीजे और उद्योग समाचार।",
            "markets": "शेयर बाज़ार और अर्थव्यवस्था",
            "markets_text": "बाज़ार के घटनाक्रम, आर्थिक नीतियाँ, सूचीबद्ध कंपनियाँ और वित्तीय रुझान।",
            "reference": "दैनिक बाज़ार संदर्भ",
            "reference_text": "सोना, चाँदी, सेंसेक्स और निफ्टी के संदर्भ आँकड़े, अपडेट की स्थिति और पुराने रिकॉर्ड के साथ।",
            "latest": "बिज़नेस और वित्त की ताज़ा कवरेज",
            "guide": "इस हब का उपयोग कैसे करें",
            "guide_intro": "पहले अपनी रुचि का विषय चुनें, फिर मूल रिपोर्ट देखें। सोना, चाँदी और सूचकांकों के संदर्भ आँकड़ों को लाइव ट्रेडिंग भाव न मानें; उनकी अपडेट तारीख और स्थिति भी जाँचें।",
            "sources_title": "मूल स्रोतों की जाँच करें",
            "sources_text": "प्रकाशक की मूल रिपोर्ट पढ़ें और जहाँ ज़रूरी हो, कंपनी की घोषणा या आधिकारिक फाइलिंग से तुलना करें।",
            "market_title": "बाज़ार संदर्भ समझें",
            "market_text": "सोना, चाँदी और सूचकांकों के आँकड़ों पर भरोसा करने से पहले उनकी अपडेट तारीख और ताज़गी की सूचना देखें।",
            "standards_title": "संपादकीय मानक पढ़ें",
            "standards_text": "जानें कि स्रोत लिंक, सारांश, सुधार और अपुष्ट जानकारी को कैसे संभाला जाता है।",
            "about_link": "TrendPulse के बारे में",
            "editorial_link": "संपादकीय नीति",
            "market_link": "बाज़ार संदर्भ आँकड़े",
            "empty": "अभी गुणवत्ता-जाँच पास करने वाली बिज़नेस या वित्तीय खबरें उपलब्ध नहीं हैं। नई कवरेज आने पर फिर देखें।",
            "note": "हम पाठकों को मूल प्रकाशकों की रिपोर्ट तक पहुँचाते हैं और खबरों को आधिकारिक फाइलिंग, कंपनी घोषणाओं तथा बाज़ार आँकड़ों से अलग रखते हैं। संदर्भ दरें लाइव ट्रेडिंग भाव या निवेश सलाह नहीं हैं।",
            "business_link": "बिज़नेस खबरें देखें",
            "markets_link": "बाज़ार और अर्थव्यवस्था की खबरें देखें",
            "reference_link": "बाज़ार संदर्भ आँकड़े देखें",
        },
    }
    finance_terms = (
        "stock", "share", "market", "econom", "finance", "financial", "bank", "sebi", "ipo",
        "earning", "revenue", "profit", "invest", "rupee", "rbi", "tax", "trade", "industry",
        "corporate", "company", "companies", "budget", "inflation", "epfo", "pension", "waaree",
        "premier energies", "hdfc", "nifty", "sensex", "gold", "silver", "व्यापार", "शेयर",
        "बाज़ार", "अर्थव्यवस्था", "वित्त", "बैंक", "सेबी", "आईपीओ", "निवेश", "कंपनी", "मुनाफा",
        "महंगाई", "बजट", "सोना", "चाँदी", "निफ्टी", "सेंसेक्स", "ईपीएफओ",
    )
    for lang in LANGS:
        c = copy[lang]
        path = f"{lang}/business-finance.html"
        latest = []
        for original in posts:
            if original.get("lang") != lang:
                continue
            post = editorial_category_post(original)
            story_text = " ".join(str(post.get(key, "")) for key in ("title", "summary", "content")).casefold()
            if (post.get("category") in ("business", "markets") and indexable(post, cfg)
                    and any(term in story_text for term in finance_terms)):
                latest.append(post)
        latest.sort(key=lambda p: p.get("published_at", ""), reverse=True)
        latest = latest[:6]
        available_categories = category_groups(cfg, posts)
        business_href = "category/business.html" if (lang, "business") in available_categories else "../en/category/business.html"
        # The dedicated markets reference page exists even when no market-news category archive does.
        markets_href = "markets.html"
        topic_cards = (
            f'<article class="card"><h2>{esc(c["business"])}</h2><p>{esc(c["business_text"])}</p>'
            f'<a class="more" href="{business_href}">{esc(c["business_link"])}</a></article>'
            f'<article class="card"><h2>{esc(c["markets"])}</h2><p>{esc(c["markets_text"])}</p>'
            f'<a class="more" href="{markets_href}">{esc(c["markets_link"])}</a></article>'
            f'<article class="card"><h2>{esc(c["reference"])}</h2><p>{esc(c["reference_text"])}</p>'
            f'<a class="more" href="markets.html">{esc(c["reference_link"])}</a></article>'
        )
        story_cards = "".join(card(p, "../", True) for p in latest)
        if not story_cards:
            story_cards = f'<p class="empty">{esc(c["empty"])}</p>'
        guide_cards = (
            f'<article class="card"><h3>{esc(c["sources_title"])}</h3><p>{esc(c["sources_text"])}</p><a class="more" href="editorial.html">{esc(c["editorial_link"])}</a></article>'
            f'<article class="card"><h3>{esc(c["market_title"])}</h3><p>{esc(c["market_text"])}</p><a class="more" href="markets.html">{esc(c["market_link"])}</a></article>'
            f'<article class="card"><h3>{esc(c["standards_title"])}</h3><p>{esc(c["standards_text"])}</p><a class="more" href="about.html">{esc(c["about_link"])}</a></article>'
        )
        body = (
            '<article class="country-page business-finance-hub">'
            f'<header class="country-hub-hero"><p class="country-hub-kicker">TRENDPULSE INDIA · INTELLIGENCE</p>'
            f'<h1>{esc(c["h1"])}</h1><p>{esc(c["lead"])}</p></header>'
            f'<section aria-labelledby="business-finance-topics"><h2 id="business-finance-topics">{esc(c["topics"])}</h2>'
            f'<div class="grid">{topic_cards}</div></section>'
            f'<section aria-labelledby="business-finance-guide"><h2 id="business-finance-guide">{esc(c["guide"])}</h2><p>{esc(c["guide_intro"])}</p>'
            f'<div class="grid">{guide_cards}</div></section>'
            f'<section aria-labelledby="business-finance-latest"><h2 id="business-finance-latest">{esc(c["latest"])}</h2>'
            f'<div class="grid">{story_cards}</div></section>'
            f'<p class="notice">{esc(c["note"])}</p></article>'
        )
        item_urls = [{"@type": "ListItem", "position": i, "url": f'{base}/{p["url"]}'} for i, p in enumerate(latest, 1)]
        graph = {"@context": "https://schema.org", "@graph": [
            org_node(cfg), website_node(cfg),
            {"@type": "CollectionPage", "name": c["title"], "description": c["desc"],
             "url": f"{base}/{path}", "inLanguage": "hi-IN" if lang == "hi" else "en-IN",
             "isPartOf": {"@id": f"{base}/#website"},
             "mainEntity": {"@type": "ItemList", "numberOfItems": len(latest), "itemListElement": item_urls}},
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": T[lang]["home"], "item": f"{base}/{lang}/"},
                {"@type": "ListItem", "position": 2, "name": c["h1"], "item": f"{base}/{path}"}]},
        ]}
        files[path] = page(cfg, lang, path, c["title"], c["desc"], body,
                           [("en", "en/business-finance.html"), ("hi", "hi/business-finance.html")],
                           active="business_finance", jsonld=graph)
    return files


def render_site(root, cfg, posts, write=True, now=None) -> dict:
    """Return {relative_path: content}; write only changed files when write=True."""
    posts = sorted([p for p in posts if valid_post(p)], key=lambda p: p["published_at"])
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    category_files, cat_index, category_urls = category_pages(cfg, posts, now)
    files = {"index.html": list_page(cfg, "all", posts, "index.html", [("en", "en/index.html"), ("hi", "hi/index.html"), ("x-default", "index.html")], now=now, cat_index=cat_index)}
    files["en/index.html"] = list_page(cfg, "en", posts, "en/index.html", [("en", "en/index.html"), ("hi", "hi/index.html"), ("x-default", "index.html")], now=now, cat_index=cat_index)
    files["hi/index.html"] = list_page(cfg, "hi", posts, "hi/index.html", [("en", "en/index.html"), ("hi", "hi/index.html"), ("x-default", "index.html")], now=now, cat_index=cat_index)
    files["intelligence/index.html"] = global_intelligence_page(cfg)
    files.update(global_intelligence_report_pages(cfg))
    files.update(category_files)
    business_finance_files = business_finance_pages(cfg, posts)
    files.update(business_finance_files)
    for lang in LANGS:
        for pg in INFO_PAGES:
            title, desc, parts = INFO[lang][pg]
            body = f'<article class="post"><h1>{esc(title)}</h1>' + "".join(parts).format(email=esc(cfg["contact_email"])) + "</article>"
            path = f"{lang}/{pg}.html"
            files[path] = page(cfg, lang, path, title, desc, body,
                               [("en", f"en/{pg}.html"), ("hi", f"hi/{pg}.html")], active="about" if pg == "about" else "")
    for p in posts:
        files[p["url"]] = article_page(cfg, p, posts, cat_index)
    market = load_market(Path(root) / MARKET_FILE)
    market_files = market_pages(cfg, market, posts, now)
    files.update(market_files)
    has_market = any(market["series"].get(i) for i in MARKET_IDS)
    market_day = max((r["date"] for i in MARKET_IDS for r in market["series"].get(i, [])[-1:]), default=None)
    for lang in LANGS:
        files[f"{lang}/feed.xml"] = rss_xml(cfg, posts, lang)
    country_files = country_pages(cfg, posts, now)
    country_files.update(trend_pages(cfg, posts, now))
    files.update(country_files)
    latest_day = max((ist_date(p.get("generated_at") or p["published_at"]) for p in posts if indexable(p, cfg)), default=None)
    country_urls = [(path, latest_day) for path, html in sorted(country_files.items()) if "noindex" not in html.split("</head>")[0]]
    finance_posts = [p for p in posts if p.get("category") in ("business", "markets") and indexable(p, cfg)]
    finance_lastmod = max((ist_date(p.get("generated_at") or p["published_at"]) for p in finance_posts), default=latest_day)
    country_urls.extend((f"{lang}/business-finance.html", finance_lastmod) for lang in LANGS)
    country_urls.append(("intelligence/", now.date().isoformat()))
    market_urls = [(path, market_day) for path, html in sorted(market_files.items()) if "noindex" not in html.split("</head>")[0]]
    files["sitemap.xml"] = sitemap_xml(cfg, posts, market_urls, market_day, country_urls + category_urls + [(('intelligence/reports/' + slug + '.html'), now.date().isoformat()) for slug in ('dubai-usa-india', 'pune-business-opportunity', 'global-market-outlook')] + [('en/explainers/uk-civil-service-pension-crisis.html', '2026-12-26')])
    files["news-sitemap.xml"] = news_sitemap_xml(cfg, posts, now=now)
    files["robots.txt"] = f"User-agent: *\nAllow: /\n\nSitemap: {cfg['site_url']}/sitemap.xml\nSitemap: {cfg['site_url']}/news-sitemap.xml\n"
    files[BUILD_INFO] = _build_info(now)
    if write:
        root_path = Path(root)
        stored = stored_build_time(root_path)
        visible_change = any(not (root_path / rel).exists() or (root_path / rel).read_text(encoding="utf-8") != content
                             for rel, content in files.items() if rel != BUILD_INFO)
        if stored and not visible_change:
            files[BUILD_INFO] = _build_info(stored)  # nothing visible changed: keep the stamp so idle runs make no commit
        # Category archives are generated from the current indexable story set.
        # When a story loses indexability (for example, its digest is flagged for
        # refresh), an old archive can otherwise survive on disk and keep linking
        # to that noindex article even though category_pages() no longer emits it.
        category_archive = re.compile(r"^(?:en|hi)/category/[a-z]+(?:-\d+)?\.html$")
        expected_category_archives = {
            rel for rel in files if category_archive.fullmatch(rel)
        }
        for lang in LANGS:
            category_dir = root_path / lang / "category"
            if category_dir.is_dir():
                for stale in category_dir.glob("*.html"):
                    rel = stale.relative_to(root_path).as_posix()
                    if category_archive.fullmatch(rel) and rel not in expected_category_archives:
                        stale.unlink()
        for rel, content in files.items():
            f = root_path / rel
            if not f.exists() or f.read_text(encoding="utf-8") != content:
                atomic_write(f, content)
    return files


def _build_info(moment) -> str:
    return json.dumps({"generated_at": moment.replace(microsecond=0).isoformat()}, indent=2) + "\n"


def stored_build_time(root):
    """The clock the committed pages were rendered with, or None when unknown."""
    try:
        data = json.loads((Path(root) / BUILD_INFO).read_text(encoding="utf-8"))
        return parse_date(data.get("generated_at", ""))
    except (OSError, ValueError, AttributeError):
        return None


def check_generated(root, now=None) -> bool:
    root = Path(root)
    cfg = load_config(root / "config.json")
    posts = load_posts(root / "posts.json")["posts"]
    now = now or stored_build_time(root) or datetime.now(timezone.utc)
    ok = True
    for rel, content in render_site(root, cfg, posts, write=False, now=now).items():
        f = root / rel
        if not f.exists() or f.read_text(encoding="utf-8") != content:
            log.error("generated file out of date: %s", rel); ok = False
    return ok


def build_site(root, dest) -> None:
    root, dest = Path(root), Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in ("index.html", "sitemap.xml", "news-sitemap.xml", "robots.txt"):
        shutil.copy2(root / name, dest / name)
    for d in ("en", "hi", "assets", "intelligence"):
        source = root / d
        if source.is_dir():
            shutil.copytree(source, dest / d)


# ---------------------------------------------------------------- pipeline
def collect(cfg, fetcher, stats) -> list:
    """Fetch independent RSS hosts concurrently while serialising requests per host.

    Results are consumed in configured feed order so candidate ranking and tests
    stay deterministic. A failing source is isolated and cannot abort the batch.
    """
    feeds = [f for f in cfg["feeds"] if f.get("enabled", True)]
    stats.setdefault("feed_health", [])
    out = []
    host_locks = {}
    host_blocked = {}
    lock_guard = Lock()

    def fetch_one(feed):
        url = feed["url"]
        host = host_of(url).casefold()
        with lock_guard:
            host_lock = host_locks.setdefault(host, Lock())
        # Avoid bursts against one publisher/aggregator while allowing unrelated
        # publishers (including native Hindi sources) to progress in parallel.
        # If a host is rate-limiting or unavailable, skip its remaining feeds for
        # this run; otherwise dozens of sibling Google News URLs can consume the
        # workflow timeout while direct publishers wait for their turn.
        with host_lock:
            if host in host_blocked:
                raise FetchError(f"host temporarily suppressed after HTTP {host_blocked[host]}")
            try:
                data = fetcher(url)
            except Exception as e:
                message = str(e)
                if "HTTP Error 429" in message:
                    host_blocked[host] = "429"
                elif "HTTP Error 503" in message:
                    host_blocked[host] = "503"
                raise
        return parse_feed(data, feed)

    max_workers = max(1, min(int(cfg.get("feed_fetch_workers", 6) or 1), 8, len(feeds) or 1))
    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="rss-feed") as pool:
        futures = [pool.submit(fetch_one, feed) for feed in feeds]
        for feed, future in zip(feeds, futures):
            name = feed.get("name", feed["url"])
            health = {
                "name": name,
                "lang": feed.get("lang", ""),
                "market": feed.get("market", "IN"),
                "category": feed.get("category", ""),
                "status": "ok",
                "parsed_items": 0,
                "candidate_items": 0,
            }
            try:
                items = future.result()
                health["parsed_items"] = len(items)
                health["candidate_items"] = len(items)
                stats["feeds_ok"] += 1
                if items:
                    log.info(
                        "feed ok [%s] market=%s lang=%s category=%s parsed_items=%d",
                        name, health["market"], health["lang"], health["category"], len(items),
                    )
                else:
                    health["status"] = "empty"
                    stats["feeds_empty"] = stats.get("feeds_empty", 0) + 1
                    log.warning(
                        "feed empty [%s] market=%s lang=%s category=%s",
                        name, health["market"], health["lang"], health["category"],
                    )
            except (FetchError, FeedError) as e:
                stats["feeds_failed"] += 1
                health["status"] = "failed"
                health["error_type"] = type(e).__name__
                log.warning("feed failed [%s]: %s", name, e)
                items = []
            except Exception as e:
                stats["feeds_failed"] += 1
                health["status"] = "failed"
                health["error_type"] = type(e).__name__
                log.exception("unexpected error in feed %s: %s", name, e)
                items = []
            stats["feed_health"].append(health)
            # Preserve configured order even though network requests overlap.
            if items:
                # Appending happens in this coordinator thread, never in workers.
                out.extend(items)
    stats["all_feeds_failed"] = bool(feeds) and stats["feeds_ok"] == 0
    return out


def image_search_terms(title: str, limit=7) -> str:
    """Build a compact image query from English or Hindi headline keywords."""
    stop = {
        "the", "and", "for", "with", "from", "after", "before", "over", "under", "into",
        "this", "that", "what", "when", "where", "who", "will", "has", "have", "was",
        "were", "are", "its", "their", "about", "india", "latest", "update", "live",
        "news", "report", "says", "said", "today",
        "और", "तथा", "के", "की", "का", "को", "में", "से", "पर", "है", "हैं",
        "था", "थी", "थे", "लिए", "एक", "यह", "इस", "उस", "बाद", "आज", "क्या",
        "कब", "कहां", "कहाँ", "भारत", "ताजा", "ताज़ा", "खबर", "ख़बर", "अपडेट",
    }
    # Match the project's tokenizer: retain Devanagari combining vowel marks too.
    words, current = [], []
    for char in normalize_text(title).casefold():
        if unicodedata.category(char)[0] in "LMN":
            current.append(char)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    words = [word for word in words if len(word) > 2 and word not in stop]
    return " ".join(words[:limit])


def find_commons_image(title: str, timeout=8):
    """Find a headline-matched Wikimedia Commons image with an explicit free license."""
    query = image_search_terms(title)
    if not query:
        return None
    params = {"action": "query", "format": "json", "generator": "search", "gsrnamespace": "6", "gsrsearch": query, "gsrlimit": "8", "prop": "imageinfo", "iiprop": "url|extmetadata", "iiurlwidth": "640"}
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TrendPulseIndia/1.0 (https://trendpulseindia.com; image lookup)"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read(1500000).decode("utf-8"))
        ranked = []
        for page in payload.get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            license_name = normalize_text((meta.get("LicenseShortName") or {}).get("value", ""))
            if not re.search(r"CC0|CC BY(?:-SA)?(?:\s|$)|Public domain|GPL|FAL", license_name, re.I):
                continue
            image_url = safe_url(info.get("thumburl") or info.get("url") or "")
            source_url = safe_url(info.get("descriptionurl") or "")
            if not image_url or not source_url:
                continue
            relevance = jaccard(tokens(query), tokens(page.get("title", "").removeprefix("File:")))
            if relevance < 0.12:
                continue
            artist = normalize_text((meta.get("Artist") or {}).get("value", ""))
            artist = normalize_text(re.sub(r"<[^>]+>", " ", artist))[:180]
            ranked.append((relevance, {"image_url": image_url, "image_source": source_url, "image_license": license_name, "image_credit": artist or "Wikimedia Commons contributor"}))
        return max(ranked, key=lambda item: item[0])[1] if ranked else None
    except Exception as exc:
        log.debug("Commons image lookup failed for %r: %s", title[:100], exc)
        return None


def find_publisher_image(post, cfg):
    """Extract the publisher's own OpenGraph/Twitter image from a story source."""
    for source in post.get("sources", [])[:3]:
        source_url = safe_url(source.get("url", ""))
        if not source_url:
            continue
        try:
            target = embedded_source_url(source_url) if host_of(source_url).casefold().startswith("news.google.") else source_url
            final_url, raw = fetch_source_page(target or source_url, timeout=min(cfg.get("timeout_seconds", 8), 5))
            parser = _MetaDescription()
            parser.feed(raw.decode("utf-8", errors="replace"))
            if parser.images:
                return {"image_url": parser.images[0], "image_source": final_url,
                        "image_credit": normalize_text(source.get("publisher", "")) or host_of(final_url)}
            if host_of(final_url).casefold().startswith("news.google."):
                publisher_link = next((link.get("url") for link in parser.links
                                       if safe_url(link.get("url", ""))
                                       and not host_of(link.get("url", "")).casefold().endswith("google.com")), "")
                if publisher_link:
                    publisher_url, publisher_raw = fetch_source_page(publisher_link, timeout=min(cfg.get("timeout_seconds", 8), 5))
                    publisher_parser = _MetaDescription()
                    publisher_parser.feed(publisher_raw.decode("utf-8", errors="replace"))
                    if publisher_parser.images:
                        return {"image_url": publisher_parser.images[0], "image_source": publisher_url,
                                "image_credit": normalize_text(source.get("publisher", "")) or host_of(publisher_url)}
        except Exception as exc:
            log.debug("publisher image lookup failed for %s: %s", host_of(source_url), exc)
    return None


def cache_image(root, image_url, timeout=8):
    """Download a safe image to the repository so pages never hotlink publishers."""
    image_url = safe_url(image_url)
    if not image_url:
        return ""
    try:
        request = urllib.request.Request(image_url, headers={"User-Agent": "TrendPulseIndia/1.0 (+https://trendpulseindia.com)"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].casefold()
            data = response.read(1500001)
        if len(data) < 256 or len(data) > 1500000:
            return ""
        signatures = [(b"\xff\xd8\xff", ".jpg", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", ".png", "image/png"), (b"RIFF", ".webp", "image/webp"), (b"GIF8", ".gif", "image/gif")]
        extension = ""
        for signature, suffix, expected_type in signatures:
            if data.startswith(signature) and content_type == expected_type:
                extension = suffix
                break
        if extension == ".webp" and data[8:12] != b"WEBP":
            extension = ""
        if not extension:
            return ""
        digest = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:20]
        relative = f"assets/news-images/{digest}{extension}"
        target = Path(root) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(data)
        return relative
    except Exception as exc:
        log.debug("could not cache image %s: %s", host_of(image_url), exc)
        return ""


def generate_fallback_thumbnail(post, root):
    """Create a branded, per-story SVG thumbnail when no trustworthy photo exists."""
    title = normalize_text(post.get("title", "")) or "TrendPulse India"
    category = normalize_text(post.get("category", "trending")).casefold()
    palette = {"india": ("#102a43", "#f97316"), "world": ("#172554", "#38bdf8"),
        "business": ("#052e16", "#4ade80"), "technology": ("#1e1b4b", "#a78bfa"),
        "entertainment": ("#4a044e", "#f0abfc"), "sports": ("#7c2d12", "#fb923c"),
        "science": ("#164e63", "#67e8f9"), "health": ("#14532d", "#86efac"),
        "trending": ("#172554", "#f97316")}
    background, accent = palette.get(category, palette["trending"])
    words, lines, line = title.split(), [], ""
    for word in words:
        candidate = (line + " " + word).strip()
        if len(candidate) > 34 and line:
            lines.append(line); line = word
        else:
            line = candidate
        if len(lines) == 3:
            break
    if line and len(lines) < 4:
        lines.append(line)
    if len(lines) == 4 and len(" ".join(words)) > sum(map(len, lines)) + 4:
        lines[-1] = lines[-1][:31] + "…"
    tspans = "".join(f'<tspan x="110" dy="{0 if i == 0 else 76}">{esc(v)}</tspan>' for i, v in enumerate(lines[:4]))
    label = esc(cat_label(category, post.get("lang", "hi")))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="675" viewBox="0 0 1200 675">'
        f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{background}"/><stop offset="1" stop-color="#0b1220"/></linearGradient></defs>'
        '<rect width="1200" height="675" fill="url(#bg)"/>'
        f'<rect x="72" y="72" width="8" height="530" rx="4" fill="{accent}"/>'
        '<text x="110" y="145" fill="#cbd5e1" font-family="Noto Sans Devanagari, Noto Sans, sans-serif" font-size="28" letter-spacing="3">TRENDPULSE INDIA</text>'
        f'<text x="110" y="290" fill="#ffffff" font-family="Noto Sans Devanagari, Noto Sans, sans-serif" font-size="54" font-weight="700">{tspans}</text>'
        f'<text x="110" y="610" fill="{accent}" font-family="Noto Sans Devanagari, Noto Sans, sans-serif" font-size="26">{label}</text></svg>')
    digest = hashlib.sha256(post.get("id", title).encode("utf-8")).hexdigest()[:20]
    relative = f"assets/news-images/{digest}.svg"
    target = Path(root) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(svg, encoding="utf-8")
    post["image_path"] = relative
    post["image_kind"] = "generated-fallback"
    return relative


def backfill_missing_images(posts, cfg, root, limit=12):
    """Cache relevant, non-reused article images fairly across languages."""
    updated = 0
    attempts = 0
    now = datetime.now(timezone.utc)

    # Feed aggregators sometimes expose one generic Google News logo as the
    # thumbnail for dozens of unrelated stories. A repeated URL/path is not a
    # trustworthy article image: invalidate it and retry from publisher pages
    # or Commons instead of permanently caching the same graphic.
    url_counts, path_counts = {}, {}
    for post in posts:
        url = safe_url(post.get("image_url", ""))
        path = post.get("image_path", "")
        if url:
            url_counts[url] = url_counts.get(url, 0) + 1
        if path:
            path_counts[path] = path_counts.get(path, 0) + 1
    reused_urls = {url for url, count in url_counts.items() if count > 1}
    reused_paths = {path for path, count in path_counts.items() if count > 1}
    for post in posts:
        url = safe_url(post.get("image_url", ""))
        path = post.get("image_path", "")
        if url in reused_urls:
            post["image_url"] = ""
        if path in reused_paths or url in reused_urls:
            post.pop("image_path", None)
            post["image_lookup_version"] = 1
            post.pop("image_lookup_attempted_at", None)

    eligible = []
    for post in posts:
        if post.get("image_path"):
            continue
        attempted_at = parse_date(post.get("image_lookup_attempted_at", ""))
        if post.get("image_lookup_version") == 2 and attempted_at and now - attempted_at < timedelta(days=7):
            continue
        eligible.append(post)

    # Keep newest-first ordering within each language, but alternate languages
    # before applying the per-run limit. This prevents a large English backlog
    # from consuming every image lookup slot on every scheduled run.
    eligible.sort(key=lambda item: item.get("published_at", ""), reverse=True)
    groups = {}
    for post in eligible:
        groups.setdefault(post.get("lang", "en"), []).append(post)
    ordered = []
    preferred = [lang for lang in ("en", "hi") if lang in groups]
    preferred.extend(lang for lang in groups if lang not in preferred)
    while any(groups[lang] for lang in preferred):
        for lang in preferred:
            if groups[lang]:
                ordered.append(groups[lang].pop(0))

    for post in ordered[:max(0, limit)]:
        attempts += 1
        image_url = safe_url(post.get("image_url", ""))
        local_path = cache_image(root, image_url, timeout=min(cfg.get("timeout_seconds", 8), 8)) if image_url else ""
        if not local_path:
            publisher_match = find_publisher_image(post, cfg)
            if publisher_match:
                candidate_url = safe_url(publisher_match.get("image_url", ""))
                if candidate_url and candidate_url not in reused_urls:
                    post.update(publisher_match)
                    image_url = candidate_url
                    local_path = cache_image(root, image_url, timeout=min(cfg.get("timeout_seconds", 8), 8))
        if not local_path:
            # Translated Hindi posts retain the original English headline for a
            # more useful image search. Native Hindi headlines use Unicode terms.
            search_title = post.get("image_search_title", "")
            if not search_title:
                search_title = next(
                    (source.get("title", "") for source in post.get("sources", [])
                     if latin_ratio(source.get("title", "")) >= 0.60),
                    post.get("title", ""),
                )
            match = find_commons_image(search_title, timeout=min(cfg.get("timeout_seconds", 8), 8))
            if match:
                post.update(match)
                image_url = safe_url(post.get("image_url", ""))
                local_path = cache_image(root, image_url, timeout=min(cfg.get("timeout_seconds", 8), 8))
        post["image_lookup_attempted_at"] = now.isoformat()
        post["image_lookup_version"] = 2
        if local_path:
            post["image_path"] = local_path
            updated += 1
            log.info("cached thumbnail for %s", post.get("id"))
    # Ensure every Hindi archive item has a visual, even when no real photo is retrievable.
    for post in posts:
        if post.get("lang") == "hi" and not post.get("image_path"):
            generate_fallback_thumbnail(post, root)
            updated += 1
    return updated, attempts



def run(root, fetcher=None, now=None, render_only=False, dry_run=False, refresh_only=False, queue_only=False, fast_publish=False) -> dict:
    root = Path(root)
    cfg = load_config(root / "config.json")
    if fast_publish:
        # Dedicated breaking-news lane: only a bounded set of fresh trend, trusted
        # publisher and primary market/regulator feeds. Keep heavy backfills out.
        allowed = set(cfg.get("fast_publish_feed_names", []))
        cfg["feeds"] = [f for f in cfg.get("feeds", []) if f.get("enabled", True) and f.get("name") in allowed]
        if not cfg["feeds"]:
            raise ConfigError("fast_publish_feed_names did not match any enabled feeds")
        cfg["max_new_posts_per_run"] = min(int(cfg.get("max_new_posts_per_run", 2)), 2)
        # Keep the five-minute lane bounded while enriching a meaningful shortlist.
        # Each publisher-page fetch has a strict 5-second timeout; 24 candidates
        # improve the chance of finding publishable source-backed stories without
        # relaxing freshness, corroboration, or editorial quality gates.
        cfg["max_enrich_candidates_per_run"] = 24
        cfg["max_refresh_attempts_per_run"] = 0
        cfg["image_backfill_per_run"] = 0
        cfg["max_age_hours"] = min(int(cfg.get("max_age_hours", 6)), 6)
        cfg["timeout_seconds"] = min(int(cfg.get("timeout_seconds", 8)), 8)
        cfg["retries"] = min(int(cfg.get("retries", 1)), 1)
        cfg["retry_backoff_seconds"] = min(int(cfg.get("retry_backoff_seconds", 1)), 1)
        cfg["max_hindi_translation_candidates_per_run"] = 0
    if queue_only:
        # The optional review scanner is intentionally separate from publishing.
        cfg["approval_mode"] = True
        cfg["feeds"] = [
            feed for feed in cfg.get("feeds", [])
            if feed.get("enabled", True)
            and "trends.google.com/trending/rss" in feed.get("url", "")
        ]
    now = now or datetime.now(timezone.utc)
    live_fetcher = fetcher is None
    fetcher = fetcher or (lambda u: fetch_url(u, cfg["timeout_seconds"], cfg["retries"], cfg["retry_backoff_seconds"]))
    posts_doc, pub_doc = load_posts(root / "posts.json"), load_published(root / "published.json")
    stats = {"queued_for_review": 0, "feeds_ok": 0, "feeds_failed": 0, "candidates": 0, "published": [], "rejected": [], "duplicates": 0,
             "errors": 0, "all_feeds_failed": False, "candidate_markets": {}, "published_markets": {}, "market_outcomes": {}, "feed_health": [], "feeds_empty": 0,
             "geo_signals_added": 0, "clustered_candidates": 0,
             "enriched_candidates": 0, "enriched_candidates_by_market": {}, "enrichment_diagnostics_by_language": {}}
    new_posts, queue = [], []
    if not render_only and not refresh_only:
        cands = collect(cfg, fetcher, stats)
        if not stats["all_feeds_failed"]:
            for c in cands:
                c["score"] = score(c, cfg, now)
        # Translate only a bounded, market-balanced shortlist. Translating every
        # English RSS item made each scheduled run spend minutes on stories that
        # could never be published in this batch.
        translated = []
        # The 15-minute radar focuses on country-level trend discovery. The
        # regular two-hour Auto Blog run retains the existing Hindi translation
        # and bilingual editorial-review flow.
        translation_sources = [] if queue_only or fast_publish else hindi_translation_sources(
            cands, cfg.get("max_hindi_translation_candidates_per_run", 24)
        )
        for source_candidate in translation_sources:
            try:
                hindi_candidate = translate_candidate_to_hindi(source_candidate, cfg)
                if hindi_candidate:
                    translated.append(hindi_candidate)
            except Exception as exc:
                log.warning("local Hindi translation skipped for %s: %s", source_candidate.get("title", "")[:90], exc)
        cands.extend(translated)
        before_cluster = len(cands)
        cands = cluster_candidates(cands, cfg)
        stats["clustered_candidates"] = before_cluster - len(cands)
        stats["translated_hindi_candidates"] = len(translated)
        stats["translation_candidates_considered"] = len(translation_sources)
        stats["candidates"] = len(cands)
        for candidate in cands:
            market = candidate.get("market", "IN")
            stats["candidate_markets"][market] = stats["candidate_markets"].get(market, 0) + 1
        if not stats["all_feeds_failed"]:
            for c in cands:
                c["score"] = score(c, cfg, now)
            known = known_entries(posts_doc, pub_doc)
            enrichment_ids = enrichment_shortlist(cands, cfg) if live_fetcher else set()
            for c in balanced_candidates(cands):
                if len(new_posts) >= cfg["max_new_posts_per_run"]:
                    break
                record_market_outcome(stats, c.get("market", "IN"), "considered")
                try:
                    duplicate = is_duplicate(c, known, cfg["duplicate_similarity"])
                    if live_fetcher and id(c) in enrichment_ids and not duplicate:
                        enrichment_diagnostics = {}
                        enrich_candidate_summary(c, cfg, max_sources=(2 if fast_publish else 5), diagnostics=enrichment_diagnostics)
                        language = c.get("lang", "en")
                        language_diagnostics = stats["enrichment_diagnostics_by_language"].setdefault(language, {})
                        for key, value in enrichment_diagnostics.items():
                            language_diagnostics[key] = language_diagnostics.get(key, 0) + value
                        c["score"] = score(c, cfg, now)
                        stats["enriched_candidates"] += 1
                        market = c.get("market", "IN")
                        by_market = stats["enriched_candidates_by_market"]
                        by_market[market] = by_market.get(market, 0) + 1
                    reasons = check_quality(c, cfg, now)
                    if fast_publish and not fast_publish_has_corroboration(c):
                        reasons = sorted(set(reasons + ["insufficient_independent_sources"]))
                    # Hindi machine translations may publish automatically after the
                    # same freshness, source, language, duplicate and substance checks as native posts.
                    if requires_hindi_editorial_review(c, cfg):
                        # Google News can localize English headlines into Hindi without
                        # marking the item as machine-translated. Require a human check.
                        review_reasons = sorted(set(reasons + ["hindi_aggregator_editorial_review"]))
                        if len(queue) < cfg.get("max_review_items_per_run", 20) and not duplicate:
                            queue.append(review_item(c, now, review_reasons))
                        stats["rejected"].append({"title": c["title"], "reasons": review_reasons})
                        record_market_outcome(stats, c.get("market", "IN"), "review_only", review_reasons)
                        continue
                    hindi_script_reasons = hindi_editorial_script_reasons(c)
                    if hindi_script_reasons:
                        # Hold suspicious Hindi-labelled copy for a bounded human review;
                        # do not rewrite or silently publish it.
                        review_reasons = sorted(set(reasons + hindi_script_reasons))
                        if len(queue) < cfg.get("max_review_items_per_run", 20) and not duplicate:
                            queue.append(review_item(c, now, review_reasons))
                        stats["rejected"].append({"title": c["title"], "reasons": review_reasons})
                        record_market_outcome(stats, c.get("market", "IN"), "review_only", review_reasons)
                        continue
                    if reasons:
                        if (set(reasons).issubset({"insufficient_value", "article_below_minimum_length"})
                                and len(queue) < cfg.get("max_review_items_per_run", 20)
                                and not duplicate):
                            queue.append(review_item(c, now, reasons))  # bounded queue for human review
                        stats["rejected"].append({"title": c["title"], "reasons": reasons})
                        record_market_outcome(stats, c.get("market", "IN"), "quality_rejected", reasons)
                        continue
                    if duplicate:
                        if attach_geo_signals(posts_doc, c, cfg["duplicate_similarity"]):
                            stats["geo_signals_added"] += 1
                        stats["duplicates"] += 1
                        record_market_outcome(stats, c.get("market", "IN"), "duplicates")
                        continue
                    if queue_for_approval(c, now, cfg, queue):
                        record_market_outcome(stats, c.get("market", "IN"), "approval_required", ["approval_required"])
                        continue
                    post = build_post(c, now)
                    if not valid_post(post):
                        stats["rejected"].append({"title": c["title"], "reasons": ["invalid_generated_post"]})
                        record_market_outcome(stats, c.get("market", "IN"), "invalid_generated_post", ["invalid_generated_post"])
                        continue
                    new_posts.append(post)
                    market = post.get("market", "IN")
                    stats["published_markets"][market] = stats["published_markets"].get(market, 0) + 1
                    record_market_outcome(stats, market, "published")
                    known.append({"id": post["id"], "lang": post["lang"], "title": post["title"], "content": tidy((post.get("source_summary") or post.get("summary") or "") + " " + (post.get("article_body") or ""))})
                except Exception as e:  # isolate failures to this one topic
                    stats["errors"] += 1
                    record_market_outcome(stats, c.get("market", "IN"), "errors")
                    log.exception("candidate failed (%s): %s", c.get("title"), e)
    if dry_run:
        stats["published"] = [p["id"] for p in new_posts]
        return stats
    if queue_only:
        # The fast radar worker only writes the private review queue. It does not
        # render pages, refresh old posts, backfill images or update market pages.
        rev = load_review(root / "review.json")
        have = {i["id"] for i in rev["items"]} | {k["id"] for k in known_entries(posts_doc, pub_doc)}
        fresh = [q for q in queue if q["id"] not in have]
        fresh.sort(key=lambda item: (item.get("score", 0), item.get("queued_at", "")), reverse=True)
        fresh = fresh[:cfg.get("max_review_items_per_run", 20)]
        cutoff = (now - timedelta(days=7)).isoformat()
        kept = [i for i in rev["items"] if i.get("queued_at", cutoff) >= cutoff]
        kept.sort(key=lambda item: (item.get("queued_at", ""), item.get("score", 0)), reverse=True)
        combined = (fresh + kept)[:cfg.get("max_review_items", 100)]
        if fresh or len(combined) != len(rev["items"]):
            write_json(root / "review.json", {"version": 1, "items": combined})
        stats["queued_for_review"] = len(fresh)
        stats["published"] = []
        log.info("trend radar queued %d candidate(s); no public pages were rendered", len(fresh))
        return stats
    # Refresh thin published posts fairly. Failed attempts are cooled down for 24 hours
    # so a blocked publisher does not prevent later posts from being tried on future runs.
    updated_existing = stats.get("geo_signals_added", 0) > 0
    if live_fetcher and not render_only and not dry_run and not fast_publish:
        retried = 0
        cooldown = timedelta(hours=24)
        # Prioritise the weakest summaries first; oldest-first can leave newer thin
        # stories waiting behind many already-attempted articles.
        def refresh_priority(item):
            raw_summary = item.get("source_summary") or ""
            summary = tidy(raw_summary)
            attempted_at = parse_date(item.get("summary_refresh_attempted_at", ""))
            recent_attempt = bool(attempted_at and now - attempted_at < cooldown)
            # Prefer untried items first. Within previously attempted items,
            # refresh near-threshold summaries before empty pages that may be blocked.
            # The cooldown skip below still applies only to the current version;
            # a new refresh version can therefore retry recent attempts safely.
            language_issue = content_language_needs_refresh(summary, item.get("lang", "en"))
            headline_issue = headline_rollup_needs_refresh(raw_summary, item.get("title", ""), item.get("sources", [])) and not item.get("article_body")
            return (
                0 if source_identity_needs_cleanup(item) else 1,
                recent_attempt,
                0 if (language_issue or headline_issue) else 1,
                -len(summary.split()),
                item.get("published_at", ""),
            )

        for p in balanced_language_order(posts_doc["posts"], refresh_priority):
            current_raw = p.get("source_summary") or ""
            current = tidy(current_raw)
            # A summary can pass the word-count gate but still lack the full reader-facing article.
            placeholder = (not p.get("article_body") or not current
                           or current.casefold().startswith(("coverage from ", "स्रोतों की रिपोर्ट:"))
                           or is_boilerplate_summary(current)
                           or content_language_needs_refresh(current, p.get("lang", "en"))
                           or (headline_rollup_needs_refresh(current_raw, p.get("title", ""), p.get("sources", []))
                               and not p.get("article_body")))
            # A refresh-version bump must actually reprocess previously published
            # articles, even when their old summaries pass today's length checks.
            # Otherwise changing SUMMARY_REFRESH_VERSION only refreshes thin posts.
            current_version = p.get("summary_refresh_version", 0)
            if (not placeholder and len(current) >= cfg["min_summary_chars"]
                    and not summary_needs_refresh(current)
                    and current_version == SUMMARY_REFRESH_VERSION):
                continue
            attempted = parse_date(p.get("summary_refresh_attempted_at", ""))
            if (p.get("summary_refresh_version") == SUMMARY_REFRESH_VERSION
                    and attempted and now - attempted < cooldown):
                continue
            if retried >= cfg.get("max_refresh_attempts_per_run", 10):
                break
            retried += 1
            candidate = {
                "title": p.get("title", ""), "summary": "",
                # Preserve the original-language headline when refreshing a translated
                # Hindi edition. Source-page relevance matching must use the source title.
                "source_title": p.get("source_title") or p.get("title", ""),
                "sources": p.get("sources", []), "lang": p.get("lang", "en"),
            }
            try:
                refresh_diagnostics = {}
                enrich_candidate_summary(candidate, cfg, max_sources=5, diagnostics=refresh_diagnostics)
                language = p.get("lang", "en")
                language_diagnostics = stats["enrichment_diagnostics_by_language"].setdefault(language, {})
                for key, value in refresh_diagnostics.items():
                    language_diagnostics[key] = language_diagnostics.get(key, 0) + value
                if candidate.get("image_url") and not p.get("image_url"):
                    p["image_url"] = safe_url(candidate["image_url"]) or ""
                detail_raw = candidate.get("summary", "")
                detail_parts = [tidy(part) for part in re.split(r"\n\s*\n", detail_raw) if tidy(part)]
                detail = tidy(detail_raw)
                stale_match_digest = (
                    is_generic_sports_boilerplate(current)
                    or source_is_unanchored_result_for_highlights(
                        p.get("title", ""),
                        " ".join(source.get("title", "") for source in p.get("sources", [])),
                    )
                )
                p["summary_refresh_attempted_at"] = now.isoformat()
                p["summary_refresh_version"] = SUMMARY_REFRESH_VERSION
                updated_existing = True
                detail_is_unusable = (
                    is_generic_sports_boilerplate(detail)
                    or source_is_unanchored_result_for_highlights(p.get("title", ""), detail)
                )
                if len(detail) >= 40 and detail != current and not (stale_match_digest and detail_is_unusable):
                    preserved = "\n\n".join(detail_parts)
                    p["source_summary"] = preserved[:2400].rsplit(" ", 1)[0] if len(preserved) > 2400 else preserved
                    p["summary"] = short_summary({"summary": preserved, "lang": p.get("lang", "en"), "sources": p.get("sources", [])})
                    p["generated_at"] = now.isoformat()
                # Persist an evidence-backed body independently from the summary.
                # This lets a useful body survive when the summary is too short to replace.
                if (candidate.get("article_body") and not detail_is_unusable
                        and not stale_match_digest
                        and candidate["article_body"] != p.get("article_body")):
                    p["article_body"] = candidate["article_body"]
                    p["generated_at"] = now.isoformat()
                    updated_existing = True
                elif stale_match_digest:
                    # Do not keep publishing known-unreliable text if source pages no longer
                    # provide event-specific evidence. A transparent limitation is better
                    # than blending a generic organisation description with an old result.
                    if p.get("lang") == "hi":
                        fallback = "उपलब्ध स्रोतों से इस मैच के विशिष्ट विवरण की पुष्टि नहीं हो सकी। अलग-अलग मैचों की रिपोर्ट को मिलाने से बचने के लिए असंबंधित जानकारी हटा दी गई है। मूल स्रोतों में अधिक जानकारी उपलब्ध हो सकती है।"
                    else:
                        fallback = "Event-specific details could not be verified from the accessible sources. To avoid mixing reports from different matches, unrelated and generic text has been omitted. Check the original source links for confirmed details."
                    p["source_summary"] = fallback
                    p["summary"] = fallback
                    p["article_body"] = fallback
                    p["generated_at"] = now.isoformat()
            except Exception as e:
                log.debug("could not refresh thin published digest %s: %s", p.get("id"), e)
                p["summary_refresh_attempted_at"] = now.isoformat()
                updated_existing = True
    all_posts = posts_doc["posts"] + new_posts
    if live_fetcher and not render_only and not dry_run and not fast_publish:
        image_updates, image_attempts = backfill_missing_images(all_posts, cfg, root, limit=cfg.get("image_backfill_per_run", 12))
        if image_attempts:
            updated_existing = True
        if image_updates:
            log.info("cached %s news thumbnails", image_updates)
    if not render_only and not dry_run and not refresh_only and not fast_publish:
        update_market(root, cfg, fetcher, now)
    if fast_publish and not new_posts and not updated_existing:
        if queue:
            rev = load_review(root / "review.json")
            have = {i["id"] for i in rev["items"]} | {k["id"] for k in known_entries(posts_doc, pub_doc)}
            fresh = [q for q in queue if q["id"] not in have]
            fresh.sort(key=lambda item: (item.get("score", 0), item.get("queued_at", "")), reverse=True)
            fresh = fresh[:cfg.get("max_review_items_per_run", 20)]
            cutoff = (now - timedelta(days=7)).isoformat()
            kept = [i for i in rev["items"] if i.get("queued_at", cutoff) >= cutoff]
            kept.sort(key=lambda item: (item.get("queued_at", ""), item.get("score", 0)), reverse=True)
            combined = (fresh + kept)[:cfg.get("max_review_items", 100)]
            if fresh or len(combined) != len(rev["items"]):
                write_json(root / "review.json", {"version": 1, "items": combined})
            stats["queued_for_review"] = len(fresh)
        stats["published"] = []
        log.info("fast publisher found no eligible new story; skipped public-site rendering")
        return stats
    # Order matters: pages -> posts.json -> published.json (history is marked last)
    render_site(root, cfg, all_posts, now=now)
    if new_posts or updated_existing:
        write_json(root / "posts.json", {"version": 1, "posts": all_posts})
    if new_posts:
        pub_doc["items"] += [{"id": p["id"], "title": p["title"], "url": p["url"], "published_at": p["published_at"]} for p in new_posts]
        write_json(root / "published.json", pub_doc)
    if queue:
        rev = load_review(root / "review.json")
        have = {i["id"] for i in rev["items"]} | {k["id"] for k in known_entries(posts_doc, pub_doc)} | {p["id"] for p in new_posts}
        fresh = [q for q in queue if q["id"] not in have]
        fresh.sort(key=lambda item: (item.get("score", 0), item.get("queued_at", "")), reverse=True)
        fresh = fresh[:cfg.get("max_review_items_per_run", 20)]
        cutoff = (now - timedelta(days=7)).isoformat()
        kept = [i for i in rev["items"] if i.get("queued_at", cutoff) >= cutoff]  # stale queue entries expire after 7 days
        # Keep the newest, highest-opportunity candidates first so a full review
        # queue cannot permanently block fresh breaking topics.
        kept.sort(key=lambda item: (item.get("queued_at", ""), item.get("score", 0)), reverse=True)
        combined = (fresh + kept)[:cfg.get("max_review_items", 100)]
        if fresh or len(combined) != len(rev["items"]):
            write_json(root / "review.json", {"version": 1, "items": combined})
        stats["queued_for_review"] = len(fresh)
    stats["published"] = [p["id"] for p in new_posts]
    log.info("market outcomes: %s", json.dumps(stats["market_outcomes"], sort_keys=True))
    log.info("run complete: %d new post(s), %d feed(s) ok, %d failed", len(new_posts), stats["feeds_ok"], stats["feeds_failed"])
    return stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="TrendPulse India content pipeline")
    ap.add_argument("--root", default=str(Path(__file__).parent))
    ap.add_argument("--render-only", action="store_true", help="regenerate pages without fetching feeds")
    ap.add_argument("--refresh-only", action="store_true", help="refresh thin stored articles without collecting or publishing new stories")
    ap.add_argument("--dry-run", action="store_true", help="fetch and evaluate, write nothing")
    ap.add_argument("--queue-only", action="store_true", help="discover and queue candidates without rendering or publishing public pages")
    ap.add_argument("--fast-publish", action="store_true", help="run the bounded fast breaking-news publisher")
    ap.add_argument("--check", action="store_true", help="verify generated files are up to date")
    ap.add_argument("--build-site", metavar="DIR", help="copy deployable files to DIR")
    ap.add_argument("--list-review", action="store_true", help="show items waiting for manual review")
    ap.add_argument("--approve", metavar="ID", help="publish one item from review.json after you checked its sources")
    ap.add_argument("--unpublish", metavar="ID", help="remove one published post (backup kept in unpublished.json)")
    ap.add_argument("--purge-unreviewed-translations", action="store_true", help="remove unreviewed machine-translated editions from public content")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        if a.build_site:
            build_site(a.root, a.build_site); return 0
        if a.list_review:
            for i in load_review(Path(a.root) / "review.json")["items"]:
                markets = [signal.get("country") for signal in i.get("trend_markets", []) if isinstance(signal, dict)]
                markets = list(dict.fromkeys(code for code in markets if code))
                market_label = ", ".join(geo.country_name(code, i["lang"]) for code in markets) or geo.country_name(i.get("market", "IN"), i["lang"])
                print(i["id"], "|", i["lang"], "| trend:", market_label,
                      "| freshness:", i.get("freshness_window", "not recorded"),
                      "| approx traffic:", i.get("trend_traffic", "n/a"),
                      "| score:", i.get("score", 0), "|", i["title"],
                      "|", ", ".join(s["publisher"] for s in i["sources"]))
            return 0
        if a.unpublish:
            try:
                print("unpublished:", unpublish(a.root, a.unpublish)["title"]); return 0
            except (KeyError, ValueError) as e:
                log.error("cannot unpublish: %s", e); return 4
        if a.purge_unreviewed_translations:
            removed = purge_unreviewed_translations(a.root)
            print("removed unreviewed machine translations:", len(removed)); return 0
        if a.approve:
            try:
                print("published:", approve(a.root, a.approve)["url"]); return 0
            except (KeyError, ValueError) as e:
                log.error("cannot approve: %s", e); return 4
        if a.check:
            return 0 if check_generated(a.root) else 1
        stats = run(a.root, render_only=a.render_only, dry_run=a.dry_run, refresh_only=a.refresh_only, queue_only=a.queue_only, fast_publish=a.fast_publish)
        write_feed_health_summary(stats)
    except ConfigError as e:
        log.error("configuration error: %s", e); return 3
    print(json.dumps({k: v for k, v in stats.items() if k != "rejected"} | {"rejected_count": len(stats["rejected"])}, ensure_ascii=False))
    for r in stats["rejected"][:20]:
        log.info("rejected: %s -> %s", r["title"], ",".join(r["reasons"]))
    if stats["all_feeds_failed"]:
        log.error("every enabled feed failed; nothing was published")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

# Keep the Global Intelligence static-page publisher in sync with main.
