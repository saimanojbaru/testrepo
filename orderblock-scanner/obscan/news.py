"""Real-time news for the News tab: NSE filings and market headlines, each with the source's own time,
the time this app recorded it (both to the second) and the gap between the two.

Display only: nothing here feeds an alert, a tier, a grade, a plan, a cost or the forward test
(``tests/test_news.py`` checks that no engine module imports it).

Where each time comes from
* NSE filings: NSE's RSS feed of corporate announcements. ``pubDate`` is when NSE published the
  filing, Indian time to the second, with no zone written. A PDF's file name starts with the company's
  NSE symbol and carries a stamp (ddmmyyyyHHMMSS) that matches the time the file reached NSE; the app
  shows it as "filed".
* Outlet feeds (markets, economy and company news from ET, Business Standard, CNBC-TV18, Mint, BusinessLine,
  NDTV Profit and Business Today; BBC Business and OilPrice.com for the world): the RSS ``pubDate``, the outlet's
  own publication time, to the second, with its zone (Business Today writes it in ISO 8601).
* Official releases (RBI press releases, the US Federal Reserve): the RSS ``pubDate``, the time of release. Only
  the releases that can move a market are kept (``SourceSpec.keep`` and ``skip``): not the RBI's daily auction
  notices or the Fed's bank-supervision notices.
* GDELT: the GDELT Project's DOC 2.0 API. ``seendate`` is when GDELT's crawler first saw the article,
  in 15-minute batches. It is not the outlet's time, and it is up to 15 minutes coarse.

Every feed is untrusted input: a size cap, no DTDs (so no entity tricks), tags stripped from the text,
and only http(s) links kept.
"""

from __future__ import annotations

import email.utils
import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

from .drivers import weights_of
from .indices import BY_SYMBOL
from .stocknames import FNO_NAMES, NOT_FOLLOWED_BY, NOT_PRECEDED_BY
from .timeutil import IST, IST_OFFSET_SEC, to_epoch

NSE_RSS = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"
ET_RSS = "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"
ET_ECO_RSS = "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms"
ET_IND_RSS = "https://economictimes.indiatimes.com/industry/rssfeeds/13352306.cms"
BS_RSS = "https://www.business-standard.com/rss/markets-106.rss"
BS_ECO_RSS = "https://www.business-standard.com/rss/economy-102.rss"
BS_CO_RSS = "https://www.business-standard.com/rss/companies-101.rss"
CNBC_RSS = "https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml"
MINT_RSS = "https://www.livemint.com/rss/markets"
MINT_ECO_RSS = "https://www.livemint.com/rss/economy"
MINT_CO_RSS = "https://www.livemint.com/rss/companies"
BL_RSS = "https://www.thehindubusinessline.com/markets/feeder/default.rss"
BL_ECO_RSS = "https://www.thehindubusinessline.com/economy/feeder/default.rss"
BL_CO_RSS = "https://www.thehindubusinessline.com/companies/feeder/default.rss"
NDTV_RSS = "https://feeds.feedburner.com/ndtvprofit-latest"
BT_RSS = "https://www.businesstoday.in/rssfeeds?id=home"
RBI_RSS = "https://www.rbi.org.in/pressreleases_rss.xml"
FED_RSS = "https://www.federalreserve.gov/feeds/press_all.xml"
BBC_RSS = "https://feeds.bbci.co.uk/news/business/rss.xml"
OIL_RSS = "https://oilprice.com/rss/main"
GDELT_DOC = "https://api.gdeltproject.org/api/v2/doc/doc"
# Indian outlets (FIPS country code IN) in English, on the market. GDELT asks for one request per 5 seconds.
GDELT_QUERY = '(sensex OR nifty OR "stock market" OR sebi OR "reserve bank") sourcecountry:IN sourcelang:eng'
GDELT_RECORDS = 75

