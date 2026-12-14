"""Does a heavyweight stock's major sweep or PDH/PDL breakout move its index? (Why they were 'medium'.)

Reads the scored alerts ``scripts/alert_study.py`` writes, keeps the stocks that weigh at least
``priority.HEAVY_SHARE`` of an index, and scores each major sweep and breakout by the *index's* move over
the next 30 and 60 minutes in the alert's direction, from the index's close of the same minute, within
the session. Two indexes: the one the stock weighs most in (``priority.heavyweight``) and NIFTY.

    python -I scripts/heavyweight_study.py ALERTS.json DESIGN_STOCKS=DESIGN_INDEX_FOLDER [EARLIER=EARLIER_INDEX_FOLDER]

Each pair names a stock folder as it appears in ALERTS.json and the index folder for that year (one CSV
per index as ``obscan fetch`` writes them). Result (0.9.1), next 30 minutes, bp, SE clustered by day:
sweeps, own index -0.40 (0.40), NIFTY -0.31 (0.38), NIFTY the year before -0.33 (0.32); breakouts,
own index +1.52 (1.02), NIFTY +1.28 (0.87), NIFTY the year before +1.22 (0.83). Sweeps: nothing.
Breakouts: the index followed by about 1.3 bp in both years, short of significance and of option costs.
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from obscan.feeds.replay import load_csv  # noqa: E402
from obscan.indices import canonical_index  # noqa: E402
from obscan.models import Bar  # noqa: E402
from obscan.priority import MAJOR_SOURCES, heavyweight  # noqa: E402
from obscan.timeutil import ist_day  # noqa: E402

HORIZONS = (30, 60)


def index_bars(folder: Path) -> dict[str, tuple[dict[int, int], list[Bar]]]:
    out = {}
    for path in folder.glob("*.csv"):
        symbol = canonical_index(path.stem) or path.stem
        bars = load_csv(path, symbol)
        out[symbol] = ({b.start: i for i, b in enumerate(bars)}, bars)
    return out


def move(index: tuple[dict[int, int], list[Bar]], ts: int, sign: float, minutes: int) -> float | None:
    pos, bars = index
    i = pos.get(ts)
    if i is None:
        return None
    day, j = ist_day(bars[i].start), i
    while j + 1 < len(bars) and bars[j + 1].start <= ts + minutes * 60 and ist_day(bars[j + 1].start) == day:
        j += 1
    return None if j == i else sign * (bars[j].close / bars[i].close - 1) * 1e4


def clustered(rows: list[tuple[int, float]]) -> str:
    n = len(rows)
    if n < 20:
        return f"n {n}"
    mean = sum(v for _, v in rows) / n
    by_day: dict[int, float] = defaultdict(float)
    for d, v in rows:
        by_day[d] += v - mean
    g = len(by_day)
    se = math.sqrt(sum(x * x for x in by_day.values()) * g / max(g - 1, 1)) / n
    hit = sum(1 for _, v in rows if v > 0) / n
    return f"{mean:+6.2f} bp  SE {se:4.2f}  hit {hit:.3f}  n {n:,}  days {g}"


def main() -> None:
    alerts = json.loads(Path(sys.argv[1]).read_text())
    for pair in sys.argv[2:]:
        stock_folder, index_folder = pair.split("=", 1)
        rows = next(v for k, v in alerts.items() if k.rstrip("/").endswith(stock_folder.rstrip("/")))
        indices = index_bars(Path(index_folder))
        print(f"\n== {stock_folder} against {index_folder}")
        for kind in ("sweep", "breakout"):
            chosen = [a for a in rows if a["kind"] == kind and heavyweight(a["symbol"]) is not None
                      and (kind == "breakout" or a.get("source") in MAJOR_SOURCES)]
            for target in ("own index", "NIFTY"):
                for h in HORIZONS:
                    vals = []
                    for a in chosen:
                        name = heavyweight(a["symbol"])[0] if target == "own index" else "NIFTY"
                        if name in indices:
                            m = move(indices[name], a["ts"], 1.0 if a["dir"] == "bull" else -1.0, h)
                            if m is not None:
                                vals.append((a["day"], m))
                    print(f"{kind:8} {target:9} {h}m: {clustered(vals)}")


if __name__ == "__main__":
    main()
