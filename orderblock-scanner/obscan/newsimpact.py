"""What a news item may move: the sectors and F&O stocks it touches, and why, in plain words.

Three kinds of link, strongest first:

* named - the item names the stock or index (``news.find_symbols``; for an NSE filing, the filing's company). When
  the wording reads as company news with a usual direction (an order win, a downgrade, profit up or down, an FDA
  warning letter), the link says which way.
* theme - the headline is about something a group of stocks depends on (``newsthemes``): crude oil, the rupee,
  interest rates, the monsoon... Which way each group usually goes is the textbook link, written down with its
  reason; the app has not measured it. When the headline says which way the theme moved ("crude falls"), the link
  says whether that usually helps or hurts the group.
* peer - for results and company news, the named stock's sector peers, which often move the same way, less strongly
  (read-across).

Company names are blanked before themes are read, so "Hindustan Zinc profit jumps" is not news about zinc prices.
Also: when the item came (before the open, market hours, after the close, overnight, weekend). How the linked
stocks have traded since is the live tracker's (``obscan.newstrack``).

Display only: it reads an item's words and prices the app already has, and changes no alert, tier, grade, plan,
cost or the forward test (``tests/test_news.py`` checks that no engine module imports it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .config import NSE_CLOSE_MIN, NSE_OPEN_MIN
from .news import FILING, NewsItem, symbol_spans
from .newsthemes import THEMES, Exposure, Theme
from .sectors import INDEX, OTHER, SECTOR_MEMBERS, is_index, sector_of
from .stocknames import FNO_NAMES
from .timeutil import ist_day, ist_seconds_of_day

SECTOR_LABEL = {
    "BANK": "Private banks", "PSU BANK": "PSU banks", "NBFC": "NBFCs and lenders", "INSURANCE": "Insurance",
    "CAP MKTS": "Exchanges and brokers", "IT": "IT services", "AUTO": "Autos", "FMCG": "FMCG", "PHARMA": "Pharma",
    "HEALTHCARE": "Hospitals", "METAL": "Metals and mining", "OIL & GAS": "Oil and gas", "POWER": "Power",
    "CAP GOODS": "Capital goods", "DEFENCE": "Defence", "CEMENT": "Cement", "CHEM": "Chemicals",
    "CONSUMER": "Consumer", "REALTY": "Real estate", "TELECOM": "Telecom", "LOGISTICS": "Transport",
    "NEW-AGE": "Internet", "CONGLOMERATE": "Conglomerate", INDEX: "Whole market", OTHER: "Other",
}
# Sectors whose companies sell much the same thing, so one company's results say something about the others. Not
# metals (steel, aluminium and zinc move apart), oil and gas (retailers and producers gain from opposite prices),
# power or capital goods.
PEER_SECTORS = frozenset({"BANK", "PSU BANK", "NBFC", "INSURANCE", "CAP MKTS", "IT", "AUTO", "FMCG", "PHARMA",
                          "DEFENCE", "CEMENT", "REALTY", "TELECOM"})
MAX_PEERS = 5
MAX_LINKS = 6
MAX_SECTORS = 6
NEAR_BEFORE, NEAR_AFTER = 2, 5  # words read either side of a theme's name for which way it moved

SESSIONS = {"pre_open": "Before the open", "market": "Market hours", "after_close": "After the close",
            "overnight": "Overnight", "weekend": "Weekend"}

_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
_BREAK = re.compile(r"[:;,|()\u2013\u2014]|\s-\s")
_BREAK_WORDS = frozenset({"as", "while", "amid", "but", "despite", "though", "although", "after", "even"})
_UP = frozenset("rise rises rising rose risen surge surges surged surging jump jumps jumped soar soars soared climb "
                "climbs climbed gain gains gained rally rallies rallied spike spikes spiked up higher increase "
                "increases increased rebound rebounds rebounded firm firms firmer strengthen strengthens "
                "strengthened high highs hike hikes hiked peak peaks tops raise raises raised".split())
_DOWN = frozenset("fall falls falling fell drop drops dropped decline declines declined slump slumps slumped plunge "
                  "plunges plunged slide slides slid tumble tumbles tumbled sink sinks sank lower lowers lowered "
                  "down ease eases eased easing cool cools cooled cooling dip dips dipped weaken weakens weakened "
                  "weak weaker low lows crash crashes crashed slip slips slipped retreat retreats retreated soften "
                  "softens softened cut cuts correction corrects corrected pare pares pared paring".split())
_FLAT = frozenset("steady unchanged flat stable holds hold pause pauses paused".split())
_PROPER_BEFORE = re.compile(r"[A-Z][\w&.'-]*\s+$")  # "Vedanta Aluminium", "Hindustan Copper": a company's name
_NOT = frozenset("not no never won't didn't doesn't don't can't cannot unlikely".split())
# After a price theme's name, these say the move that follows is a quantity, not the price: "crude imports fall".
_QUANTITY = frozenset("imports exports output production supply sales stocks inventories inventory shipments "
                      "refining processing consumption purchases buying demand reserves".split())

_rx = re.compile
_ORDER = _rx(r"\b(?:bag(?:s|ged)?|bagging|wins?|won|secures?|secured|receives?|received|clinch(?:es|ed)?|lands?"
             r"|landed|awarded|gets?|bags)\b[^.]{0,40}\b(?:orders?|contracts?|deals?|projects?)\b|\border wins?\b",
             re.IGNORECASE)
_FROM = _rx(r"\bfrom\b", re.IGNORECASE)
# NSE filing subjects. Results come as "Financial Result Updates", "Integrated Filing- Financial" or "Financial
# Results"; a clarification or a meeting intimation names results without being them. Orders have their own subject.
_RESULTS_FILING = _rx(r"\bfinancial results?\b|\bintegrated filing\W*financial\b|\b(?:audited|unaudited|quarterly) "
                      r"results\b", re.IGNORECASE)
_NOT_RESULTS = _rx(r"\bclarification\b|\bintimation\b|\bnewspaper\b", re.IGNORECASE)
_ORDER_FILING = _rx(r"\bbagging/receiving of orders\b", re.IGNORECASE)
_GOOD = _rx(r"\bbuyback\b|\bupgrade[sd]?\b|\bbeats? (?:estimates|expectations"
            r"|street)\b|\brecord (?:profit|revenue|sales|orders?)\b|\b(?:net )?(?:profit|revenue|sales|earnings"
            r"|ebitda)\b[^.]{0,25}\b(?:jumps?|jumped|rises?|rose|surges?|surged|soars?|soared|doubles?|doubled|grows?"
            r"|grew|climbs?|up)\b|\b(?:usfda|fda|dcgi) (?:approval|nod)\b|\b(?:gets|receives|wins) (?:usfda |fda )?"
            r"(?:approval|nod)\b", re.IGNORECASE)
_BAD = _rx(r"\bdowngrade[sd]?\b|\bmiss(?:es|ed)? (?:estimates|expectations)\b|\b(?:net )?(?:profit|revenue|sales"
           r"|earnings|ebitda)\b[^.]{0,25}\b(?:falls?|fell|drops?|dropped|declines?|declined|slumps?|plunges?"
           r"|plunged|dips?|dipped|slides?|down|shrinks?)\b|\bloss (?:widens|widened)\b|\bwarning letter\b"
           r"|\bimport alert\b|\bform 483\b|\bfire\b|\bshutdown\b|\b(?:workers'?|labour|labor) strike\b|\braids?\b"
           r"|\braided\b|\bpenalt(?:y|ies)\b|\bfined\b|\bfraud\b|\bresign(?:s|ed|ation)?\b|\bdefaults?\b"
           r"|\bdefaulted\b|\bsebi (?:order|bans?|bars?)\b|\bprobe\b|\bstake sale\b|\boffer for sale\b|\bofs\b",
           re.IGNORECASE)
_COMPANY_NEWS = _rx(r"\b(?:q[1-4]|quarter(?:ly)?|results?|earnings|profit|revenue|ebitda|margins?|guidance"
                    r"|outlook|orders?|contracts?|acquisition|acquires?|merger|demerger|stake|buyback|dividend)\b",
                    re.IGNORECASE)


@dataclass(frozen=True)
class Link:
    kind: str                  # "named", "theme" or "peer"
    label: str                 # "Named", "Fuel retailers", "Same sector as TCS"
    symbols: tuple[str, ...]
    effect: int                # +1 usually helped, -1 usually hurt, 0 not said or mixed
    why: str
    when_up: int = 0           # theme links: the textbook direction when the theme rises
    theme: str = ""            # theme links: "Crude oil"
    move: int = 0              # theme links: which way the headline says the theme moved (0: not said)
    rises: str = ""            # theme links: "crude rises"

    def row(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": self.label, "symbols": list(self.symbols), "effect": self.effect,
                "why": self.why, "when_up": self.when_up, "theme": self.theme, "move": self.move,
                "rises": self.rises}


@dataclass(frozen=True)
class Impact:
    sectors: tuple[str, ...]
    links: tuple[Link, ...]
    themes: tuple[str, ...]

    def symbols(self) -> tuple[str, ...]:
        """Every stock and index the item touches, the strongest links first."""
        return tuple(dict.fromkeys(s for link in self.links for s in link.symbols))

    def row(self) -> dict[str, Any]:
        return {"sectors": [{"key": s, "label": SECTOR_LABEL.get(s, s.title())} for s in self.sectors],
                "links": [link.row() for link in self.links], "themes": list(self.themes)}


NO_IMPACT = Impact((), (), ())


def session_of(ts: int | None) -> str | None:
    """When an item came, by the market's clock (Indian time; exchange holidays are not known to the app)."""
    if ts is None:
        return None
    if (ist_day(ts) + 3) % 7 >= 5:  # 1 Jan 1970 was a Thursday
        return "weekend"
    minute = ist_seconds_of_day(ts) // 60
    if minute < 7 * 60 or minute >= 23 * 60:
        return "overnight"
    if minute < NSE_OPEN_MIN:
        return "pre_open"
    return "market" if minute < NSE_CLOSE_MIN else "after_close"


