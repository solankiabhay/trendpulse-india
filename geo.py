"""Country attribution for TrendPulse: three separate questions, never mixed.

* Source country  - where a publisher is based. A fact about the *publisher*, from a curated registry
                    (or a country-specific domain). Unknown publishers stay unknown.
* Event country   - where the reported event happened. Inferred from place names in the headline and
                    summary. Never falls back to the source country. May be empty.
* Trending in     - where attention is measurable. Only with evidence: the story came from that
                    country's Google Trends feed, or at least two independent publishers based in that
                    country covered it.

Everything here is pure and deterministic so it can be re-derived at render time for old posts.
"""
import re
import urllib.parse

# ---------------------------------------------------------------- focus countries (country sections)
COUNTRIES = {
    "IN": {"slug": "india", "en": "India", "hi": "भारत"},
    "US": {"slug": "usa", "en": "United States", "hi": "अमेरिका"},
    "GB": {"slug": "uk", "en": "United Kingdom", "hi": "ब्रिटेन"},
    "CA": {"slug": "canada", "en": "Canada", "hi": "कनाडा"},
    "AU": {"slug": "australia", "en": "Australia", "hi": "ऑस्ट्रेलिया"},
    "AE": {"slug": "uae", "en": "United Arab Emirates", "hi": "संयुक्त अरब अमीरात"},
}
FOCUS = tuple(COUNTRIES)
SLUG_TO_CODE = {v["slug"]: k for k, v in COUNTRIES.items()}

# Other countries we can name (events, publishers) but that have no section of their own.
OTHER_NAMES = {
    "CN": ("China", "चीन"), "RU": ("Russia", "रूस"), "UA": ("Ukraine", "यूक्रेन"), "IR": ("Iran", "ईरान"),
    "IL": ("Israel", "इज़राइल"), "PK": ("Pakistan", "पाकिस्तान"), "BD": ("Bangladesh", "बांग्लादेश"),
    "LK": ("Sri Lanka", "श्रीलंका"), "NP": ("Nepal", "नेपाल"), "AF": ("Afghanistan", "अफ़ग़ानिस्तान"),
    "SA": ("Saudi Arabia", "सऊदी अरब"), "QA": ("Qatar", "क़तर"), "TR": ("Turkey", "तुर्की"),
    "JP": ("Japan", "जापान"), "KR": ("South Korea", "दक्षिण कोरिया"), "SG": ("Singapore", "सिंगापुर"),
    "HK": ("Hong Kong", "हांगकांग"), "ID": ("Indonesia", "इंडोनेशिया"), "DE": ("Germany", "जर्मनी"),
    "FR": ("France", "फ़्रांस"), "IT": ("Italy", "इटली"), "ES": ("Spain", "स्पेन"), "NL": ("Netherlands", "नीदरलैंड"),
    "IE": ("Ireland", "आयरलैंड"), "EG": ("Egypt", "मिस्र"), "ZA": ("South Africa", "दक्षिण अफ़्रीका"),
    "NG": ("Nigeria", "नाइजीरिया"), "KE": ("Kenya", "केन्या"), "VN": ("Vietnam", "वियतनाम"), "BR": ("Brazil", "ब्राज़ील"),
    "MX": ("Mexico", "मेक्सिको"), "AR": ("Argentina", "अर्जेंटीना"), "NZ": ("New Zealand", "न्यूज़ीलैंड"),
}


def country_name(code: str, lang: str = "en") -> str:
    i = 1 if lang == "hi" else 0
    if code in COUNTRIES:
        return COUNTRIES[code]["hi" if lang == "hi" else "en"]
    if code in OTHER_NAMES:
        return OTHER_NAMES[code][i]
    return code


