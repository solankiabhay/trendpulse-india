"""Tell news reports from opinion columns and live blogs, using the headline and the source URL only.

A digest of a column or a rolling live blog presented under a publisher's name is misleading: it is not a news report.
Rules are deliberately specific so ordinary news is never flagged:
  * publisher URL paths that are explicitly opinion/live sections (e.g. /commentisfree/, /opinion/, /live/) for most sources,
  * explicit prefixes such as "Opinion:" or "Editorial:",
  * live-blog wording ("– live", "live updates", "as it happened").
"""
import re
from urllib.parse import urlsplit

OPINION_PATH = re.compile(r"/(?:commentisfree|opinion|opinions|comment|columns?|editorials?|viewpoint|op-ed|oped|letters|cartoons?)(?:/|$)", re.I)
LIVE_PATH = re.compile(r"/(?:live|live-blog|liveblog|live-updates|as-it-happened)(?:/|$)", re.I)
PREFIX = re.compile(r"^\s*(?:opinion|editorial|comment|column|analysis|letters?|cartoon)\s*[:|–-]\s", re.I)
LIVE_TITLE = re.compile(r"(?:[–—-]\s*live\b|\blive!|\blive updates?\b|\blive blog\b|\bas it happened\b|\blive:\s|\blive (?:cricket )?score\b|\bball by ball\b|\blive streaming\b)", re.I)
MAJORITY = 0.6  # source-URL evidence counts only when most of the sources are such pages


def kind(title: str, sources=None) -> str:
    """'news', 'opinion' or 'live'."""
    title = title or ""
    paths = []
    for s in sources or []:
        url = s.get("url", "") if isinstance(s, dict) else str(s)
        paths.append(urlsplit(url).path)
    def share(rx):
        return sum(1 for p in paths if rx.search(p)) / len(paths) if paths else 0.0
    if LIVE_TITLE.search(title) or share(LIVE_PATH) >= MAJORITY:
        return "live"
    if PREFIX.search(title) or share(OPINION_PATH) >= MAJORITY:
        return "opinion"
    return "news"
