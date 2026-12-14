"""Do the alerts that buzz predict anything? A test of every alert kind the app sends.

For each instrument's 1-minute bars (CSV files as ``obscan fetch`` writes them), the app's own
scanner runs over the history, its events become alerts exactly as the app makes them
(``serialize.alert_for`` and the ``priority.Classifier`` tiers), and each alert is scored by the
next 30 and 60 minutes' move in the alert's own direction (a bearish sweep scores when the price
falls), gross, in basis points, from the close of the minute the alert fired on. Moves stop at the
session's last bar. Standard errors are clustered by day.

Zone touches are left out: they have their own evidence (the grade, the cost study). What is
tested here is the rest: sweeps (labelled "reversal watch" until 0.9.1), PDH/PDL breakouts, CHoCH and BOS.

Usage: python -I scripts/alert_study.py OUT.json FOLDER [FOLDER ...] [--only SYM,SYM]
       python -I scripts/alert_study.py OUT.json --from     (the tables again, from a saved OUT.json)
The script prints one table per folder, grouped as ``evidence.ALERT_TESTS`` is (by what the alert is,
not by its tier, so the table does not change when the tiers do), and writes every scored alert to OUT.json.

Result (0.9.1): six indices and the 16 design stocks, Dec 2025 - Dec 2026, then NIFTY and the same
stocks Dec 2024 - Nov 2025; next 30 minutes, bp, SE clustered by day. Index major sweeps -0.91 (0.54)
and +0.17 (0.79); index breakouts +1.23 (1.03) and +1.60 (1.37); index CHoCH +0.48 (0.52) and -0.13
(0.60); stock major sweeps, not heavyweights, -2.00 (0.65) and -1.00 (0.60); minor sweeps on stocks
-0.61 (0.26) and -0.44 (0.26); stock breakouts, not heavyweights, +3.05 (1.37) and -1.00 (1.31). For
heavyweights the index's own move is in ``scripts/heavyweight_study.py``.
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from obscan.config import ScannerConfig  # noqa: E402
from obscan.engine import Scanner  # noqa: E402
from obscan.feeds.replay import load_csv  # noqa: E402
from obscan.indices import canonical_index  # noqa: E402
from obscan.priority import MAJOR_SOURCES, Classifier, heavyweight  # noqa: E402
from obscan.serialize import alert_for  # noqa: E402
from obscan.settings import Settings  # noqa: E402
from obscan.timeutil import ist_day  # noqa: E402

HORIZONS = (30, 60)
SKIP = {"zone_touched", "zone_created", "zone_broken"}


def symbol_of(path: Path) -> str:
    return canonical_index(path.stem) or path.stem


def score_file(path: str) -> list[dict]:
    p = Path(path)
    symbol = symbol_of(p)
    bars = load_csv(p, symbol)
    settings = Settings()
    scanner = Scanner([symbol], ScannerConfig(timeframes=settings.timeframes))
    classifier = Classifier("options")
    day_of = [ist_day(b.start) for b in bars]
    out = []
    for i, bar in enumerate(bars):
        for ev in scanner.handle(bar):
            alert = alert_for(ev, settings.alert_score)
            if not alert or alert["kind"] in SKIP:
                continue
            tagged = classifier.tag(alert)
            sign = 1.0 if tagged["direction"] == "bull" else -1.0
            moves = {}
            for h in HORIZONS:
                j = i
                while j + 1 < len(bars) and day_of[j + 1] == day_of[i] and j - i < h:
                    j += 1
                moves[h] = None if j == i else sign * (bars[j].close / bar.close - 1) * 1e4
            out.append({"symbol": symbol, "index": canonical_index(symbol) is not None, "kind": tagged["kind"],
                        "tier": tagged["tier"], "tf": tagged["tf"], "dir": tagged["direction"],
                        "source": tagged.get("source"), "day": day_of[i], "ts": bar.start,
                        **{f"m{h}": moves[h] for h in HORIZONS}})
    return out


def clustered(rows: list[dict], key: str) -> tuple[int, int, float, float, float]:
    xs = [(r["day"], r[key]) for r in rows if r[key] is not None]
    n = len(xs)
    if n < 2:
        return n, len({d for d, _ in xs}), float("nan"), float("nan"), float("nan")
    mean = sum(x for _, x in xs) / n
    by_day: dict[int, float] = defaultdict(float)
    for d, x in xs:
        by_day[d] += x - mean
    g = len(by_day)
    se = math.sqrt(sum(v * v for v in by_day.values()) * g / max(g - 1, 1)) / n
    share = sum(1 for _, x in xs if x > 0) / n
    return n, g, mean, se, share


def group_of(r: dict) -> str:
    """What the alert is, as ``evidence.ALERT_TESTS`` names it (``heavy_*`` here is the stock's own move)."""
    kind = r["kind"]
    if r["index"]:
        if kind == "sweep":
            return "index_sweep" if r.get("source") in MAJOR_SOURCES else "index_minor_sweep"
        return {"breakout": "index_breakout", "CHoCH": "index_choch"}.get(kind, f"index_{kind}")
    heavy = heavyweight(r["symbol"]) is not None
    if kind == "sweep":
        if r.get("source") not in MAJOR_SOURCES:
            return "minor_sweep"
        return "heavy_sweep (stock's own move)" if heavy else "stock_sweep"
    if kind == "breakout":
        return "heavy_breakout (stock's own move)" if heavy else "stock_breakout"
    return f"stock_{kind}"


def report(name: str, rows: list[dict]) -> None:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[group_of(r)].append(r)
    print(f"\n== {name}: {len(rows):,} alerts")
    print(f"{'group':<34} {'n':>7} {'days':>5} {'30m bp':>8} {'SE':>6} {'hit':>6} {'60m bp':>8} {'SE':>6} {'hit':>6}")
    for key in sorted(groups):
        n, g, m30, s30, h30 = clustered(groups[key], "m30")
        _, _, m60, s60, h60 = clustered(groups[key], "m60")
        print(f"{key:<34} {n:>7,} {g:>5} {m30:>8.2f} {s30:>6.2f} {h30:>6.3f} {m60:>8.2f} {s60:>6.2f} {h60:>6.3f}")


def main() -> None:
    out = Path(sys.argv[1])
    if "--from" in sys.argv:
        for folder, rows in json.loads(out.read_text()).items():
            report(folder, rows)
        return
    args = [a for a in sys.argv[2:] if not a.startswith("--")]
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
        args = [a for a in args if a != sys.argv[sys.argv.index("--only") + 1]]
    every: dict[str, list[dict]] = {}
    for folder in args:
        files = sorted(Path(folder).glob("*.csv"))
        if only:
            files = [f for f in files if symbol_of(f) in only]
        with ProcessPoolExecutor(max_workers=4) as pool:
            rows = [r for part in pool.map(score_file, [str(f) for f in files]) for r in part]
        every[folder] = rows
        report(folder, rows)
    out.write_text(json.dumps(every))


if __name__ == "__main__":
    main()
