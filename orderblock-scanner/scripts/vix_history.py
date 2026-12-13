"""Refresh ``obscan/vix_history.py``: a year of India VIX daily closes and NIFTY daily ranges.

The Flow tab's volatility line places today's India VIX among these closes (a percentile) and shows
NIFTY's range so far against the median full day. Upstox's historical-candle endpoint needs no login.

    python scripts/vix_history.py --to 2026-12-11            # one year back from that session
"""

from __future__ import annotations

import argparse
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from obscan.net import UrllibHttp, get_json  # noqa: E402 - the app's client: its User-Agent and retries

API = "https://api.upstox.com/v3/historical-candle/{key}/days/1/{to}/{frm}"
VIX_KEY = "NSE_INDEX|India VIX"
NIFTY_KEY = "NSE_INDEX|Nifty 50"
OUT = Path(__file__).resolve().parent.parent / "obscan" / "vix_history.py"


def fetch(key: str, frm: date, to: date) -> list[tuple[str, float, float, float, float]]:
    """(day, open, high, low, close), oldest first."""
    url = API.format(key=urllib.parse.quote(key, safe=""), to=to.isoformat(), frm=frm.isoformat())
    payload = get_json(UrllibHttp(), url, {"Accept": "application/json"})
    rows = payload.get("data", {}).get("candles", [])
    out = [(str(r[0])[:10], float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]
    return sorted(out)


def ranges(candles: list[tuple[str, float, float, float, float]]) -> list[float]:
    """Each day's high-low range in % of the previous close."""
    return [round((h - lo) / prev[4] * 100, 3) for prev, (_, _, h, lo, _) in zip(candles, candles[1:], strict=False)]


PER_LINE = 12


def _lines(values: list[float]) -> str:
    """The values as a tuple body, ``PER_LINE`` to a line, so the module stays within the line limit."""
    rows = [values[i:i + PER_LINE] for i in range(0, len(values), PER_LINE)]
    return "\n".join("    " + " ".join(f"{v:g}," for v in row) for row in rows)


def render(closes: list[float], nifty_ranges: list[float], first: str, last: str) -> str:
    return f'''"""India VIX daily closes and NIFTY daily ranges over one year, for the Flow tab's volatility line.

Written by ``scripts/vix_history.py`` from Upstox's historical candles (no login needed); refresh it
to move the window. Sessions {first} to {last}.
"""

FIRST = "{first}"
LAST = "{last}"
VIX_CLOSES: tuple[float, ...] = (
{_lines(closes)}
)
# NIFTY's high-low range each session, in % of the previous close.
NIFTY_RANGES: tuple[float, ...] = (
{_lines(nifty_ranges)}
)
'''


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--to", type=date.fromisoformat, required=True, help="last session to include (YYYY-MM-DD)")
    ap.add_argument("--days", type=int, default=375, help="calendar days back (default about a year)")
    args = ap.parse_args()
    frm = args.to - timedelta(days=args.days)
    vix = fetch(VIX_KEY, frm, args.to)
    nifty = fetch(NIFTY_KEY, frm - timedelta(days=7), args.to)
    if len(vix) < 200 or len(nifty) < 200:
        raise SystemExit(f"too few sessions: VIX {len(vix)}, NIFTY {len(nifty)}")
    nifty_in = [c for c in nifty if c[0] >= vix[0][0]]
    lead = [c for c in nifty if c[0] < vix[0][0]][-1:]
    text = render([c[4] for c in vix], ranges(lead + nifty_in), vix[0][0], vix[-1][0])
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}: {len(vix)} VIX closes, {len(nifty_in)} NIFTY ranges, {vix[0][0]} to {vix[-1][0]}")


if __name__ == "__main__":
    main()
