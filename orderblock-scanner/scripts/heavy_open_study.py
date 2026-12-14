"""How often is each early minute a Flow 'heavy minute' (at least 5x the usual volume), and why 0.9.1 changed it.

0.9.0 rule: a minute's usual volume is the median 1-minute volume of its 15-minute slot over the last five
sessions. The open always trades several times the rest of its slot, so 09:15 read as heavy on about a
third of stock-days: today's opening auction, not a large trader. 0.9.1 (``obscan.flow``): each of the
first ``OPEN_EACH_MIN`` minutes is measured against the same minute on the past days; later minutes keep
the slot rule. The script prints, for each minute 09:15-09:26, the share of stock-days flagged heavy
under both rules, and the 09:30-09:44 average for comparison.

    python -I scripts/heavy_open_study.py FOLDER     # one CSV of 1-minute bars per stock

Result (0.9.1, 102 held-out stocks, Dec 2025 - Dec 2026): 09:15 heavy on 35.6% of stock-days under the
slot rule and 4.2% under the per-minute one; 09:16 11.4% and 4.2%; 09:17 7.8% and 4.9%; 09:30-09:44
average 6.9% (unchanged).
"""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from obscan.flow import (  # noqa: E402
    BASELINE_DAYS,
    HEAVY_X,
    MIN_BASELINE_DAYS,
    MIN_SLOT_SAMPLES,
    OPEN_EACH_MIN,
    SLOT_MIN,
)

OPEN = 9 * 60 + 15
SESSION_MIN = 375
SHOWN_MIN = 12
LATE = range(15, 30)


def sessions(path: Path) -> list[dict[int, float]]:
    days: dict[str, dict[int, float]] = defaultdict(dict)
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh):
            stamp = row["timestamp"]
            minute = int(stamp[11:13]) * 60 + int(stamp[14:16]) - OPEN
            if 0 <= minute < SESSION_MIN and row["volume"]:
                days[stamp[:10]][minute] = float(row["volume"])
    return [days[d] for d in sorted(days)]


def main() -> None:
    slot_rule: dict[int, int] = defaultdict(int)
    minute_rule: dict[int, int] = defaultdict(int)
    seen: dict[int, int] = defaultdict(int)
    for path in sorted(Path(sys.argv[1]).glob("*.csv")):
        days = sessions(path)
        for i in range(MIN_BASELINE_DAYS, len(days)):
            past = days[max(0, i - BASELINE_DAYS):i]
            slot = {}
            for s in range(2):
                sample = [v for d in past for m, v in d.items() if m // SLOT_MIN == s and v > 0]
                slot[s] = median(sample) if len(sample) >= MIN_SLOT_SAMPLES else None
            own = {}
            for m in range(OPEN_EACH_MIN):
                sample = [d[m] for d in past if d.get(m, 0) > 0]
                own[m] = median(sample) if len(sample) >= MIN_BASELINE_DAYS else None
            for m, v in days[i].items():
                if m >= 2 * SLOT_MIN:
                    continue
                seen[m] += 1
                usual = slot.get(m // SLOT_MIN)
                if usual and v >= HEAVY_X * usual:
                    slot_rule[m] += 1
                usual = own[m] if m < OPEN_EACH_MIN else usual
                if usual and v >= HEAVY_X * usual:
                    minute_rule[m] += 1
    print("minute  heavy, slot rule  heavy, 0.9.1 rule")
    for m in range(SHOWN_MIN):
        clock = f"{(OPEN + m) // 60:02d}:{(OPEN + m) % 60:02d}"
        print(f"{clock}   {slot_rule[m] / seen[m]:13.3f}  {minute_rule[m] / seen[m]:16.3f}")
    late = sum(slot_rule[m] for m in LATE) / sum(seen[m] for m in LATE)
    print(f"09:30-09:44 average {late:.4f}")


if __name__ == "__main__":
    main()
