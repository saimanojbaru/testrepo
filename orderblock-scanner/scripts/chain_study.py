"""Test the Flow tab's option levels on two years of NSE end-of-day option data (F&O bhavcopies).

The levels as ``obscan.chain`` and ``obscan.options`` compute them, for NIFTY and BANKNIFTY: the nearest
expiry; ``WALL_STRIKES`` strikes either side of the strike at the money; the call wall (the strike at or
above the price with the most call open interest), the put wall (at or below, puts); max pain (the strike
in that strip where options held to expiry pay their holders least); on expiry day the pin (within
``PIN_STRIKES`` of the money, the strike with the most open interest); the at-the-money straddle. All are
read at the close of the session before, as a phone would show them before the next open.

A. Walls as support and resistance: did the next session break the call wall (high at or above it) or the
   put wall (low at or below it) less often than any level that far away is broken? "That far" is in
   units of the VIX-implied daily SD; the chance comes from every session in the sample.
B. Max pain and the pin: was the expiry close nearer to them than to the strike at the money the evening
   before (the no-change benchmark)?
C. The straddle: the at-the-money call and put at a close, held to expiry: payoff over premium, before
   charges. Standard errors clustered by expiry.

    python -I scripts/chain_study.py OUT_DIR CANDLES_DIR --fetch    # download the bhavcopies, then report
    python -I scripts/chain_study.py OUT_DIR CANDLES_DIR            # report from OUT_DIR/extract

CANDLES_DIR holds the daily candles ``scripts/vix_study.py`` downloads (vix.json, nifty.json) and
banknifty.json from the same endpoint. The download takes one file per session from NSE's public
archive with a pause between files, keeps only index options within 40 days of expiry, and stops at
the first refusal.

Result (0.9.1, NIFTY and BANKNIFTY, Nov 2024 - Dec 2026): see the README, "Option levels, tested".
"""

from __future__ import annotations

import csv
import io
import json
import math
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from obscan.chain import WALL_STRIKES  # noqa: E402
from obscan.options import PIN_STRIKES  # noqa: E402

URL = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{day}_F_0000.csv.zip"
KEEP = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"}
NEAR_DAYS = 40
PAUSE_SEC = 0.4
SYMBOLS = {"NIFTY": "nifty", "BANKNIFTY": "banknifty"}
STRADDLE_SD = math.sqrt(2 / math.pi)