def _mask(text: str) -> str:
    """The text with every company and index name blanked out (same length, so positions hold)."""
    chars = list(text)
    for _, start, end in symbol_spans(text):
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _scan(words: list[tuple[int, int, str]], text: str, start: int, step: int, limit: int,
          price: bool = False) -> tuple[int, int]:
    """The first word that says up, down or flat, walking from word ``start`` (not included) one way, stopping at a
    clause break (or, for a price, at a quantity). Returns (distance, direction), distance 0 when none. A direction
    after "not" ("may not rise") says nothing."""
    i = start
    for distance in range(1, limit + 1):
        j = i + step
        if not 0 <= j < len(words):
            break
        lo, hi = (words[i][1], words[j][0]) if step > 0 else (words[j][1], words[i][0])
        word = words[j][2]
        if _BREAK.search(text[lo:hi]) or word in _BREAK_WORDS or (price and step > 0 and word in _QUANTITY):
            break
        negated = j > 0 and words[j - 1][2] in _NOT
        if word in _UP or word in _DOWN or word in _FLAT:
            return distance, 0 if negated or word in _FLAT else (1 if word in _UP else -1)
        i = j
    return 0, 0


def _near(text: str, span: tuple[int, int], price: bool = False) -> int:
    words = [(m.start(), m.end(), m.group().lower()) for m in _WORD.finditer(text)]
    inside = [i for i, w in enumerate(words) if w[1] > span[0] and w[0] < span[1]]
    if not inside:
        return 0
    after = _scan(words, text, inside[-1], 1, NEAR_AFTER, price)
    before = _scan(words, text, inside[0], -1, NEAR_BEFORE, price)
    found = [x for x in (after, before) if x[0]]
    return min(found, key=lambda x: x[0])[1] if found else 0  # the nearer; after wins a tie (min keeps the first)