MAX_FEED_BYTES = 2_000_000  # a feed is a few kilobytes; anything near this is not a feed
MAX_ROWS = 120              # items read from one reply
TITLE_MAX = 220
TEXT_MAX = 200
FILED_BEFORE_SEC = 3 * 86400  # a file-name stamp further back than this from NSE's time is not trusted
FILED_AFTER_SEC = 60          # nor one later than NSE's own time (a small clock difference allowed)
WEIGHT_FLOOR = 0.02           # index weights below 2% are not worth a tag
FILING, HEADLINE = "filing", "headline"


class NewsError(RuntimeError):
    """A source could not be read or did not send a feed (the message is safe to show)."""


@dataclass(frozen=True)
class SourceSpec:
    key: str          # "nse", "et", "bs_eco", "fed", ...
    name: str         # as the app shows it
    kind: str         # FILING or HEADLINE
    time_label: str   # what the source's own time means
    poll_sec: int     # seconds between reads, 07:00-23:00 Indian time
    parser: str       # "nse", "rss", "gdelt" or "sample"
    url: str = ""
    group: str = "markets"      # for Settings: "filings", "markets", "economy", "companies" or "world"
    slow_at_night: bool = True  # read five times less often 23:00-07:00 (not for news from abroad)
    keep: str = ""              # if set, only items whose title matches this pattern (case ignored)
    skip: str = ""              # items whose title matches this pattern are dropped (case ignored)

    def wanted(self, title: str) -> bool:
        if self.keep and not re.search(self.keep, title, re.IGNORECASE):
            return False
        return not (self.skip and re.search(self.skip, title, re.IGNORECASE))


NSE = SourceSpec("nse", "NSE filings", FILING, "NSE published", 30, "nse", NSE_RSS, "filings")
ET_MARKETS = SourceSpec("et", "ET Markets", HEADLINE, "Published", 60, "rss", ET_RSS)
BUSINESS_STANDARD = SourceSpec("bs", "Business Standard", HEADLINE, "Published", 120, "rss", BS_RSS)
# These three send the whole feed on every read (no "unchanged" replies): CNBC-TV18's is about 47 KB compressed,
# Mint's 9 KB, BusinessLine's 11 KB (24 Dec 2026), hence two minutes for the two big ones.
CNBC_TV18 = SourceSpec("cnbc", "CNBC-TV18", HEADLINE, "Published", 120, "rss", CNBC_RSS)
MINT = SourceSpec("mint", "Mint", HEADLINE, "Published", 60, "rss", MINT_RSS)
BUSINESSLINE = SourceSpec("bl", "BusinessLine", HEADLINE, "Published", 120, "rss", BL_RSS)
# NDTV Profit and Business Today send their whole feed on every read too (6 KB and 22 KB).
NDTV_PROFIT = SourceSpec("ndtv", "NDTV Profit", HEADLINE, "Published", 120, "rss", NDTV_RSS,
                         skip=r"\b(?:gold|silver) (?:rate|price)s? today\b|\bpetrol(?:,| and) diesel prices? today\b")
BUSINESS_TODAY = SourceSpec("bt", "Business Today", HEADLINE, "Published", 180, "rss", BT_RSS)
GDELT = SourceSpec("gdelt", "GDELT", HEADLINE, "GDELT saw", 300, "gdelt")  # it updates in 15-minute batches

# Economy and company news, as each outlet files it. ET's and Business Standard's feeds answer "unchanged" when
# nothing is new; the others send the whole feed (10-16 KB), hence the slower reads.
ET_ECONOMY = SourceSpec("et_eco", "ET Economy", HEADLINE, "Published", 120, "rss", ET_ECO_RSS, "economy")
BS_ECONOMY = SourceSpec("bs_eco", "BS Economy", HEADLINE, "Published", 120, "rss", BS_ECO_RSS, "economy")
MINT_ECONOMY = SourceSpec("mint_eco", "Mint Economy", HEADLINE, "Published", 300, "rss", MINT_ECO_RSS, "economy")
BL_ECONOMY = SourceSpec("bl_eco", "BusinessLine Economy", HEADLINE, "Published", 300, "rss", BL_ECO_RSS, "economy")
# The RBI's own releases: policy, rates, actions against banks. Its daily auction and money-market notices are not
# news a trader acts on.
RBI = SourceSpec("rbi", "RBI press releases", HEADLINE, "Released", 120, "rss", RBI_RSS, "economy",
                 skip=r"\bauction\b|\bmoney market operations\b|\btreasury bills?\b|\bt-bills?\b|\bunderwriting\b"
                      r"|\bvariable rate (?:reverse )?repo\b|\bstate government securities\b|\bweekly statistical\b"
                      r"|\breserve money\b|\bsovereign gold bond\b|\bco-?operative bank\b|\bsahakari\b")