# ---------------------------------------------------------------- source country registry
# Only names whose country is unambiguous. Ambiguous names (e.g. "The National", "ABC News") are left out
# on purpose: an unknown source country is better than a wrong one.
_PUBLISHERS = {
    "IN": """press information bureau|pib|the hindu|the times of india|times of india|hindustan times|ndtv|ndtv sports|ndtv profit|india today|the indian express|
        indian express|theprint|business standard|business standard hindi|livemint|mint|the economic times|economic times|deccan herald|deccan chronicle|
        telegraph india|the telegraph india|firstpost|news18|cnbc tv18|cricbuzz|rediff.com|moneycontrol|scroll.in|the wire|
        outlook india|zee news|abp live|aaj tak|dainik bhaskar|amar ujala|dainik jagran|navbharat times|live hindustan|
        businessline|the new indian express|telangana today|free press journal|dna india|mid-day|onmanorama|
        mathrubhumi english|the siasat daily|india tv news|india tv|the tribune|the statesman|oneindia|times now|
        republic world|the quint|news9live|sportstar|khel now|sportskeeda|sportsdunia|inshorts|the goan|nagaland post|
        kashmir news service|gaadiwaadi.com|rushlane|cartoq|jansatta|patrika|zee business|the financial express|
        financial express|the hans india|the week|bharat express|thehawk.in|www.thehawk.in|aajtak|hindustan|jagran|
        moneycontrol.com|bcci|india tv hindi|rediff|abp news|news18 hindi|the lallantop|theprint hindi|navbharat times|navbharat live|onlymyhealth|ap7am|91mobiles|prabhat khabar""",
    "US": """cnn|cnbc|nbc news|npr hindi|cnn hindi|cbs news|fox news|npr|associated press|ap news|bloomberg|the wall street journal|wsj|
        the new york times|new york times|the washington post|washington post|usa today|yahoo|yahoo news|yahoo finance|
        yahoo sports|yahoo entertainment|forbes|techcrunch|the verge|wired|variety|deadline|the hollywood reporter|espn|
        sports illustrated|los angeles times|politico|axios|the hill|newsweek|business insider|time|rolling stone|
        billboard|pitchfork|fox sports|nbc sports boston|cnet|engadget|ars technica|vox|the atlantic|the new yorker|
        pbs newshour|pbs|msnbc|cbssports.com|sporting news|bleacher report|the athletic|mma fighting|clutchpoints|
        simply wall st|the motley fool|marketwatch|barron's|investopedia|san gabriel valley tribune|
        central oregon daily|oregonlive.com|audacy|fantasypros|world soccer talk|mashable|tennis world usa|npr news""",
    "GB": """bbc|bbc news|bbc sport|bbc hindi|the guardian|sky news|sky sports|the telegraph|the independent|daily mail|
        mail online|the mirror|mirror|the sun|evening standard|financial times|the times|the sunday times|
        daily express|express.co.uk|lbc|itv news|channel 4 news|the economist|the spectator|talksport|hitc|givemesport|
        squawka|bbc world service|sky news uk""",
    "CA": """cbc|cbc news|global news|ctv news|toronto star hindi|canada hindi|toronto star|the globe and mail|national post|citynews|financial post|
        maclean's|the canadian press|cp24|bnn bloomberg|sportsnet|tsn""",
    "AU": """the sydney morning herald|sydney morning herald|the age|abc news australia|sbs hindi|9news|nine.com.au|7news|news.com.au|the australian|
        herald sun|sbs news|sbs|the new daily|cricket.com.au|brisbane times|the courier-mail|the canberra times|
        australian financial review|sky news australia|abc.net.au|australian broadcasting corporation|abc news australia""",
    "AE": """gulf news|khaleej times|gulf today|gulf news hindi|khaleej times hindi|arabian business|emirates 24|7|emirates247|zawya|emirates news agency|wam""",
    "QA": "al jazeera|al jazeera english",
    "IL": "the times of israel|times of israel|haaretz|the jerusalem post|ynet|ynetnews",
    "PK": "dawn|the express tribune|geo news|ary news|the news international",
    "SG": "the straits times|channel newsasia|cna",
    "HK": "south china morning post|scmp",
    "JP": "the japan times|nhk|kyodo news|nikkei asia",
    "KR": "the korea herald|yonhap news agency|the korea times",
    "CN": "xinhua|china daily|cgtn|global times",
    "DE": "deutsche welle|dw|deutsche welle hindi|der spiegel|bild|tagesschau|onefootball",
    "FR": "france 24|le monde|rfi|l'équipe|euronews|afp",
    "ES": "el país|marca|mundo deportivo",
    "IT": "ansa|la gazzetta dello sport|corriere della sera|la repubblica|tuttosport|spaziocalcio.it",
    "TR": "daily sabah|hürriyet daily news|trt world|beinsports.com.tr",
    "RU": "tass|the moscow times",
    "NG": "punch|premium times",
    "ZA": "news24|iol",
    "NZ": "new zealand herald|rnz|stuff",
    "VN": "vietnam.vn|tuoi tre news",
}
PUBLISHER_COUNTRY = {}
for _code, _names in _PUBLISHERS.items():
    for _n in re.split(r"\|", re.sub(r"\s+", " ", _names.replace("\n", " "))):
        _n = _n.strip().casefold()
        if _n:
            PUBLISHER_COUNTRY[_n] = _code