def theme_move(theme: Theme, text: str, span: tuple[int, int]) -> int:
    """Which way the headline says the theme moved: its own wording anywhere first, then the words beside it."""
    up = bool(theme.up and theme.up.search(text))
    down = bool(theme.down and theme.down.search(text))
    if up != down:
        return 1 if up else -1
    return 0 if up else _near(text, span, theme.price)


def company_move(text: str) -> int:
    good, bad = bool(_GOOD.search(text) or _ORDER.search(text)), bool(_BAD.search(text))
    return 0 if good == bad else (1 if good else -1)


def order_winners(item: NewsItem) -> tuple[str, ...]:
    """The stocks an order or contract win is for: a filing's company, or the stocks a headline names that it does not
    name as the customer ("Ion Exchange bags order from Adani Power": Ion Exchange)."""
    if item.kind == FILING:
        return tuple(item.symbols)
    customers = buyers(item.title)
    return tuple(s for s in item.symbols if s not in customers and not is_index(s))


def buyers(text: str) -> frozenset[str]:
    """Stocks named after "from" in an order headline ("Ion Exchange bags order from Adani Power"): the customer,
    not the winner."""
    order = _ORDER.search(text)
    after = _FROM.search(text, order.start()) if order else None
    if after is None:
        return frozenset()
    return frozenset(symbol for symbol, start, _ in symbol_spans(text) if start > after.start())