def fetch(out: Path, sessions: list[str]) -> None:
    (out / "extract").mkdir(parents=True, exist_ok=True)
    for day in sessions:
        dest = out / "extract" / f"{day}.json"
        if dest.exists():
            continue
        request = urllib.request.Request(URL.format(day=day.replace("-", "")), headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(request, timeout=40) as resp:
                blob = resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                print(f"refused on {day} ({exc.code}): stopping")
                return
            continue  # a holiday or a missing file
        archive = zipfile.ZipFile(io.BytesIO(blob))
        text = archive.read(archive.namelist()[0]).decode()
        first = date.fromisoformat(day)
        rows = []
        for r in csv.DictReader(io.StringIO(text)):
            if r["FinInstrmTp"] != "IDO" or r["TckrSymb"] not in KEEP:
                continue
            if (date.fromisoformat(r["XpryDt"]) - first).days > NEAR_DAYS:
                continue
            rows.append([r["TckrSymb"], r["XpryDt"], float(r["StrkPric"]), r["OptnTp"], float(r["ClsPric"] or 0),
                         float(r["SttlmPric"] or 0), float(r["OpnIntrst"] or 0), float(r["UndrlygPric"] or 0),
                         float(r["TtlTradgVol"] or 0)])
        dest.write_text(json.dumps(rows))
        time.sleep(PAUSE_SEC)


def candles(folder: Path, name: str) -> dict[str, tuple[float, float, float, float]]:
    rows = json.loads((folder / f"{name}.json").read_text())
    return {str(r[0])[:10]: (float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows}


class Chains:
    def __init__(self, folder: Path) -> None:
        self.days = sorted(p.stem for p in folder.glob("*.json"))
        self.rows = {d: json.loads((folder / f"{d}.json").read_text()) for d in self.days}
        self._cache: dict[tuple[str, str], dict | None] = {}

    def at(self, day: str, symbol: str) -> dict | None:
        """The nearest expiry after ``day``'s close: its strikes, the price and the strips the app reads."""
        key = (day, symbol)
        if key not in self._cache:
            self._cache[key] = self._build(day, symbol)
        return self._cache[key]

    def _build(self, day: str, symbol: str) -> dict | None:
        rows = [r for r in self.rows[day] if r[0] == symbol]
        expiries = sorted({r[1] for r in rows if r[1] > day})
        if not rows or not expiries:
            return None
        spot = median(r[7] for r in rows if r[7] > 0)
        book: dict[float, dict[str, tuple[float, float]]] = defaultdict(dict)
        for r in rows:
            if r[1] == expiries[0]:
                book[r[2]][r[3]] = (r[6], r[4])  # (open interest, close)
        strikes = sorted(book)
        if len(strikes) < 5:
            return None
        atm = min(strikes, key=lambda k: abs(k - spot))
        i = strikes.index(atm)
        return {"spot": spot, "expiry": expiries[0], "book": book, "atm": atm,
                "strip": strikes[max(0, i - WALL_STRIKES):i + WALL_STRIKES + 1],
                "near": strikes[max(0, i - PIN_STRIKES):i + PIN_STRIKES + 1]}


def walls(s: dict) -> tuple[float | None, float | None]:
    calls = [(s["book"][k]["CE"][0], k) for k in s["strip"] if k >= s["spot"] and s["book"][k].get("CE", (0,))[0] > 0]
    puts = [(s["book"][k]["PE"][0], k) for k in s["strip"] if k <= s["spot"] and s["book"][k].get("PE", (0,))[0] > 0]
    return (max(calls)[1] if calls else None), (max(puts)[1] if puts else None)


def max_pain(s: dict) -> float | None:
    held = [(k, kind, s["book"][k][kind][0]) for k in s["strip"] for kind in ("CE", "PE")
            if kind in s["book"][k] and s["book"][k][kind][0] > 0]
    if not held:
        return None

    def payout(settle: float) -> float:
        return sum(oi * (max(0.0, settle - k) if kind == "CE" else max(0.0, k - settle)) for k, kind, oi in held)

    return min(sorted({k for k, _, _ in held}), key=payout)


def pin(s: dict) -> float | None:
    oi = {k: sum(v[0] for v in s["book"][k].values()) for k in s["near"]}
    return max(oi, key=lambda k: oi[k]) if oi and max(oi.values()) > 0 else None


def wall_test(chains: Chains, symbol: str, ohlc: dict, vix: dict) -> None:
    rows = []
    for prev, day in zip(chains.days, chains.days[1:], strict=False):
        s = chains.at(prev, symbol)
        if not s or day not in ohlc or prev not in ohlc or prev not in vix:
            continue
        sd = vix[prev][3] / 100 / math.sqrt(252)
        base, (_, high, low, _) = ohlc[prev][3], ohlc[day]
        call, put = walls(s)
        rows.append({"up": (high / base - 1) / sd, "down": (1 - low / base) / sd,
                     "call": None if call is None else (call / base - 1) / sd,
                     "put": None if put is None else (1 - put / base) / sd})
    for side, move in (("call", "up"), ("put", "down")):
        chosen = [r for r in rows if r[side] is not None]
        pool = sorted(r[move] for r in rows)
        broken = sum(1 for r in chosen if r[move] >= r[side])
        expected = sum(sum(1 for x in pool if x >= r[side]) / len(pool) for r in chosen)
        print(f"A {side} wall: {len(chosen)} sessions, median {median(r[side] for r in chosen):.2f} implied SDs away; "
              f"broken next session {broken} times ({broken / len(chosen):.0%}); any level that far: "
              f"{expected:.0f} ({expected / len(chosen):.0%})")


def expiry_test(chains: Chains, symbol: str, closes: dict[str, float]) -> dict[str, list[str]]:
    by_expiry: dict[str, list[str]] = defaultdict(list)
    for day in chains.days:
        s = chains.at(day, symbol)
        if s:
            by_expiry[s["expiry"]].append(day)
    rows = []
    for expiry, days in sorted(by_expiry.items()):
        s = chains.at(max(days), symbol)
        if expiry not in closes or s is None:
            continue
        mp, pn = max_pain(s), pin(s)
        if mp is not None and pn is not None:
            rows.append({"settle": closes[expiry], "spot": s["spot"], "mp": mp, "pin": pn, "atm": s["atm"]})
    if not rows:
        return by_expiry

    def dist(key: str) -> float:
        return mean(abs(r["settle"] - r[key]) / r["spot"] * 100 for r in rows)

    nearer_mp = sum(1 for r in rows if abs(r["settle"] - r["mp"]) < abs(r["settle"] - r["atm"]))
    away = [r for r in rows if r["mp"] != r["atm"]]
    toward = sum(1 for r in away if (r["settle"] - r["spot"]) * (r["mp"] - r["spot"]) > 0)
    print(f"B {len(rows)} expiries; the expiry close was on average {dist('mp'):.3f}% from max pain, "
          f"{dist('pin'):.3f}% from the pin, {dist('atm'):.3f}% from the strike at the money the evening before; "
          f"max pain nearer {nearer_mp}/{len(rows)}; when max pain was not at the money ({len(away)}), the price "
          f"moved toward it "
          f"{toward} times ({toward / max(len(away), 1):.0%})")
    return by_expiry


def straddle_test(chains: Chains, symbol: str, closes: dict[str, float], by_expiry: dict[str, list[str]]) -> None:
    rows = []
    for day in chains.days:
        s = chains.at(day, symbol)
        if not s or s["expiry"] not in closes:
            continue
        legs = s["book"][s["atm"]]
        if "CE" not in legs or "PE" not in legs or legs["CE"][1] <= 0 or legs["PE"][1] <= 0:
            continue
        paid = abs(closes[s["expiry"]] - s["atm"]) / (legs["CE"][1] + legs["PE"][1])
        rows.append((s["expiry"], paid, day == max(by_expiry[s["expiry"]])))
    for label, chosen in (("every close", rows), ("the close before expiry day", [r for r in rows if r[2]])):
        values = [v for _, v, _ in chosen]
        m = mean(values)
        per_expiry: dict[str, float] = defaultdict(float)
        for expiry, v, _ in chosen:
            per_expiry[expiry] += v - m
        se = math.sqrt(sum(x * x for x in per_expiry.values())) / len(values)
        won = sum(1 for v in values if v > 1) / len(values)
        print(f"C straddle at {label}: n {len(values)}, payoff over premium {m:.2f} (SE {se:.2f}), median "
              f"{median(values):.2f}, more than its price {won:.0%} of the time (before charges)")


def main() -> None:
    out, candle_dir = Path(sys.argv[1]), Path(sys.argv[2])
    if "--fetch" in sys.argv:
        fetch(out, sorted(candles(candle_dir, "nifty")))
    chains = Chains(out / "extract")
    vix = candles(candle_dir, "vix")
    for symbol, name in SYMBOLS.items():
        ohlc = candles(candle_dir, name)
        closes = {d: s["spot"] for d in chains.days if (s := chains.at(d, symbol))}
        print(f"\n== {symbol}: {len(closes)} sessions, {chains.days[0]} to {chains.days[-1]}")
        wall_test(chains, symbol, ohlc, vix)
        by_expiry = expiry_test(chains, symbol, closes)
        straddle_test(chains, symbol, closes, by_expiry)


if __name__ == "__main__":
    main()
