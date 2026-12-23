"""The 0.10.2 factor study: why the grade-A alerts lost money, and which factors the rules were not using.

Every number in the README's "Why the grade-A alerts lost money (0.10.2)" and in ``obscan/evidence.py``'s
``SQUARE_OFF_ALERTS``, ``COST_NEGATIVE_A``, ``LOUD_AFTER_RULES`` and ``LATE_ENTRY_A`` comes from this script.

Inputs (made as for ``scripts/evidence_v08.py``; docs/forward-test-protocol.md, "Reproducing the evidence"):

* ``--exports DIR``: the ``obscan calibrate --json --live`` exports ``ho_live_fixed.json``, ``oh_live_fixed.json``
  and ``od_live_fixed.json`` (ho: held-out stocks, design year; oh: the same stocks a year earlier; od: the design
  stocks a year earlier);
* ``--bars SAMPLE=DIR``, once a sample: its one-minute stock bars, ``SYMBOL.csv`` as ``obscan fetch`` writes them;
* ``--nifty SAMPLE=CSV``, once a sample: NIFTY 50 one-minute bars over that sample's year.

Each factor is measured on every sample: the stop's width against costs; the alert's time of day; NIFTY's move
from the open and over the last 15 minutes, signed in the plan's direction; the stop in units of the stock's
one-minute true range (mean of 14 bars); and a late entry (the close of the bar 1, 2, 3 or 5 minutes after the
alert's, with the plan's stop and target; skipped at 0R if either was reached first). Then the 0.10.2 tier rules
(``obscan.priority.Classifier`` itself) are replayed on the same alerts. Errors are clustered by trading day. Run
with ``python -I`` (the inputs are downloads):

    python -I scripts/factor_study.py --exports ev7 --bars ho=con1m --bars oh=oot/heldout --bars od=oot/design \\
        --nifty "ho=idx1m/Nifty 50.csv" --nifty oh=oot/idx/NIFTY.csv --nifty od=oot/idx/NIFTY.csv --out study.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from obscan.costs import after_costs  # noqa: E402
from obscan.evaluate import EvalConfig, clustered_se, simulate_trade  # noqa: E402
from obscan.models import Bar, Direction  # noqa: E402
from obscan.priority import Classifier  # noqa: E402
from obscan.timeutil import ist_day, ist_seconds_of_day, session_close_ts  # noqa: E402

SAMPLES = ("ho", "oh", "od")
COST_BPS = 5.5          # cash intraday round trip at Rs 5 lakh, for the plain net-of-cost columns
TRADE_VALUE = 500_000.0  # the app's default position, for the tier replay's after-cost estimates
CLOSE_MIN = 15 * 60 + 30
DELAYS = (0, 1, 2, 3, 5)
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()  # ist_day counts days from 1 Jan 1970
CFG = EvalConfig(entry="close")
BUCKETS = {
    "risk_bps": (("<15", 0, 15), ("15-25", 15, 25), ("25-35", 25, 35), ("35-50", 35, 50), ("50+", 50, 1e9)),
    "alert_min": (("before 14:00", 0, 840), ("14:00-15:00", 840, 900), ("15:00-15:25", 900, 925),
                  ("15:25 on", 925, 1e9)),
    "nifty_bp": (("against >25bp", -1e9, -25), ("against 0-25", -25, 0), ("with 0-25", 0, 25),
                 ("with >25bp", 25, 1e9)),
    "nifty15_bp": (("against >5bp", -1e9, -5), ("flat ±5", -5, 5), ("with >5bp", 5, 1e9)),
    "stop_atr": (("<1", 0, 1), ("1-2", 1, 2), ("2-3", 2, 3), ("3+", 3, 1e9)),
}


def read_bars(path: Path, symbol: str, days: set[str] | None = None) -> dict[str, list[Bar]]:
    """IST day -> that day's one-minute bars, oldest first."""
    out: dict[str, list[Bar]] = defaultdict(list)
    with path.open() as f:
        rows = csv.reader(f)
        next(rows)
        for r in rows:
            if days is None or r[0][:10] in days:
                ts = int(datetime.fromisoformat(r[0]).timestamp())
                out[r[0][:10]].append(Bar(symbol, ts, 1, float(r[1]), float(r[2]), float(r[3]), float(r[4])))
    return out