ET_INDUSTRY = SourceSpec("et_ind", "ET Industry", HEADLINE, "Published", 120, "rss", ET_IND_RSS, "companies")
BS_COMPANIES = SourceSpec("bs_co", "BS Companies", HEADLINE, "Published", 120, "rss", BS_CO_RSS, "companies")
MINT_COMPANIES = SourceSpec("mint_co", "Mint Companies", HEADLINE, "Published", 180, "rss", MINT_CO_RSS, "companies")
BL_COMPANIES = SourceSpec("bl_co", "BusinessLine Companies", HEADLINE, "Published", 180, "rss", BL_CO_RSS,
                          "companies")

# From abroad, read at the same pace all night: the Fed's decisions land around 23:30-00:30 Indian time, and crude
# trades while India sleeps. The Fed's feed is kept to monetary policy, not its bank-supervision notices.
FED = SourceSpec("fed", "US Federal Reserve", HEADLINE, "Released", 120, "rss", FED_RSS, "world", False,
                 keep=r"\bFOMC\b|\bFederal Open Market Committee\b|\bmonetary policy\b|\bdiscount rate\b"
                      r"|\bfederal funds\b|\beconomic projections\b|\bPowell\b|\bBeige Book\b",
                 skip=r"\bschedule\b|\bCollege Fed\b")
BBC_BUSINESS = SourceSpec("bbc", "BBC Business", HEADLINE, "Published", 300, "rss", BBC_RSS, "world", False)
OILPRICE = SourceSpec("oil", "OilPrice.com", HEADLINE, "Published", 300, "rss", OIL_RSS, "world", False)
SAMPLE = SourceSpec("sample", "Practice samples", HEADLINE, "Sample time", 20, "sample")
LIVE_SOURCES: tuple[SourceSpec, ...] = (
    NSE, ET_MARKETS, BUSINESS_STANDARD, CNBC_TV18, MINT, BUSINESSLINE, NDTV_PROFIT, BUSINESS_TODAY, GDELT,
    ET_ECONOMY, BS_ECONOMY, MINT_ECONOMY, BL_ECONOMY, RBI,
    ET_INDUSTRY, BS_COMPANIES, MINT_COMPANIES, BL_COMPANIES,
    FED, BBC_BUSINESS, OILPRICE)
SOURCE_GROUPS = {"filings": "Exchange filings", "markets": "Markets", "economy": "Economy and policy",
                 "companies": "Companies and industry", "world": "World"}
ALL_SOURCES: dict[str, SourceSpec] = {s.key: s for s in (*LIVE_SOURCES, SAMPLE)}


@dataclass(frozen=True)
class NewsItem:
    key: str                      # one per filing or article, the same from every source that lists it
    source: str                   # a SourceSpec key
    kind: str                     # FILING or HEADLINE
    title: str                    # the company for a filing, the headline for an article
    text: str                     # a filing's subject, an article's outlet (GDELT) or ""
    link: str                     # http(s) link to the filing or article, or ""
    published: int | None         # the source's own time, UTC epoch seconds (see time_label)
    filed: int | None = None      # NSE only: the stamp in the file name
    symbols: tuple[str, ...] = ()
    recorded: int = 0             # when this app first got it, UTC epoch seconds (the phone's clock)
    backlog: bool = False         # already out before the app started: its gap is not lag

    @property
    def gap(self) -> int | None:
        return None if self.published is None else self.recorded - self.published


# ----- times ---------------------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"), start=1)}
_NSE_TIME = re.compile(r"\s*(\d{1,2})-([A-Za-z]{3})-(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})\s*")
_PDF_STAMP = re.compile(r"^([^_/]+)_(\d{2})(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})_")
_XBRL_STAMP = re.compile(r"_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})\d{0,3}\.xml$", re.IGNORECASE)
_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,19}$")


