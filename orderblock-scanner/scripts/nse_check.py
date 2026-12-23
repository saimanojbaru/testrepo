"""Check the app's data against NSE's official end-of-day record, from answers of Claude's NSE connectors.

The phone and the Telegram bot cannot call an MCP server: the NSE connectors answer Claude, in a chat or
a Claude Code session. So the link is files. Ask Claude to fetch with the connectors and save each tool's
JSON answer as it came, then:

    python -I scripts/nse_check.py fetch 2026-12-22 minutes.json      # the app's 1-minute candles that day
    python -I scripts/nse_check.py candles minutes.json quotes.json [more answers ...]
    python -I scripts/nse_check.py actions techm.json vedl.json ... --from 2026-12-01

``fetch`` downloads a past session's 1-minute candles for the default watch list from Upstox's public
endpoint, with the app's own REST code (the calls ``UpstoxFeed.history()`` makes). A replay's ``today.json``
and ``past_*.json`` (``scripts/live_day.py``) have the same form, ``{symbol: [[ts, o, h, l, c, v, oi], ...]}``.

``candles`` compares those candles with NSE's daily rows, as get_bulk_quote, get_stock_history,
get_index_snapshot or get_index_history return them. Opens, highs and lows must agree to the paisa. The
close and the volume are reported, not judged: NSE sets the official close after the last trade, and its
volume counts trades the 1-minute candles do not carry. Exit status 1 when a level disagrees unexplained.

``actions`` turns get_corporate_actions answers into calendar lines for Settings (``2026-11-30 TECHM bonus
1:1``): splits, bonuses and demergers, the kinds that cut a stock's warm-up history (``obscan.calendar``).
Dividends and buybacks move a price too little to matter. The connector's adjustment factor is not used:
it reads 1.0 for a demerger (VEDL opened 63% lower on 30 Apr 2026) and 0.2 for TVSMOTOR's bonus preference
shares, which left the equity price alone.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IST = timezone(timedelta(hours=5, minutes=30))
TOLERANCE = 0.0051  # rupees: a paisa, and India VIX's two-decimal rounding of NSE's four
PAUSE_SEC = 0.15  # between requests to Upstox's public endpoint
# NSE's index names, as the connectors spell them, and the app's symbols. SENSEX and BANKEX are BSE's.
INDEX_NAMES = {"Nifty 50": "NIFTY", "Nifty Bank": "BANKNIFTY", "Nifty Financial Services": "FINNIFTY",
               "Nifty Midcap Select": "MIDCPNIFTY", "India VIX": "INDIAVIX"}
KINDS = ("demerger", "consolidation", "split", "sub-division", "bonus")
PREFERENCE = re.compile(r"\b(ncrps|preference)\b", re.IGNORECASE)
RATIO = re.compile(r"(\d+)\s*:\s*(\d+)")
FACE_VALUE = re.compile(r"from\s+r[se]\.?\s*(\d+)\D+?per share to\s+r[se]\.?\s*(\d+)", re.IGNORECASE)


# ----- candles ----------------------------------------------------------------------------------------
def nse_rows(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """Daily rows from any of the four connector answers: symbol (the app's), date, open, high, low,
    close, volume. A row without a close or a date is skipped; an index row may lack the others."""
    owner = answer.get("symbol") or answer.get("index")
    rows = answer.get("quotes") or answer.get("data") or answer.get("indices") or []
    out = []
    for row in rows:
        name = row.get("symbol") or row.get("indexName") or owner
        if row.get("close") is None or not row.get("date") or not name:
            continue
        out.append({"symbol": INDEX_NAMES.get(name, name), "date": row["date"], "open": row.get("open"),
                    "high": row.get("high"), "low": row.get("low"), "close": row["close"],
                    "volume": row.get("volume")})
    return out


def daily(minutes: dict[str, list[list[Any]]]) -> dict[tuple[str, str], dict[str, Any]]:
    """(symbol, IST date) -> the day's open, high, low, last trade, volume and last candle."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for symbol, rows in minutes.items():
        for ts, o, h, lo, c, v, *_ in sorted(rows, key=lambda r: r[0]):
            key = (symbol, datetime.fromtimestamp(ts, IST).date().isoformat())
            day = out.setdefault(key, {"open": o, "high": h, "low": lo, "volume": 0.0})
            day["high"], day["low"] = max(day["high"], h), min(day["low"], lo)
            day["close"], day["volume"], day["last"] = c, day["volume"] + (v or 0), (o, h, lo, c)
    return out


def _same(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= TOLERANCE


def compare(day: dict[str, Any], nse: dict[str, Any]) -> dict[str, Any]:
    """One symbol-day: which levels agree, and how the last trade and the volume differ from NSE's."""
    close = nse["close"]
    out: dict[str, Any] = {"symbol": nse["symbol"], "date": nse["date"], "problems": [], "notes": []}
    for level, pick in (("open", None), ("high", max), ("low", min)):
        if nse[level] is None:
            continue
        if _same(day[level], nse[level]):
            out[level] = True
        elif pick is not None and _same(nse[level], close) and _same(pick(day[level], close), close):
            out[level] = "close"  # NSE's high or low is its official close, beyond every 1-minute trade
            out["notes"].append(f"NSE's {level} is its close {close}, beyond the last trades ({day[level]})")
        else:
            out[level] = False
            out["problems"].append(f"{level}: 1-minute {day[level]}, NSE {nse[level]}")
    out["close_bp"] = round((day["close"] - close) / close * 1e4, 1)
    if len(set(day["last"])) == 1 and _same(day["last"][3], close):
        out["notes"].append("the last 1-minute candle is a flat print at the official close")
    if nse.get("volume") and day["volume"]:
        out["volume_pct"] = round((day["volume"] - nse["volume"]) / nse["volume"] * 100, 1)
    return out


def summary(results: list[dict[str, Any]]) -> list[str]:
    lines = [f"{len(results)} symbol-days compared"]
    for level in ("open", "high", "low"):
        seen = [r[level] for r in results if level in r]
        explained = sum(1 for x in seen if x == "close")
        lines.append(f"{level}: {sum(1 for x in seen if x is True)} of {len(seen)} exact"
                     + (f", {explained} at NSE's close beyond the last trades" if explained else ""))
    bps = sorted(r["close_bp"] for r in results)
    lines.append(f"last trade vs NSE's close: median {statistics.median(bps):+.1f} bp, "
                 f"from {bps[0]:+.1f} to {bps[-1]:+.1f} bp")
    vols = sorted(r["volume_pct"] for r in results if "volume_pct" in r)
    if vols:
        lines.append(f"1-minute volume vs NSE's: median {statistics.median(vols):+.1f}%, "
                     f"from {vols[0]:+.1f}% to {vols[-1]:+.1f}%")
    return lines


def check_candles(minutes: dict[str, list[list[Any]]], answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    days = daily(minutes)
    rows = [row for answer in answers for row in nse_rows(answer)]
    return [compare(days[key], row) for row in rows if (key := (row["symbol"], row["date"])) in days]


# ----- corporate actions --------------------------------------------------------------------------------
def _ratio(purpose: str) -> str:
    if m := FACE_VALUE.search(purpose):
        return f" {m.group(1)}:{m.group(2)}"
    if m := RATIO.search(purpose):
        return f" {m.group(1)}:{m.group(2)}"
    return ""


def calendar_lines(answers: list[dict[str, Any]], since: date | None = None) -> tuple[list[str], list[str]]:
    """(calendar lines, skipped actions with the reason), in ex-date order."""
    lines, skipped = [], []
    for answer in answers:
        symbol = answer.get("symbol", "")
        for action in answer.get("actions", []):
            ex, purpose = action.get("exDate", ""), action.get("purpose", "")
            if since is not None and ex < since.isoformat():
                continue
            kind = next((k for k in KINDS if k in purpose.lower()), None)
            if kind is None:
                continue  # dividends, buybacks: too small a move to cut a warm-up for
            if PREFERENCE.search(purpose):
                skipped.append(f"{ex} {symbol}: {purpose} (preference shares; the equity price is unchanged)")
                continue
            word = "split" if kind == "sub-division" else kind
            lines.append(f"{ex} {symbol} {word}{_ratio(purpose) if word != 'demerger' else ''}")
    return sorted(lines), sorted(skipped)


# ----- fetch ------------------------------------------------------------------------------------------
def fetch(day: date, out: Path) -> int:
    """The default watch list's and India VIX's 1-minute candles on ``day``; 1 if any symbol failed."""
    from obscan.feeds.upstox_rest import fetch_history, resolve_instruments
    from obscan.indices import VIX
    from obscan.net import BrokerError, UrllibHttp
    from obscan.settings import DEFAULT_LIVE_SYMBOLS

    http = UrllibHttp()
    wanted = [*DEFAULT_LIVE_SYMBOLS, VIX.symbol]
    keys = resolve_instruments(http, list(DEFAULT_LIVE_SYMBOLS), optional=[VIX.symbol])
    data: dict[str, list[list[Any]]] = {}
    errors = {s: "no Upstox instrument" for s in wanted if s not in keys}
    for symbol, key in keys.items():
        try:
            bars = fetch_history(http, symbol, key, day, day)
        except BrokerError as exc:  # one symbol's failure keeps the others
            errors[symbol] = str(exc)
            continue
        data[symbol] = [[b.start, b.open, b.high, b.low, b.close, b.volume, b.oi] for b in bars]
        time.sleep(PAUSE_SEC)
    out.write_text(json.dumps(data), encoding="utf-8")
    print(f"wrote {out}: {len(data)} symbols, {sum(len(v) for v in data.values())} candles on {day}")
    for symbol, why in sorted(errors.items()):
        print(f"failed {symbol}: {why}", file=sys.stderr)
    return 1 if errors else 0


def _load(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download a past session's 1-minute candles")
    f.add_argument("day", type=date.fromisoformat)
    f.add_argument("out", type=Path)
    c = sub.add_parser("candles", help="compare 1-minute candles with NSE's daily rows")
    c.add_argument("minutes")
    c.add_argument("answers", nargs="+")
    a = sub.add_parser("actions", help="calendar lines from NSE's corporate actions")
    a.add_argument("answers", nargs="+")
    a.add_argument("--from", dest="since", type=date.fromisoformat, default=None)
    args = ap.parse_args(argv)
    if args.cmd == "fetch":
        return fetch(args.day, args.out)
    if args.cmd == "actions":
        lines, skipped = calendar_lines([_load(p) for p in args.answers], args.since)
        print("\n".join(lines) if lines else "# no split, bonus or demerger in range")
        for s in skipped:
            print(f"# skipped: {s}")
        return 0
    results = check_candles(_load(args.minutes), [_load(p) for p in args.answers])
    if not results:
        print("no symbol-day in both files")
        return 1
    for r in results:
        if r["problems"] or r["notes"]:
            print(f"{r['date']} {r['symbol']}: " + "; ".join(r["problems"] + r["notes"]))
    print("\n".join(summary(results)))
    return 1 if any(r["problems"] for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