def summary(rows: list[dict[str, Any]], key: Any) -> dict[str, float]:
    values = [float(key(t)) for t in rows]
    if not values:
        return {"n": 0, "mean": 0.0, "se": 0.0}
    return {"n": len(values), "mean": round(sum(values) / len(values), 4),
            "se": round(clustered_se(values, [t["day"] for t in rows]), 4)}


def net(t: dict[str, Any]) -> float:
    return t["r"] - COST_BPS / t["risk_bps"]


def late_entries(t: dict[str, Any], bars: list[Bar], i0: int) -> dict[str, Any]:
    """R (in the plan's R) and whether it was entered, for each delay."""
    bull = t["direction"] == "bull"
    risk = abs(t["entry"] - t["stop"])
    square_off = session_close_ts(bars[i0].start, CLOSE_MIN) - CFG.exit_before_close_min * 60
    out: dict[str, Any] = {}
    for d in DELAYS:
        i = i0 + d
        gone = i >= len(bars) or bars[i].end > square_off or any(
            (b.low <= t["stop"] or b.high >= t["target"]) if bull else (b.high >= t["stop"] or b.low <= t["target"])
            for b in bars[i0 + 1:i + 1])
        if gone:
            out[f"r{d}"], out[f"in{d}"] = 0.0, False
            continue
        entry = t["entry"] if d == 0 else bars[i].close
        _, r, _ = simulate_trade(bars, i, Direction.BULL if bull else Direction.BEAR, entry, t["stop"], t["target"],
                                 CFG, CLOSE_MIN, False)
        out[f"r{d}"], out[f"in{d}"] = r * abs(entry - t["stop"]) / risk, True
    return out


def annotate(touches: list[dict[str, Any]], bar_dir: Path, nifty_csv: Path) -> list[dict[str, Any]]:
    nifty: dict[int, Bar] = {b.start: b for day in read_bars(nifty_csv, "NIFTY").values() for b in day}
    opens: dict[str, float] = {}
    for b in sorted(nifty.values(), key=lambda b: b.start):
        opens.setdefault(ist_day_text(b.start), b.open)
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in touches:
        by_symbol[t["symbol"]].append(t)
    out = []
    for symbol, rows in sorted(by_symbol.items()):
        days = read_bars(bar_dir / f"{symbol}.csv", symbol, {ist_day_text(t["entry_ts"]) for t in rows})
        for t in rows:
            bars = days.get(ist_day_text(t["entry_ts"]), [])
            index = {b.start: k for k, b in enumerate(bars)}
            if t["entry_ts"] not in index:
                continue
            i0, sign = index[t["entry_ts"]], (1 if t["direction"] == "bull" else -1)
            now, before = nifty.get(t["entry_ts"]), nifty.get(t["entry_ts"] - 15 * 60)
            day_open = opens.get(ist_day_text(t["entry_ts"]))
            pairs = zip(bars[max(0, i0 - 14):i0], bars[max(1, i0 - 13):i0 + 1], strict=False)
            trs = [max(b.high, a.close) - min(b.low, a.close) for a, b in pairs]  # the last 14, the alert's bar too
            atr = sum(trs) / len(trs) if len(trs) >= 5 else None
            out.append({**t, "alert_min": ist_seconds_of_day(t["entry_ts"] + 60) // 60,
                        "nifty_bp": sign * (now.close / day_open - 1) * 1e4 if now and day_open else None,
                        "nifty15_bp": sign * (now.close / before.close - 1) * 1e4 if now and before else None,
                        "stop_atr": abs(t["entry"] - t["stop"]) / atr if atr else None,
                        **late_entries(t, bars, i0)})
    return out