def _ist(year: int, month: int, day: int, hour: int, minute: int, second: int) -> int | None:
    try:
        return to_epoch(datetime(year, month, day, hour, minute, second))  # naive: Indian time
    except ValueError:
        return None


def nse_time(text: str | None) -> int | None:
    """``24-Dec-2026 01:43:03`` (Indian time, as NSE writes it) -> UTC epoch seconds."""
    m = _NSE_TIME.fullmatch(text or "")
    month = _MONTHS.get(m.group(2).lower()) if m else None
    if m is None or month is None:
        return None
    return _ist(int(m[3]), month, int(m[1]), int(m[4]), int(m[5]), int(m[6]))


def rfc822_time(text: str | None) -> int | None:
    """An RSS ``pubDate`` such as ``Thu, 24 Dec 2026 02:36:28 +0530``; a date without a zone is read as Indian time."""
    try:
        dt = email.utils.parsedate_to_datetime((text or "").strip())
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    return int((dt if dt.tzinfo else dt.replace(tzinfo=IST)).timestamp())


def feed_time(text: str | None) -> int | None:
    """A feed's date: RFC 822 as RSS asks, or ISO 8601 (``2026-12-24T09:58:15+05:30``) as some outlets write it.
    A date without a zone is read as Indian time."""
    found = rfc822_time(text)
    if found is not None:
        return found
    raw = (text or "").strip()
    if not raw[:4].isdigit():
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return None
    return int((dt if dt.tzinfo else dt.replace(tzinfo=IST)).timestamp())