# "emirates 24|7" contains the separator; register it explicitly.
PUBLISHER_COUNTRY["emirates 24|7"] = "AE"
PUBLISHER_COUNTRY["dw.com"] = "DE"
PUBLISHER_COUNTRY.pop("emirates 24", None)
PUBLISHER_COUNTRY.pop("7", None)

_DOMAIN_COUNTRY = {
    "bbc.co.uk": "GB", "bbc.com": "GB", "theguardian.com": "GB", "skynews.com": "GB", "telegraph.co.uk": "GB",
    "independent.co.uk": "GB", "ft.com": "GB", "nytimes.com": "US", "cnn.com": "US", "npr.org": "US",
    "washingtonpost.com": "US", "usatoday.com": "US", "cnbc.com": "US", "nbcnews.com": "US", "cbsnews.com": "US",
    "foxnews.com": "US", "bloomberg.com": "US", "wsj.com": "US", "apnews.com": "US", "abcnews.go.com": "US",
    "cbc.ca": "CA", "globalnews.ca": "CA", "ctvnews.ca": "CA", "thestar.com": "CA", "theglobeandmail.com": "CA",
    "abc.net.au": "AU", "smh.com.au": "AU", "theage.com.au": "AU", "news.com.au": "AU", "9news.com.au": "AU",
    "sbs.com.au": "AU", "thenationalnews.com": "AE", "gulfnews.com": "AE", "khaleejtimes.com": "AE",
    "aljazeera.com": "QA", "thehindu.com": "IN", "ndtv.com": "IN", "indiatoday.in": "IN", "hindustantimes.com": "IN",
    "timesofindia.indiatimes.com": "IN", "indianexpress.com": "IN", "theprint.in": "IN", "livemint.com": "IN",
}
_TLD_COUNTRY = (
    (".co.uk", "GB"), (".org.uk", "GB"), (".uk", "GB"), (".com.au", "AU"), (".net.au", "AU"), (".org.au", "AU"),
    (".au", "AU"), (".ca", "CA"), (".ae", "AE"), (".co.in", "IN"), (".in", "IN"), (".pk", "PK"), (".sg", "SG"),
    (".jp", "JP"), (".de", "DE"), (".fr", "FR"), (".it", "IT"), (".es", "ES"), (".nz", "NZ"), (".za", "ZA"),
)
_AGGREGATOR_HOSTS = ("news.google.com", "google.com", "feedproxy.google.com", "msn.com", "bing.com")