def ist_day_text(ts: int) -> str:
    return date.fromordinal(ist_day(ts) + EPOCH_ORDINAL).isoformat()


def factor_tables(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tables: dict[str, Any] = {"all": {"gross": summary(rows, lambda t: t["r"]), "net": summary(rows, net)}}
    for factor, buckets in BUCKETS.items():
        known = [t for t in rows if t[factor] is not None]
        tables[factor] = {label: {"gross": summary(sub, lambda t: t["r"]), "net": summary(sub, net)}
                          for label, lo, hi in buckets for sub in [[t for t in known if lo <= t[factor] < hi]]}
    tables["late_entry"] = {d: summary(rows, lambda t, d=d: t[f"r{d}"]) for d in DELAYS}
    tables["late_entry_change"] = {d: summary(rows, lambda t, d=d: t[f"r{d}"] - t["r0"]) for d in DELAYS}
    return tables


def tier_replay(rows: list[dict[str, Any]], instrument: str) -> dict[str, Any]:
    """The 0.10.2 tiers, from the classifier itself, at the alert's time with the app's own cost estimate."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in rows:
        costs = after_costs("A", t["entry"], t["stop"], TRADE_VALUE)
        tier = Classifier(instrument).tag({"kind": "zone_touched", "symbol": t["symbol"], "ts": t["entry_ts"] + 60,
                                           "plan": "study", "grade": "A", "costs": costs})["tier"]
        cost = costs["rows"][instrument]["cost_r"]
        groups[tier].append({**t, "net_i": t["r"] - cost})
    loud = groups.get("high", []) + groups.get("critical", [])
    return {"by_tier": {k: summary(v, lambda t: t["net_i"]) for k, v in sorted(groups.items())},
            "loud": summary(loud, lambda t: t["net_i"]), "loud_gross": summary(loud, lambda t: t["r"]),
            "all": summary([t for v in groups.values() for t in v], lambda t: t["net_i"])}


def main(argv: list[str] | None = None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--exports", type=Path, required=True)
    ap.add_argument("--bars", action="append", required=True, help="SAMPLE=DIR")
    ap.add_argument("--nifty", action="append", required=True, help="SAMPLE=CSV")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    bars, nifty = (dict(item.split("=", 1) for item in args.bars), dict(item.split("=", 1) for item in args.nifty))
    result: dict[str, Any] = {"samples": {}, "pooled": {}}
    grade_a: dict[str, list[dict[str, Any]]] = {}
    for sample in SAMPLES:
        if sample not in bars:
            continue
        touches = json.loads((args.exports / f"{sample}_live_fixed.json").read_text())
        rows = annotate(touches, Path(bars[sample]), Path(nifty[sample]))
        grade_a[sample] = [t for t in rows if t["grade"] == "A"]  # the samples' years share no day but oh's and od's
        result["samples"][sample] = {"grade_a": factor_tables([t for t in rows if t["grade"] == "A"]),
                                     "all_grades": factor_tables(rows)}
    held_out = [t for s in ("ho", "oh") for t in grade_a.get(s, [])]
    pooled = factor_tables([t for v in grade_a.values() for t in v])
    result["pooled"]["late_entry_a"] = {"level": pooled["late_entry"], "change": pooled["late_entry_change"]}
    result["pooled"]["square_off_alerts"] = [sum(1 for t in held_out if t["alert_min"] >= 925), len(held_out)]
    result["pooled"]["tiers"] = {inst: tier_replay(held_out, inst) for inst in ("futures", "cash")}
    if args.out:
        args.out.write_text(json.dumps(result, indent=1))
    print(json.dumps(result["pooled"], indent=1))
    return result


if __name__ == "__main__":
    main()
