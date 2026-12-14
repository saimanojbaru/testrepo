"""What do NIFTY option buyers pay? India VIX (implied volatility) against NIFTY's realised moves.

Daily candles from Upstox's public historical endpoint (no login; the app's HTTP client). For each
session: the implied one-day SD of the log return is the previous session's VIX close / 100 / sqrt(252);
realised is the close-to-close log return. An at-the-money straddle priced at that SD costs about 0.8 SD
(sqrt(2/pi)), so |move| / (0.8 SD) above 1 is a day a straddle bought at the VIX's price would have won,
before charges, skew and the weekly expiry's own volatility. India VIX is a 30-day index; the weekly
contracts' real prices are tested in ``scripts/chain_study.py``.

    python -I scripts/vix_study.py OUT_DIR --fetch      # download, then report
    python -I scripts/vix_study.py OUT_DIR              # report from OUT_DIR/vix.json and nifty.json

Result (0.9.1, 508 sessions, Dec 2024 - Dec 2026): realised over implied volatility 0.86 and 0.98 in the
two years (0.93 both); |move| over the straddle's price, mean 0.87 (SE 0.03), median 0.72; the straddle
won on 34% of days. VIX was above the next 21 sessions' realised volatility on 71% of days, by a median
2.5 points. Option buyers paid more than the index moved, before any signal or charge.
"""

from __future__ import annotations

import json
import math
import sys
import urllib.parse
from datetime import date
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from obscan.net import UrllibHttp, get_json  # noqa: E402

API = "https://api.upstox.com/v3/historical-candle/{key}/days/1/{to}/{frm}"
KEYS = {"vix": "NSE_INDEX|India VIX", "nifty": "NSE_INDEX|Nifty 50"}
SPANS = ((date(2024, 11, 25), date(2025, 11, 28)), (date(2025, 12, 1), date(2026, 12, 11)))
SPLIT = "2025-12-01"
STRADDLE_SD = math.sqrt(2 / math.pi)
FORWARD = 21


def fetch(out: Path) -> None:
    http = UrllibHttp()
    for name, key in KEYS.items():
        rows: list = []
        for frm, to in SPANS:
            url = API.format(key=urllib.parse.quote(key, safe=""), to=to.isoformat(), frm=frm.isoformat())
            rows += get_json(http, url, {"Accept": "application/json"}).get("data", {}).get("candles", [])
        (out / f"{name}.json").write_text(json.dumps(rows))


def load(out: Path, name: str) -> dict[str, tuple[float, float, float, float]]:
    rows = json.loads((out / f"{name}.json").read_text())
    return {str(r[0])[:10]: (float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows}


def sessions(out: Path) -> list[dict]:
    vix, nifty = load(out, "vix"), load(out, "nifty")
    days = sorted(d for d in nifty if d in vix)
    rows = []
    for prev, day in zip(days, days[1:], strict=False):
        sd = vix[prev][3] / 100 / math.sqrt(252)
        rows.append({"day": day, "vix": vix[prev][3], "sd": sd, "r": math.log(nifty[day][3] / nifty[prev][3])})
    return rows


def report(label: str, rows: list[dict]) -> None:
    if len(rows) < 20:
        return
    vol_ratio = math.sqrt(sum(x["r"] ** 2 for x in rows) / sum(x["sd"] ** 2 for x in rows))
    paid = [abs(x["r"]) / (STRADDLE_SD * x["sd"]) for x in rows]
    m = mean(paid)
    se = math.sqrt(sum((p - m) ** 2 for p in paid) / (len(paid) - 1) / len(paid))
    won = sum(1 for p in paid if p > 1) / len(paid)
    print(f"{label:22} n {len(rows):3}  VIX median {median(x['vix'] for x in rows):5.2f}  realised/implied vol "
          f"{vol_ratio:.2f}  |move|/straddle mean {m:.2f} (SE {se:.2f}) median {median(paid):.2f}  won {won:.0%}")


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    if "--fetch" in sys.argv:
        fetch(out)
    rows = sessions(out)
    report("first year", [x for x in rows if x["day"] < SPLIT])
    report("second year", [x for x in rows if x["day"] >= SPLIT])
    report("both", rows)
    cuts = sorted(x["vix"] for x in rows)
    low, high = cuts[len(cuts) // 3], cuts[2 * len(cuts) // 3]
    report(f"VIX under {low:.1f}", [x for x in rows if x["vix"] < low])
    report(f"VIX {low:.1f} to {high:.1f}", [x for x in rows if low <= x["vix"] < high])
    report(f"VIX {high:.1f} and up", [x for x in rows if x["vix"] >= high])
    gap = []
    for i in range(len(rows) - FORWARD):
        realised = math.sqrt(sum(rows[j]["r"] ** 2 for j in range(i, i + FORWARD)) / FORWARD * 252) * 100
        gap.append(rows[i]["vix"] - realised)
    above = sum(1 for g in gap if g > 0) / len(gap)
    print(f"VIX minus the next {FORWARD} sessions' realised volatility: mean {mean(gap):+.2f}, "
          f"median {median(gap):+.2f} points; VIX above on {above:.0%} of days")


if __name__ == "__main__":
    main()