def publisher_country(name: str = "", url: str = "") -> str:
    """Country where a publisher is based, or '' when unknown. Prefers the curated name registry."""
    key = re.sub(r"\s+", " ", (name or "")).strip().casefold()
    key = re.sub(r"\s*\((?:[a-z .]{2,15})\)$", "", key)  # "Publisher (UK)" -> "publisher"
    if key.startswith("www."):
        key = key[4:]
    if key in PUBLISHER_COUNTRY:
        return PUBLISHER_COUNTRY[key]
    host = urllib.parse.urlsplit(url or "").netloc.casefold().removeprefix("www.")
    if host and not any(host == h or host.endswith("." + h) for h in _AGGREGATOR_HOSTS):
        for dom, code in _DOMAIN_COUNTRY.items():
            if host == dom or host.endswith("." + dom):
                return code
        for suffix, code in _TLD_COUNTRY:
            if host.endswith(suffix):
                return code
    return ""


# ---------------------------------------------------------------- event country (places named in the story)
# Strong = places/institutions. Demonyms are weaker evidence. Ambiguous names (Washington, Georgia, Victoria,
# Perth, Manchester, Birmingham, Jordan, Punjab, Kashmir) are deliberately absent.
_PLACES = {
    "IN": ["India", "New Delhi", "Delhi", "Mumbai", "Bengaluru", "Bangalore", "Hyderabad", "Chennai", "Kolkata", "Pune",
           "Ahmedabad", "Jaipur", "Lucknow", "Kerala", "Maharashtra", "Karnataka", "Tamil Nadu", "Telangana", "Gujarat",
           "Bihar", "Uttar Pradesh", "Rajasthan", "Assam", "Odisha", "West Bengal", "Andhra Pradesh", "Madhya Pradesh",
           "Haryana", "Jharkhand", "Lok Sabha", "Rajya Sabha", "RBI", "Vijayawada", "Visakhapatnam", "Dimapur",
           "भारत", "दिल्ली", "मुंबई", "बेंगलुरु", "हैदराबाद", "चेन्नई", "कोलकाता", "पुणे", "जयपुर", "लखनऊ", "केरल",
           "महाराष्ट्र", "कर्नाटक", "तेलंगाना", "गुजरात", "बिहार", "उत्तर प्रदेश", "राजस्थान", "लोकसभा", "राज्यसभा"],
    "US": ["United States", "U.S.", "US", "USA", "America", "Washington, D.C.", "White House", "Pentagon", "Capitol Hill",
           "Wall Street", "Federal Reserve", "New York", "Los Angeles", "Chicago", "Houston", "California", "Texas",
           "Florida", "Pennsylvania", "Ohio", "Illinois", "Michigan", "Arizona", "Nevada", "Massachusetts", "Oregon",
           "अमेरिका", "संयुक्त राज्य अमेरिका", "यूएसए", "यूएस", "वाशिंगटन", "न्यूयॉर्क", "कैलिफ़ोर्निया", "टेक्सास", "व्हाइट हाउस"],
    "GB": ["United Kingdom", "UK", "U.K.", "Britain", "England", "Scotland", "Wales", "Northern Ireland", "London",
           "Westminster", "Downing Street", "Edinburgh", "Glasgow", "Liverpool", "Leeds",
           "ब्रिटेन", "यूनाइटेड किंगडम", "इंग्लैंड", "स्कॉटलैंड", "लंदन"],
    "CA": ["Canada", "Ottawa", "Toronto", "Vancouver", "Montreal", "Alberta", "Ontario", "Quebec", "British Columbia",
           "Calgary", "Edmonton", "Winnipeg", "कनाडा", "कॅनडा", "कनाडा", "ओटावा", "टोरंटो", "वैंकूवर"],
    "AU": ["Australia", "Sydney", "Melbourne", "Canberra", "Brisbane", "Adelaide", "Queensland", "New South Wales",
           "Tasmania", "ऑस्ट्रेलिया", "आस्ट्रेलिया", "सिडनी", "मेलबर्न", "कैनबरा"],
    "AE": ["UAE", "United Arab Emirates", "Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Ras Al Khaimah", "दुबई", "अबू धाबी", "शारजाह",
           "यूएई", "संयुक्त अरब अमीरात"],
    "CN": ["China", "Beijing", "Shanghai", "चीन", "बीजिंग"], "RU": ["Russia", "Moscow", "रूस", "मॉस्को"],
    "UA": ["Ukraine", "Kyiv", "यूक्रेन"], "IR": ["Iran", "Tehran", "ईरान", "तेहरान"],
    "IL": ["Israel", "Tel Aviv", "Jerusalem", "इज़राइल", "इजरायल"], "PK": ["Pakistan", "Islamabad", "Karachi", "Lahore", "पाकिस्तान"],
    "BD": ["Bangladesh", "Dhaka", "बांग्लादेश"], "LK": ["Sri Lanka", "Colombo", "श्रीलंका"], "NP": ["Nepal", "Kathmandu", "नेपाल"],
    "AF": ["Afghanistan", "Kabul", "अफगानिस्तान"], "SA": ["Saudi Arabia", "Riyadh", "सऊदी अरब"], "QA": ["Qatar", "Doha", "क़तर", "कतर"],
    "TR": ["Turkey", "Türkiye", "Ankara", "Istanbul", "तुर्की"], "JP": ["Japan", "Tokyo", "जापान", "टोक्यो"],
    "KR": ["South Korea", "Seoul", "दक्षिण कोरिया"], "SG": ["Singapore", "सिंगापुर"], "HK": ["Hong Kong", "हांगकांग"],
    "ID": ["Indonesia", "Jakarta", "इंडोनेशिया"], "DE": ["Germany", "Berlin", "Munich", "जर्मनी", "बर्लिन"],
    "FR": ["France", "Paris", "फ्रांस", "पेरिस"], "IT": ["Italy", "Rome", "Milan", "इटली"], "ES": ["Spain", "Madrid", "Barcelona", "स्पेन"],
    "NL": ["Netherlands", "Amsterdam", "नीदरलैंड"], "IE": ["Ireland", "Dublin", "आयरलैंड"], "EG": ["Egypt", "Cairo", "मिस्र"],
    "ZA": ["South Africa", "Johannesburg", "Cape Town", "दक्षिण अफ्रीका"], "NG": ["Nigeria", "Lagos", "नाइजीरिया"],
    "KE": ["Kenya", "Nairobi", "केन्या"], "BR": ["Brazil", "Brasília", "ब्राज़ील", "ब्राजील"], "MX": ["Mexico", "मेक्सिको"],
    "AR": ["Argentina", "Buenos Aires", "अर्जेंटीना"], "NZ": ["New Zealand", "Auckland", "Wellington", "न्यूज़ीलैंड", "न्यूजीलैंड"],
}
_DEMONYMS = {
    "IN": ["Indian", "भारतीय"], "US": ["American", "अमेरिकी"], "GB": ["British", "ब्रिटिश"], "CA": ["Canadian", "कनाडाई"],
    "AU": ["Australian", "ऑस्ट्रेलियाई"], "AE": ["Emirati", "Emirates"], "CN": ["Chinese"], "RU": ["Russian"],
    "UA": ["Ukrainian"], "IR": ["Iranian"], "IL": ["Israeli"], "PK": ["Pakistani"],
}
_EDGE = r"(?<![\w\u0900-\u097F]){}(?![\w\u0900-\u097F])"