def _in_a_name(text: str, start: int) -> bool:
    """The theme's word is capitalised right after another capitalised word: part of a company's name."""
    return text[start:start + 1].isupper() and bool(_PROPER_BEFORE.search(text[:start]))


def _effect(when_up: int, move: int) -> int:
    return when_up * move


def _named_links(named: tuple[str, ...], move: int, text: str) -> list[Link]:
    if not named:
        return []
    customers = buyers(text) if move > 0 else frozenset()
    subjects = tuple(s for s in named if s not in customers)
    stocks = [s for s in subjects if not is_index(s)]
    if move and stocks:
        word = "good" if move > 0 else "bad"
        why = (f"The item names it, and its wording reads as {word} news for the company (the usual reading of "
               "such news, not a tested rule).")
    else:
        why = "The item names it."
    links = [Link("named", "Named", subjects, move if stocks else 0, why)] if subjects else []
    if customers & set(named):
        links.append(Link("named", "Named as the customer", tuple(s for s in named if s in customers), 0,
                          "The item names it as the buyer in an order, not the company that won it."))
    return links


def _peers(named: tuple[str, ...], move: int, text: str) -> Link | None:
    customers = buyers(text) if move > 0 else frozenset()
    stocks = [s for s in named if not is_index(s) and s not in customers]
    if len(stocks) != 1 or not _COMPANY_NEWS.search(text):
        return None
    sector = sector_of(stocks[0])
    if sector not in PEER_SECTORS:
        return None
    peers = tuple(s for s in SECTOR_MEMBERS.get(sector, ()) if s in FNO_NAMES and s != stocks[0])[:MAX_PEERS]
    if not peers:
        return None
    return Link("peer", f"Same sector as {stocks[0]}", peers, move,
                "Results and big news at one company often move its peers the same way, less strongly "
                "(read-across).")


def _theme_links(text: str, named: tuple[str, ...], named_move: int) -> tuple[list[Link], list[str], int]:
    masked = _mask(text)
    links: list[Link] = []
    labels: list[str] = []
    for theme in THEMES:
        m = theme.find.search(masked)
        if m is None or (theme.unless is not None and theme.unless.search(text)):
            continue
        move = theme_move(theme, masked, m.span())
        group = {s for e in theme.exposures for s in e.symbols}
        if theme.company and set(named) & group:  # one company's news: it takes the direction, its group does not
            named_move = named_move or move
            continue
        if theme.price and not move and (set(named) & group or _in_a_name(masked, m.start())):
            continue  # "Vedanta Aluminium approves buyback": news about a company, not the metal's price
        labels.append(theme.label)
        for e in theme.exposures:
            links.append(_exposure_link(theme, e, move, named))
    return [x for x in links if x.symbols], labels, named_move