def gdelt_time(text: str | None) -> int | None:
    """GDELT's ``seendate``, ``20261223T221500Z`` (UTC)."""
    try:
        return int(datetime.strptime((text or "").strip(), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return None


def nse_file_facts(link: str) -> tuple[str | None, int | None]:
    """The NSE symbol and filing stamp a filing's file name carries, when it carries them."""
    name = urllib.parse.unquote(urllib.parse.urlsplit(link).path.rsplit("/", 1)[-1])
    m = _PDF_STAMP.match(name)
    if m:
        symbol = m[1].upper()
        stamp = _ist(int(m[4]), int(m[3]), int(m[2]), int(m[5]), int(m[6]), int(m[7]))
        return (symbol if _SYMBOL.match(symbol) else None), stamp
    x = _XBRL_STAMP.search(name)
    if x:
        return None, _ist(int(x[1]), int(x[2]), int(x[3]), int(x[4]), int(x[5]), int(x[6]))
    return None, None


def hms(ts: int | None) -> str:
    """Indian time of day to the second, as the app shows it."""
    if ts is None:
        return "--:--:--"
    sec = (ts + IST_OFFSET_SEC) % 86400
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def gap_text(gap: int | None) -> str:
    if gap is None:
        return "no time"
    sign, g = ("-" if gap < 0 else ""), abs(gap)
    if g < 60:
        return f"{sign}{g} s"
    if g < 3600:
        return f"{sign}{g // 60} m {g % 60:02d} s"
    if g < 2 * 86400:
        return f"{sign}{g // 3600} h {g % 3600 // 60:02d} m"
    return f"{sign}{g // 86400} d"


# ----- untrusted text --------------------------------------------------------------------------------
_TAG = re.compile(r"<[^>]{0,2000}>")
_ROOT = re.compile(rb"<[A-Za-z]")


def clean(text: str | None, limit: int) -> str:
    """Plain text: markup removed, entities decoded, spaces folded, cut to ``limit`` characters."""
    out = " ".join(html.unescape(_TAG.sub(" ", text or "")).split())
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def safe_link(url: str | None) -> str:
    text = (url or "").strip()
    parts = urllib.parse.urlsplit(text)
    return text if parts.scheme in ("https", "http") and parts.netloc and len(text) <= 1000 else ""


def _xml_root(raw: bytes, source: str) -> ET.Element:
    if len(raw) > MAX_FEED_BYTES:
        raise NewsError(f"{source} sent more than a feed's worth of data")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:256]:
        # UTF-16 or UTF-32 would hide a DTD from the byte check below; every feed read here is UTF-8
        raise NewsError(f"{source} sent a feed in a two-byte encoding; refused")
    start = _ROOT.search(raw)
    prolog = raw[: start.start()] if start else raw[:8192]
    if b"<!DOCTYPE" in prolog or b"<!ENTITY" in prolog:
        raise NewsError(f"{source} sent a document with a DTD; refused")  # entity tricks need one
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise NewsError(f"{source} did not send a feed ({exc})") from exc


def filing_key(link: str) -> str:
    return "nse:" + urllib.parse.urlsplit(link).path  # nseindia.com and nseindia.in serve the same files


def headline_key(link: str) -> str:
    parts = urllib.parse.urlsplit(link)
    host = parts.netloc.lower().removeprefix("www.")
    return f"web:{host}{parts.path.rstrip('/')}"  # the same article from an outlet's feed and from GDELT


# ----- parsers ---------------------------------------------------------------------------------------
def _nse_subject(description: str | None) -> str:
    """NSE writes '<company> has informed the Exchange about ... |SUBJECT: <subject>'; the subject is the news."""
    text = description or ""
    head, _, subject = text.partition("|SUBJECT:")
    return clean(subject or head, TEXT_MAX)


def parse_nse(raw: bytes) -> list[NewsItem]:
    out = []
    for item in _xml_root(raw, "NSE").iter("item"):
        company, link = clean(item.findtext("title"), 120), safe_link(item.findtext("link"))
        if not company or not link:
            continue
        published = nse_time(item.findtext("pubDate"))
        symbol, filed = nse_file_facts(link)
        if filed is not None and (published is None or not
                                  published - FILED_BEFORE_SEC <= filed <= published + FILED_AFTER_SEC):
            filed = None
        out.append(NewsItem(filing_key(link), NSE.key, FILING, company, _nse_subject(item.findtext("description")),
                            link, published, filed, (symbol,) if symbol else ()))
        if len(out) >= MAX_ROWS:
            break
    return out


def parse_rss(raw: bytes, source: str) -> list[NewsItem]:
    spec = ALL_SOURCES[source]
    out = []
    for item in _xml_root(raw, spec.name).iter("item"):
        title = clean(item.findtext("title"), TITLE_MAX)
        link = safe_link(item.findtext("link") or item.findtext("guid"))
        if not title or not link or not spec.wanted(title):
            continue
        published = feed_time(item.findtext("pubDate"))
        out.append(NewsItem(headline_key(link), source, HEADLINE, title, "", link, published))
        if len(out) >= MAX_ROWS:
            break
    return out


def parse_gdelt(raw: bytes) -> list[NewsItem]:
    if len(raw) > MAX_FEED_BYTES:
        raise NewsError("GDELT sent more than a feed's worth of data")
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return []
    try:
        data = json.loads(text, strict=False)  # GDELT's titles can carry raw control characters
    except json.JSONDecodeError:
        raise NewsError("GDELT: " + clean(text.splitlines()[0], 140)) from None  # it answers limits in plain text
    rows = data.get("articles", []) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise NewsError("GDELT sent an unexpected reply")
    out = []
    for row in rows[:MAX_ROWS]:
        if not isinstance(row, dict):
            continue
        title, link = clean(row.get("title"), TITLE_MAX), safe_link(row.get("url"))
        if title and link:
            out.append(NewsItem(headline_key(link), GDELT.key, HEADLINE, title, clean(row.get("domain"), 60), link,
                                gdelt_time(row.get("seendate"))))
    return out


def gdelt_url(query: str = GDELT_QUERY) -> str:
    params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": GDELT_RECORDS,
              "sort": "datedesc", "timespan": "24h"}
    return f"{GDELT_DOC}?{urllib.parse.urlencode(params)}"