def _compile(words):
    return re.compile("|".join(_EDGE.format(re.escape(w)) for w in sorted(words, key=len, reverse=True)))


_PLACE_RE = {c: _compile(w) for c, w in _PLACES.items()}
_DEMONYM_RE = {c: _compile(w) for c, w in _DEMONYMS.items()}
_CUE_RE = re.compile(r"(?:\b(?:in|at|from|across|near)\s+(?:the\s+)?)$|(?:\bमें\s*)$")


def infer_event_countries(title: str, text: str = "") -> dict:
    """Countries whose places are named in the story. Returns {'countries': [...], 'confidence': 'high|medium|low|none'}.

    This is an inference from names in the text, not a verified dateline. It never uses the publisher's country.
    """
    title, text = title or "", (text or "")[:900]
    scores = {}
    for code, rx in _PLACE_RE.items():
        s = 0.0
        for m in rx.finditer(title):
            s += 3 + (2 if _CUE_RE.search(title[:m.start()]) else 0)
        for n, m in enumerate(rx.finditer(text)):
            if n >= 2:
                break
            s += 1 + (1 if _CUE_RE.search(text[max(0, m.start() - 12):m.start()]) else 0)
        if s:
            scores[code] = s
    weak = {}
    for code, rx in _DEMONYM_RE.items():
        s = 1.5 * len(rx.findall(title)) + 0.5 * min(2, len(rx.findall(text)))
        if s:
            weak[code] = s
    if scores:
        top = max(scores.values())
        chosen = [c for c, s in scores.items() if s >= max(1.5, 0.6 * top)]
        chosen.sort(key=lambda c: (-scores[c], c))
        conf = "high" if top >= 3 else "medium"
        return {"countries": chosen[:3], "confidence": conf}
    if weak:
        top = max(weak.values())
        chosen = sorted((c for c, s in weak.items() if s >= max(1.5, 0.6 * top)), key=lambda c: (-weak[c], c))
        if chosen:
            return {"countries": chosen[:2], "confidence": "low"}
    return {"countries": [], "confidence": "none"}