def _exposure_link(theme: Theme, e: Exposure, move: int, named: tuple[str, ...]) -> Link:
    symbols = tuple(s for s in e.symbols if s not in named)
    return Link("theme", e.label, symbols, _effect(e.when_up, move), e.why, e.when_up, theme.label, move,
                theme.rises)


def _dedupe(links: list[Link]) -> list[Link]:
    """One link per group of stocks: where two themes name the same group, the one that says which way wins."""
    out: dict[tuple[str, ...], Link] = {}
    for link in links:
        key = tuple(sorted(link.symbols))
        if key not in out or (link.effect and not out[key].effect):
            out[key] = link
    return list(out.values())


@lru_cache(maxsize=4096)
def _impact(text: str, named: tuple[str, ...]) -> Impact:
    named_move = company_move(text)
    themed, themes, named_move = _theme_links(text, named, named_move)
    themed = sorted(_dedupe(themed), key=lambda x: (-abs(x.effect), -abs(x.when_up)))
    links = _named_links(named, named_move, text) + themed
    peer = _peers(named, named_move, text)
    if peer is not None:
        links.append(peer)
    links = links[:MAX_LINKS]
    sectors = tuple(dict.fromkeys(sector_of(s) for x in links for s in x.symbols))
    return Impact(tuple(s for s in sectors if s != OTHER)[:MAX_SECTORS], tuple(links), tuple(themes))


def event_kind(item: NewsItem) -> str:
    """"results" for a quarterly results filing, "order" for an order or contract win (an NSE filing, or a report whose
    headline says so), else "other". Read from the filing's subject or the headline only."""
    if item.kind != FILING:
        return "order" if _ORDER.search(item.title) else "other"
    if _RESULTS_FILING.search(item.text) and not _NOT_RESULTS.search(item.text):
        return "results"
    return "order" if _ORDER_FILING.search(item.text) or _ORDER.search(item.text) else "other"


def impact_of(item: NewsItem) -> Impact:
    """An item's links. A filing is read by its subject, not the company's name ("Oil and Natural Gas Corporation"
    is no news about gas)."""
    text = item.text if item.kind == FILING else item.title
    if not text and not item.symbols:
        return NO_IMPACT
    return _impact(text or "", tuple(item.symbols))


def link_text(link: dict[str, Any], names: int = 4) -> str:
    """A link in words, as the Events tab and Telegram write it: "Fuel retailers likely hurt (BPCL IOC HINDPETRO)"."""
    symbols = " ".join(link["symbols"][:names])
    if link["kind"] == "named":
        verdict = {1: "good news for it", -1: "bad news for it"}.get(link["effect"], "")
        return f"{link['label']}: {symbols}" + (f", {verdict}" if verdict else "")
    if link["effect"]:
        return f"{link['label']} likely {'helped' if link['effect'] > 0 else 'hurt'} ({symbols})"
    if link["kind"] == "theme" and link["when_up"]:
        return f"{link['label']}: {'helped' if link['when_up'] > 0 else 'hurt'} when {link['rises']} ({symbols})"
    return f"{link['label']} ({symbols})"


def impact_text(impact: dict[str, Any], limit: int = 3) -> str:
    """One line for Telegram from a row's ``impact``: the sectors, then the strongest links."""
    if not impact or not impact.get("links"):
        return ""
    sectors = ", ".join(s["label"] for s in impact.get("sectors", []))
    parts = [link_text(x, 3) for x in impact["links"][:limit] if x["kind"] != "named"]
    return "; ".join(x for x in [f"Sectors: {sectors}" if sectors else "", *parts] if x)
