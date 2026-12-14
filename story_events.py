"""Same-event detection for news headlines written in different words.

Title-level Jaccard misses real duplicates ("Houthi missile attack on Riyadh's Kingdom Tower injures 13" vs
"Houthis hit Saudi Arabia's landmark Kingdom Tower"). Here headlines are reduced to salient tokens (light stemming, no
generic news words) and compared with IDF weighting, so rare, specific words (Houthi, Kingdom, Tower) count and common
words (government, minister, police) barely do. A pair is the same event only if it shares enough *weight* and at least
two specific tokens. The measure is deliberately conservative: a missed duplicate costs a repeat, a false merge hides
a different story.
"""
import math
import re
from collections import Counter
from functools import lru_cache

STOP = set("""a an the and or but of to in on at for from by with as is are was were be been being it its this that these those
after before over under into out up down off about amid against between during through new newly says say said will would
could should may might can has have had not no yes more most less than then also still just now today yesterday tomorrow
live latest breaking update updates report reports reported video photos photo watch how why what who when where which
his her their they them he she we you i our your us""".split())
GENERIC = set("""government minister ministers police court news man woman people world year years day days week weeks first last
one two three four five six seven eight nine ten big major top best worst national international state states city
country says told tells show shows set sets get gets make makes take takes back give gives plan plans win wins""".split())


def _stem(w: str) -> str:
    w = w.replace("’", "'")
    if w.endswith("'s"):
        w = w[:-2]
    w = w.strip("'")
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("es") and w[-3] in "sxz":
        return w[:-2]
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


@lru_cache(maxsize=50000)
def salient_tokens(text: str) -> frozenset:
    words = re.findall(r"[^\W_]+(?:['’][^\W_]+)?", (text or "").casefold())
    out = set()
    for w in words:
        s = _stem(w)
        if len(s) < 3 or s in STOP or s in GENERIC:
            continue
        out.add(s)
    return frozenset(out)


class EventIndex:
    """IDF statistics over a corpus of headlines, used to weigh how specific a shared word is."""

    def __init__(self, texts):
        docs = [salient_tokens(t) for t in texts]
        self.n = max(1, len(docs))
        self.df = Counter(tok for d in docs for tok in d)

    def idf(self, tok: str) -> float:
        return math.log((self.n + 1) / (self.df.get(tok, 0) + 1)) + 1.0

    def similarity(self, a: str, b: str) -> tuple:
        ta, tb = salient_tokens(a), salient_tokens(b)
        shared = ta & tb
        if not shared:
            return 0.0, 0
        inter = sum(self.idf(t) for t in shared)
        union = sum(self.idf(t) for t in ta | tb)
        specific = sum(1 for t in shared if self.idf(t) >= 2.5)  # tokens that appear in few headlines
        return inter / union if union else 0.0, specific

    def same_event(self, a: str, b: str, threshold: float = 0.42, min_specific: int = 2) -> bool:
        score, specific = self.similarity(a, b)
        return score >= threshold and specific >= min_specific


def cluster(items, key, index, threshold=0.42, min_specific=2):
    """Group items (any objects) whose key(item) headlines are the same event. Single-link, order preserving."""
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    titles = [key(x) for x in items]
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if find(i) != find(j) and index.same_event(titles[i], titles[j], threshold, min_specific):
                parent[find(j)] = find(i)
    groups = {}
    for i in range(len(items)):
        groups.setdefault(find(i), []).append(items[i])
    return list(groups.values())