# ---------------------------------------------------------------- trending-in evidence
def source_countries(sources) -> dict:
    """{country_code: [publisher names]} plus '' for publishers whose country is unknown."""
    out = {}
    for s in sources or []:
        name = (s.get("publisher") or "").strip()
        code = publisher_country(name, s.get("url", ""))
        bucket = out.setdefault(code, [])
        if name and name not in bucket:
            bucket.append(name)
    return out


def trending_evidence(post: dict) -> list:
    """Evidence list [{'country','signal','detail'}] for where this story is gaining attention."""
    evidence, seen = [], set()
    for t in post.get("trend_markets") or []:
        code = t.get("country") if isinstance(t, dict) else t
        if code and code not in seen:
            seen.add(code)
            evidence.append({"country": code, "signal": "google_trends", "detail": (t.get("feed", "") if isinstance(t, dict) else "")})
    for code, names in source_countries(post.get("sources")).items():
        if code and len(names) >= 2 and not any(e["country"] == code and e["signal"] == "publisher_coverage" for e in evidence):
            evidence.append({"country": code, "signal": "publisher_coverage", "detail": ", ".join(names[:4])})
    order = {c: i for i, c in enumerate(FOCUS)}
    evidence.sort(key=lambda e: (order.get(e["country"], 99), e["country"], e["signal"]))
    return evidence


_CACHE = {}


def _key(post: dict):
    return (post.get("id"), post.get("title"), post.get("source_summary") or post.get("summary") or "",
            tuple((s.get("publisher"), s.get("url")) for s in post.get("sources") or []),
            tuple((t.get("country") if isinstance(t, dict) else t) for t in post.get("trend_markets") or []))


def attribute(post: dict) -> dict:
    """The three country dimensions for a post, kept strictly separate. The result is cached; do not mutate it."""
    key = _key(post)
    hit = _CACHE.get(key)
    if hit is None:
        if len(_CACHE) > 5000:
            _CACHE.clear()
        hit = _CACHE[key] = _attribute(post)
    return hit


def _attribute(post: dict) -> dict:
    evidence = trending_evidence(post)
    trending = []
    for e in evidence:
        if e["country"] not in trending:
            trending.append(e["country"])
    event = infer_event_countries(post.get("title", ""), post.get("source_summary") or post.get("summary") or "")
    srcs = source_countries(post.get("sources"))
    return {
        "trending_in": trending,
        "trending_evidence": evidence,
        "event_countries": event["countries"],
        "event_confidence": event["confidence"],
        "source_countries": {c: n for c, n in srcs.items() if c},
        "unknown_publishers": srcs.get("", []),
    }
