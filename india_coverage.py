"""India-first coverage: relevance, classification, homepage selection and measurable metrics.

Everything here is pure and deterministic, built on the evidence layer in geo.py (event country, source country),
so the same rules apply at ingestion, at render time for already-published posts, and in the coverage report.

Definitions (kept deliberately conservative):

* direct India relevance  - the story's events are placed in India (a place name in the headline or summary, not a
                            demonym) or the publisher is an Indian official source such as PIB.
* covered by Indian press - at least two distinct Indian publishers carried a story whose events are elsewhere.
                            Useful attention signal, but not India news, so it never changes a category.

Nothing here claims facts about a story: it only reads what the collected sources and place names say.
"""
from datetime import timedelta

import geo

# Official Indian public-authority publishers (government bodies). Extend only with names whose status is certain.
OFFICIAL_IN = {
    "press information bureau", "pib", "pib india", "all india radio", "newsonair", "dd news", "doordarshan",
    "reserve bank of india", "rbi", "sebi", "isro", "indian meteorological department", "imd",
}

# Topical categories that already carry a clear editorial meaning; India relevance never overrides them.
TOPICAL = {"business", "technology", "entertainment", "sports", "science", "health", "gaming"}
# Categories that are only a feed label or a geography and may be refined to "india" when the evidence is direct.
REFINABLE = {"trending", "world", "politics"}

DEFAULT_TARGETS = {
    "direct_share_72h": 0.50,      # at least half of recent English stories have direct India relevance
    "pulse_min_india": 2,          # at least 2 of the 3 homepage Pulse stories are India-relevant
    "india_category_72h": 5,       # the India category is never empty on the homepage window
    "hindi_share_72h": 0.15,       # Hindi should be a meaningful share of output
    "official_72h": 1,             # at least one official-source story in the window
}


def _norm(name: str) -> str:
    return " ".join((name or "").casefold().split())


def signals(post: dict) -> dict:
    """Evidence about India relevance for one post."""
    a = geo.attribute(post)
    event_in = "IN" in a["event_countries"] and a["event_confidence"] in ("high", "medium")
    in_publishers = a["source_countries"].get("IN", [])
    official = any(_norm(p) in OFFICIAL_IN for p in in_publishers)
    return {"event_in": event_in, "indian_publishers": len(in_publishers), "official": official,
            "other_event": [c for c in a["event_countries"] if c != "IN"]}


def relevance(post: dict) -> str:
    """'direct', 'covered' or 'none'."""
    s = signals(post)
    if s["event_in"] or s["official"]:
        return "direct"
    if s["indian_publishers"] >= 2:
        return "covered"
    return "none"


def is_india_relevant(post: dict, include_covered: bool = False) -> bool:
    r = relevance(post)
    return r == "direct" or (include_covered and r == "covered")


def refine_category(post: dict, category: str) -> str:
    """Return 'india' for generic/geographic categories when the story is directly about India, else the category."""
    if category == "india" or category in TOPICAL or category not in REFINABLE:
        return category
    return "india" if relevance(post) == "direct" else category


def pick_pulse(items, cfg, count: int = 3) -> list:
    """Top stories for the homepage Pulse: ranked by the pipeline score, with an India-first guarantee.

    India-relevant stories get a score boost (pulse_india_boost) and at least pulse_min_india of the picks are
    India-relevant whenever enough such stories exist. Falls back to pure score order otherwise.
    """
    boost = float(cfg.get("pulse_india_boost", 15))
    minimum = min(count, int(cfg.get("pulse_min_india", 2)))

    def rank(p):
        r = relevance(p)
        return (p.get("score", 0) + (boost if r == "direct" else boost / 3 if r == "covered" else 0), p.get("published_at", ""))

    ranked = sorted(items, key=rank, reverse=True)
    picks = ranked[:count]
    direct_in_picks = [p for p in picks if relevance(p) == "direct"]
    if len(direct_in_picks) < minimum:
        extra = [p for p in ranked if relevance(p) == "direct" and p not in picks]
        need = minimum - len(direct_in_picks)
        swap = extra[:need]
        keep = [p for p in picks if relevance(p) == "direct"]
        others = [p for p in picks if relevance(p) != "direct"]
        picks = keep + swap + others[: count - len(keep) - len(swap)]
        picks = sorted(picks, key=rank, reverse=True)
    return picks[:count]


def _window(posts, now, hours):
    cutoff = now - timedelta(hours=hours)
    out = []
    for p in posts:
        dt = _parse(p.get("published_at"))
        if dt and cutoff <= dt <= now + timedelta(hours=1):
            out.append(p)
    return out


def _parse(value):
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=__import__("datetime").timezone.utc)


def metrics(posts, now, cfg=None, category_of=None, pulse_picker=None) -> dict:
    """Measurable India-coverage metrics from real stored posts. `category_of` maps a post to its displayed category."""
    cfg = cfg or {}
    targets = {**DEFAULT_TARGETS, **(cfg.get("india_coverage_targets") or {})}
    category_of = category_of or (lambda p: refine_category(p, p.get("category", "trending")))
    out = {"windows": {}}
    for label, hours in (("24h", 24), ("72h", 72), ("7d", 168)):
        w = _window(posts, now, hours)
        en = [p for p in w if p.get("lang") == "en"]
        hi = [p for p in w if p.get("lang") == "hi"]
        direct = [p for p in en if relevance(p) == "direct"]
        covered = [p for p in en if relevance(p) == "covered"]
        official = [p for p in w if signals(p)["official"]]
        out["windows"][label] = {
            "stories": len(w), "english": len(en), "hindi": len(hi),
            "english_direct_india": len(direct), "english_covered_by_indian_press": len(covered),
            "direct_share": round(len(direct) / len(en), 3) if en else None,
            "hindi_share": round(len(hi) / len(w), 3) if w else None,
            "india_category": sum(1 for p in en if category_of(p) == "india"),
            "official_source_stories": len(official),
        }
    w72 = out["windows"]["72h"]
    pool = [p for p in _window(posts, now, 72) if p.get("lang") == "en"]
    top = (pulse_picker or (lambda items: pick_pulse(items, cfg)))(pool)
    out["pulse"] = {"india_relevant": sum(1 for p in top if relevance(p) == "direct"), "of": len(top)}
    checks = {
        "direct_share_72h": (w72["direct_share"], targets["direct_share_72h"], w72["direct_share"] is not None and w72["direct_share"] >= targets["direct_share_72h"]),
        "pulse_min_india": (out["pulse"]["india_relevant"], targets["pulse_min_india"], out["pulse"]["of"] > 0 and out["pulse"]["india_relevant"] >= min(targets["pulse_min_india"], out["pulse"]["of"])),
        "india_category_72h": (w72["india_category"], targets["india_category_72h"], w72["india_category"] >= targets["india_category_72h"]),
        "hindi_share_72h": (w72["hindi_share"], targets["hindi_share_72h"], w72["hindi_share"] is not None and w72["hindi_share"] >= targets["hindi_share_72h"]),
        "official_72h": (w72["official_source_stories"], targets["official_72h"], w72["official_source_stories"] >= targets["official_72h"]),
    }
    out["targets"] = {k: {"actual": a, "target": t, "met": bool(m)} for k, (a, t, m) in checks.items()}
    out["targets_met"] = sum(1 for v in out["targets"].values() if v["met"])
    return out