# ----- which stocks and indices an item names ----------------------------------------------------------
# "Nifty" alone is the Nifty 50; "Nifty Bank", "Bank Nifty", "Nifty IT", "Nifty 500" and the like are other indices.
_SECTOR_AFTER = (r"(?!\s*(?:Bank|IT|Auto|Pharma|Metal|Realty|FMCG|PSU|Media|Energy|Midcap|Smallcap|Next|Fin\w*"
                 r"|\d{3})\b)")
_INDEX_PATTERNS = {
    "NIFTY": r"(?<![A-Za-z0-9])(?<!Bank )(?<!Fin )(?:Nifty|NIFTY)(?:\s?50)?(?![A-Za-z0-9])" + _SECTOR_AFTER,
    "SENSEX": r"(?<![A-Za-z])(?:Sensex|SENSEX)(?![A-Za-z])",
    "BANKNIFTY": r"(?<![A-Za-z])(?:Bank Nifty|BankNifty|Nifty Bank|BANKNIFTY|NIFTY BANK)(?![A-Za-z])",
    "BANKEX": r"(?<![A-Za-z])(?:Bankex|BANKEX)(?![A-Za-z])",
    "FINNIFTY": r"(?<![A-Za-z])(?:Fin Nifty|FinNifty|FINNIFTY|Nifty Financial Services)(?![A-Za-z])",
    "MIDCPNIFTY": r"(?<![A-Za-z])(?:MIDCPNIFTY|Nifty Midcap Select|Midcap Select)(?![A-Za-z])",
}
STOCK_NAMES = FNO_NAMES  # every F&O stock, by the names headlines use (obscan.stocknames)


def _words(names: Iterable[str]) -> str:
    def one(name: str) -> str:
        after, before = NOT_FOLLOWED_BY.get(name), NOT_PRECEDED_BY.get(name, ())
        guard = rf"(?!\s+(?:{'|'.join(map(re.escape, after))})\b)" if after else ""
        return "".join(rf"(?<!{re.escape(w)} )" for w in before) + re.escape(name) + guard
    return r"(?<![A-Za-z0-9&])(?:" + "|".join(one(n) for n in names) + r")(?![A-Za-z0-9&])"


@lru_cache(maxsize=8)
def _patterns(watch: tuple[str, ...]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The name table, plus each watched symbol the table lacks, as written and (if a word) in title case."""
    table = {**{s: p for s, p in _INDEX_PATTERNS.items()}, **{s: _words(n) for s, n in STOCK_NAMES.items()}}
    for symbol in watch:
        if symbol not in table and len(symbol) >= 3:
            forms = [symbol] + ([symbol.title()] if symbol.isalpha() and len(symbol) >= 4 else [])
            table[symbol] = _words(forms)
    return tuple((s, re.compile(p)) for s, p in table.items())


def find_symbols(text: str, watch: Iterable[str] = ()) -> tuple[str, ...]:
    return tuple(symbol for symbol, rx in _patterns(tuple(watch)) if rx.search(text))


def symbol_spans(text: str, watch: Iterable[str] = ()) -> list[tuple[str, int, int]]:
    """Each place the text names a stock or an index: (symbol, start, end). It lets "Hindustan Zinc" be blanked
    before themes are read (it is no news about zinc), and tells the order winner from the buyer."""
    return [(symbol, *m.span()) for symbol, rx in _patterns(tuple(watch)) for m in rx.finditer(text)]


def company_key(name: str) -> str:
    """'Smartlink Holdings Limited' and 'SMARTLINK HOLDINGS LTD' -> the same key."""
    words = re.sub(r"[^a-z0-9& ]", " ", name.lower()).split()
    while words and words[-1] in ("limited", "ltd"):
        words.pop()
    return " ".join(words)


def index_weights(symbols: Iterable[str]) -> list[dict[str, object]]:
    """The two indices the first weighted stock moves most, for the tag: '11.1% of Nifty 50'."""
    for symbol in symbols:
        rows = [(i, w) for i, w in weights_of(symbol) if w >= WEIGHT_FLOOR][:2]
        if rows:
            return [{"symbol": symbol, "index": BY_SYMBOL[i].name if i in BY_SYMBOL else i, "pct": round(w * 100, 1)}
                    for i, w in rows]
    return []
