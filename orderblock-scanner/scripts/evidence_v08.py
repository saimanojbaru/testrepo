"""The 0.8.0 evidence: every number in ``obscan/evidence.py`` and the README's "Re-measured for 0.8.0".

0.7.0's numbers came from ``scripts/evidence_v07.py`` (commit 1780b7b). This version, for the third-pass audit:
standard errors are clustered by trading day and by stock (``obscan.evaluate.two_way_se``); futures pay a tick a
fill (``obscan.costs.slippage_bps``); cash and futures are also shown at 2 and 3 bps spreads; the forward test's
operating characteristics are given at the option replay's own estimates and with option-sized trade-to-trade
variation; the replay's expiry-day exits are counted.

Inputs (see docs/forward-test-protocol.md, "Reproducing the evidence", for how each is made):

* ``--exports DIR``: nine ``obscan calibrate --json`` exports, named
  ``{ho,oh,od}_{live_fixed,live_card,study_close}.json``, for the three samples, none of them
  the data the rules were designed on:
    ho  held-out stocks, design year      (other stocks)
    oh  held-out stocks, earlier year     (other stocks, another year)
    od  design stocks, earlier year       (the same stocks, another year)
  made with ``--live``, ``--live --target card`` and ``--entry close`` respectively;
* ``--nifty CSV`` (repeat for each year): NIFTY 50 one-minute bars, for the day-range regimes;
* ``--index-dir DIR``: one-minute bars of the six indices, for the lead-lag table: ``NIFTY.csv``, ``BANKNIFTY.csv``,
  ``FINNIFTY.csv``, ``MIDCPNIFTY.csv``, ``SENSEX.csv``, ``BANKEX.csv`` as ``obscan fetch`` writes them (Upstox's
  names, ``Nifty 50.csv``, ``Nifty Bank.csv``, ``Nifty Fin Service.csv``, ``NIFTY MID SELECT.csv``, also work);
* ``--instruments FILE``: Upstox's NSE instrument master (``NSE.json.gz``), for option lot sizes.

Random draws use fixed seeds (11 for the volatility-noise replay, 7 for the protocol bootstrap, 13 for the simulated
option results), so a rerun on the same inputs prints the same numbers. Run with ``python -I`` (the inputs are
downloads):

    python -I scripts/evidence_v08.py --exports ev7 --nifty oot/idx/NIFTY.csv --nifty "idx1m/Nifty 50.csv" \\
        --index-dir idx1m --instruments NSE.json.gz --out ev8/evidence.json > ev8/evidence.txt
"""
import argparse
import csv
import datetime as dt
import gzip
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

# The obscan package of this checkout, so the numbers come from the code at the same commit (and -I keeps
# the data folders, which hold downloads, off the import path).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from obscan.costs import charges, round_trip_bps, slippage_bps  # noqa: E402
from obscan.evaluate import clustered_se, two_way_se  # noqa: E402
from obscan.options import bs_price  # noqa: E402
from obscan.timeutil import ist_day, ist_seconds_of_day, parse_timestamp  # noqa: E402

ARGS = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ARGS.add_argument("--exports", required=True, help="folder with the nine calibrate exports")
ARGS.add_argument("--nifty", action="append", required=True, help="NIFTY 50 one-minute CSV (repeat per year)")
ARGS.add_argument("--index-dir", required=True, help="folder with the six indices' one-minute CSVs")
ARGS.add_argument("--instruments", required=True, help="Upstox NSE instrument master, NSE.json.gz")
ARGS.add_argument("--out", required=True, help="where to write the numbers as JSON")
A = ARGS.parse_args()
NAMES = {"ho": "held-out stocks, Dec 2025-Dec 2026", "oh": "held-out stocks, Dec 2024-Nov 2025",
         "od": "design stocks, Dec 2024-Nov 2025"}
VALUE = {"futures": 1_000_000, "cash": 500_000}
FUT = round_trip_bps("futures", VALUE["futures"])
CASH = round_trip_bps("cash", VALUE["cash"])
SPREADS = (1.0, 2.0, 3.0)  # bps of the price, paid once a round trip
OUT: dict = {"costs_bps": {"futures": round(FUT, 2), "cash": round(CASH, 2)}}
YEAR = 365.0 * 86400


def load(prefix, kind):
    try:
        with open(f"{A.exports}/{prefix}_{kind}.json") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


DATA = {}
for p in NAMES:
    sets = {k: load(p, k) for k in ("live_fixed", "live_card", "study_close")}
    if sets["live_fixed"] is not None:
        DATA[p] = sets
print(f"Datasets: {', '.join(f'{p} ({NAMES[p]})' for p in DATA)}")
print(f"Round trip: futures {FUT:.2f} bps at Rs 10L plus a tick a fill, cash intraday {CASH:.2f} bps at Rs 5L "
      "(both incl. a 1 bp spread)")
print("Standard errors (±) are clustered by trading day and by stock\n")


def stat(vals, days, stocks=None):
    """Mean and standard error: two-way (day and stock) when the stocks are given; ``se_day`` is by day only."""
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "se": None, "se_day": None}
    if n < 2:
        return {"n": n, "mean": round(vals[0], 4), "se": None, "se_day": None}
    by_day = clustered_se(vals, days)
    se = two_way_se(vals, days, stocks) if stocks is not None else by_day
    return {"n": n, "mean": round(sum(vals) / n, 4), "se": round(se, 4), "se_day": round(by_day, 4)}


def stat_of(vals, rows):
    return stat(vals, [r["day"] for r in rows], [r["symbol"] for r in rows])


def fmt(s):
    if not s["n"]:
        return "n=0".ljust(22)
    se = f"±{s['se']:.3f}" if s["se"] is not None else ""
    return f"n={s['n']:<5} {s['mean']:+.3f}R {se}".ljust(22)


def halves(rows):
    days = sorted({r["day"] for r in rows})
    if not days:
        return [], []
    cut = days[len(days) // 2]
    return [r for r in rows if r["day"] < cut], [r for r in rows if r["day"] >= cut]


def cost_bps(r, instrument, spread=1.0):
    """One trade's round trip: charges at the default size and the spread, plus futures' tick a fill."""
    return round_trip_bps(instrument, VALUE[instrument], spread) + slippage_bps(instrument, r["entry"])


def net(r, instrument, spread=1.0):
    return r["r"] - cost_bps(r, instrument, spread) / r["risk_bps"] if r["risk_bps"] > 0 else r["r"]


def s_of(rows, f=lambda r: r["r"]):
    return stat_of([f(r) for r in rows], rows)


def pooled(kind, grade=None, sets=None):
    out = []
    for p, d in DATA.items():
        if sets and p not in sets:
            continue
        rows = d.get(kind) or []
        out += [dict(r, ds=p) for r in rows if grade is None or r["grade"] == grade]
    return out


# ---------- A. grade summary ---------------------------------------------------------------------------------
print("A. Trade R by grade (entry at the alert bar's close, before costs unless stated)")
OUT["A"] = {}
for kind in ("live_fixed", "live_card"):
    print(f"  {kind}")
    for p in list(DATA) + ["all"]:
        rows_all = pooled(kind) if p == "all" else (DATA[p].get(kind) or [])
        for g in "ABC":
            rows = [r for r in rows_all if r["grade"] == g]
            h1, h2 = halves(rows) if p != "all" else ([], [])
            s = s_of(rows)
            line = f"    {p:<4}{g}  {fmt(s)}"
            if p != "all":
                line += f" halves {fmt(s_of(h1))} {fmt(s_of(h2))}"
            if g == "A":
                fut = s_of(rows, lambda r: net(r, "futures"))
                cash = s_of(rows, lambda r: net(r, "cash"))
                line += f" net fut {fmt(fut)} net cash {fmt(cash)}"
            print(line)
            OUT["A"][f"{kind}/{p}/{g}"] = {"all": s, "h1": s_of(h1), "h2": s_of(h2),
                                           "net_fut": s_of(rows, lambda r: net(r, "futures")),
                                           "net_cash": s_of(rows, lambda r: net(r, "cash"))}
print()
A_ROWS = pooled("live_fixed", "A")
print("  Grade A by sample (live, fixed 2R), with the by-day-only error for comparison:")
for lab, rows in (("ho: held-out stocks, design year", [r for r in A_ROWS if r["ds"] == "ho"]),
                  ("oh: held-out stocks, earlier year", [r for r in A_ROWS if r["ds"] == "oh"]),
                  ("od: design stocks, earlier year", [r for r in A_ROWS if r["ds"] == "od"]),
                  ("ho + oh: held-out stocks only", [r for r in A_ROWS if r["ds"] in ("ho", "oh")]),
                  ("all three pooled", A_ROWS)):
    s = s_of(rows)
    print(f"    {lab:<36} {fmt(s)} (by day only ±{s['se_day']:.3f})")
    OUT["A"][f"sample/{lab.split(':')[0]}"] = s
tick = sorted(slippage_bps("futures", r["entry"]) for r in A_ROWS)
print(f"  Futures tick a fill, grade-A trades: median {tick[len(tick) // 2]:.2f} bps a round trip, "
      f"mean {sum(tick) / len(tick):.2f}")
OUT["costs_bps"]["futures_tick_median"] = round(tick[len(tick) // 2], 2)
OUT["costs_bps"]["futures_tick_mean"] = round(sum(tick) / len(tick), 2)
print("  Cost sensitivity, grade A pooled (live, fixed 2R), spread paid once a round trip:")
OUT["A"]["sensitivity"] = {}
for instrument in ("futures", "cash"):
    cells = []
    for spread in SPREADS:
        s = s_of(A_ROWS, lambda r, i=instrument, sp=spread: net(r, i, sp))
        cells.append(f"{spread:g} bp {s['mean']:+.3f}R ±{s['se']:.3f}")
        OUT["A"]["sensitivity"][f"{instrument}/{spread:g}"] = s
    print(f"    {instrument:<8} " + "   ".join(cells))
print()

# ---------- B. paired card target vs fixed 2R ----------------------------------------------------------------
print("B. Card's first target vs fixed 2R, same grade-A alerts (paired by symbol and minute)")
OUT["B"] = {}
for p in list(DATA) + ["all"]:
    fx = pooled("live_fixed", "A") if p == "all" else [r for r in DATA[p]["live_fixed"] if r["grade"] == "A"]
    cd = pooled("live_card") if p == "all" else (DATA[p].get("live_card") or [])
    cmap = {(r["symbol"], r["entry_ts"]): r for r in cd}
    pairs = [(r, cmap[(r["symbol"], r["entry_ts"])]) for r in fx if (r["symbol"], r["entry_ts"]) in cmap]
    if not pairs:
        continue
    fxs = [f for f, _ in pairs]
    diff = stat_of([c["r"] - f["r"] for f, c in pairs], fxs)
    sf = stat_of([f["r"] for f, _ in pairs], fxs)
    sc = stat_of([c["r"] for _, c in pairs], fxs)
    dist = sorted(abs(c["target"] - c["entry"]) / abs(c["entry"] - c["stop"])
                  for _, c in pairs if c["entry"] != c["stop"])
    med = dist[len(dist) // 2] if dist else None
    wins_f = sum(1 for f, _ in pairs if f["outcome"] == "win") / len(pairs)
    wins_c = sum(1 for _, c in pairs if c["outcome"] == "win") / len(pairs)
    print(f"  {p:<4} pairs={len(pairs):<5} fixed {fmt(sf)} card {fmt(sc)} "
          f"card-fixed {diff['mean']:+.3f}R ±{diff['se']:.3f}"
          f"  card target median {med:.2f}R  win rate fixed {wins_f:.0%} card {wins_c:.0%}")
    OUT["B"][p] = {"pairs": len(pairs), "fixed": sf, "card": sc, "diff": diff, "card_target_median_r": round(med, 2)}
print()

# ---------- C. bias filter -----------------------------------------------------------------------------------
print("C. Bias filter and entry-zone choice: study-timing grade-A touches the live plan kept vs dropped")
OUT["C"] = {}
for p, d in DATA.items():
    st = d.get("study_close")
    if not st:
        continue
    live_keys = {(r["symbol"], r["entry_ts"]) for r in d["live_fixed"]}
    a = [r for r in st if r["grade"] == "A"]
    kept = [r for r in a if (r["symbol"], r["entry_ts"]) in live_keys]
    drop = [r for r in a if (r["symbol"], r["entry_ts"]) not in live_keys]
    sk, sd = s_of(kept), s_of(drop)
    diff = sk["mean"] - sd["mean"]
    se = math.sqrt((sk["se"] or 0) ** 2 + (sd["se"] or 0) ** 2)
    k1, k2 = halves(kept)
    d1, d2 = halves(drop)
    print(f"  {p:<4} kept {fmt(sk)} dropped {fmt(sd)} kept-dropped {diff:+.3f}R ±{se:.3f}  "
          f"halves kept {s_of(k1)['mean']:+.3f}/{s_of(k2)['mean']:+.3f} "
          f"dropped {s_of(d1)['mean']:+.3f}/{s_of(d2)['mean']:+.3f}")
    OUT["C"][p] = {"kept": sk, "dropped": sd, "diff": round(diff, 4), "se": round(se, 4)}
    smap = {(r["symbol"], r["entry_ts"]): r for r in st}
    la = [r for r in d["live_fixed"] if r["grade"] == "A"]
    matched = [(r, smap[(r["symbol"], r["entry_ts"])]) for r in la if (r["symbol"], r["entry_ts"]) in smap]
    both = [r for r, s in matched if s["grade"] == "A"]
    other = [r for r, s in matched if s["grade"] != "A"]
    print(f"       live grade A: also study A {fmt(s_of(both))} study B/C {fmt(s_of(other))}")
    OUT["C"][p + "/live_A_study_A"] = s_of(both)
    OUT["C"][p + "/live_A_study_BC"] = s_of(other)
print()

# ---------- D. stop width ------------------------------------------------------------------------------------
BUCKETS = [(0, 15), (15, 25), (25, 35), (35, 50), (50, 1e9)]
print("D. Grade A by stop width (live, fixed 2R): gross and after futures / cash costs")
OUT["D"] = {}
for p in list(DATA) + ["all"]:
    rows = pooled("live_fixed", "A") if p == "all" else [r for r in DATA[p]["live_fixed"] if r["grade"] == "A"]
    if not rows:
        continue
    print(f"  {p}")
    for lo, hi in BUCKETS:
        b = [r for r in rows if lo <= r["risk_bps"] < hi]
        if not b:
            continue
        label = f"{lo:g}-{hi:g}" if hi < 1e8 else f"{lo:g}+"
        h1, h2 = halves(b) if p != "all" else ([], [])
        g = s_of(b)
        nf = s_of(b, lambda r: net(r, "futures"))
        nc = s_of(b, lambda r: net(r, "cash"))
        hl = f" halves {s_of(h1)['mean'] or 0:+.3f}/{s_of(h2)['mean'] or 0:+.3f}" if p != "all" else ""
        print(f"    {label:>6} bps  share {len(b) / len(rows):4.0%}  gross {fmt(g)} fut {fmt(nf)} cash {fmt(nc)}{hl}")
        OUT["D"][f"{p}/{label}"] = {"share": round(len(b) / len(rows), 3), "gross": g, "fut": nf, "cash": nc}
    wide = [r for r in rows if r["risk_bps"] >= 35]
    if wide and p == "all":
        by = {q: s_of([r for r in wide if r["ds"] == q], lambda r: net(r, "futures")) for q in DATA}
        print("    35+ bps after futures costs by dataset: " + "  ".join(f"{q} {fmt(s)}" for q, s in by.items()))
        OUT["D"]["wide_by_ds_fut"] = by
    med = sorted(r["risk_bps"] for r in rows)[len(rows) // 2]
    print(f"    median stop {med:.1f} bps")
    OUT["D"][f"{p}/median_stop_bps"] = round(med, 1)
print()


# ---------- E. regimes ---------------------------------------------------------------------------------------
def read_index(path):
    days = defaultdict(lambda: [None, -1e18, 1e18])
    closes = []
    with open(path) as f:
        for row in csv.DictReader(f):
            ts = parse_timestamp(row["timestamp"])
            d = ist_day(ts)
            rec = days[d]
            if rec[0] is None:
                rec[0] = float(row["open"])
            rec[1] = max(rec[1], float(row["high"]))
            rec[2] = min(rec[2], float(row["low"]))
            closes.append((ts, float(row["close"])))
    return {d: (hi - lo) / op * 100 for d, (op, hi, lo) in days.items()}, closes


RANGE = {}
for nifty_csv in A.nifty:
    RANGE.update(read_index(nifty_csv)[0])
TRADING = set(RANGE)
LAST_DATA_DAY = max(TRADING)
vals = sorted(RANGE.values())
T1, T2 = vals[len(vals) // 3], vals[2 * len(vals) // 3]


def date_of(day):
    return dt.date(1970, 1, 1) + dt.timedelta(days=day)


def day_of(date):
    return (date - dt.date(1970, 1, 1)).days


def is_trading(day):
    if day > LAST_DATA_DAY or day < min(TRADING):
        return date_of(day).weekday() < 5
    return day in TRADING


def roll_back(day):
    while not is_trading(day):
        day -= 1
    return day


SWITCH = day_of(dt.date(2025, 9, 1))  # NSE moved expiries from Thursday to Tuesday


def monthly_expiry(year, month):
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - dt.timedelta(days=1)
    wd = 3 if day_of(last) < SWITCH else 1  # Thursday before the switch, Tuesday after
    while last.weekday() != wd:
        last -= dt.timedelta(days=1)
    return roll_back(day_of(last))


def weekly_expiry_day(day):
    """NIFTY's weekly expiry for the week containing ``day``."""
    d = date_of(day)
    wd = 3 if day < SWITCH else 1
    e = d + dt.timedelta(days=(wd - d.weekday()) % 7)
    return roll_back(day_of(e))


EXPIRIES = sorted({monthly_expiry(y, m) for y in (2024, 2025, 2026, 2027) for m in range(1, 13)})


def next_expiry(ts):
    """Nearest monthly expiry still live at ts (15:30 IST on its day), as epoch seconds."""
    for e in EXPIRIES:
        e_ts = e * 86400 - 19800 + 930 * 60
        if e_ts > ts:
            return e, e_ts
    raise ValueError("no expiry")


def regime_of(r):
    d = r["day"]
    rng = RANGE.get(d)
    vol = None if rng is None else ("calm" if rng < T1 else "normal" if rng < T2 else "volatile")
    e, _ = next_expiry(r["entry_ts"])
    if d == e:
        exp = "monthly expiry day"
    elif e - d <= 6 and sum(1 for k in range(d, e + 1) if is_trading(k)) <= 5:
        exp = "expiry week (before the day)"
    else:
        exp = "other days"
    wk = "NIFTY weekly expiry day" if weekly_expiry_day(d) == d else "not weekly expiry day"
    sec = ist_seconds_of_day(r["entry_ts"] + 60)
    hh = sec // 1800 * 30  # half hours
    tod = f"{hh // 60:02d}:{hh % 60:02d}"
    if sec >= 15 * 3600:
        tod = "15:00+"
    return {"vol": vol, "exp": exp, "wk": wk, "tod": tod, "dow": date_of(d).strftime("%a")}


print(f"E. Regimes, all out-of-sample sets pooled, live fixed 2R (NIFTY day range terciles at {T1:.2f}% / {T2:.2f}%)")
OUT["E"] = {"terciles_pct": [round(T1, 3), round(T2, 3)]}
allrows = pooled("live_fixed")
for r in allrows:
    r.update(regime_of(r))
for key, title in (("vol", "NIFTY day range"), ("exp", "Monthly expiry"), ("wk", "NIFTY weekly expiry"),
                   ("tod", "Alert time (IST)"), ("dow", "Weekday")):
    print(f"  {title}")
    labels = sorted({r[key] for r in allrows if r[key] is not None})
    for lab in labels:
        a = [r for r in allrows if r[key] == lab and r["grade"] == "A"]
        bc = [r for r in allrows if r[key] == lab and r["grade"] != "A"]
        if not a and not bc:
            continue
        a1 = [r for r in a if r["ds"] == "ho"]
        a2 = [r for r in a if r["ds"] != "ho"]
        outc = defaultdict(int)
        for r in a:
            outc[r["outcome"]] += 1
        hold = sorted((r["exit_ts"] - r["entry_ts"] - 60) / 60 for r in a)
        oc = " ".join(f"{k} {v / len(a):.0%}" for k, v in sorted(outc.items())) if a else ""
        hm = f" median hold {hold[len(hold) // 2]:.0f} min" if hold else ""
        print(f"    {lab:<30} A {fmt(s_of(a))} "
              f"(design yr {s_of(a1)['mean'] or 0:+.3f}, earlier yr {s_of(a2)['mean'] or 0:+.3f})"
              f"  B+C {fmt(s_of(bc))} {oc}{hm}")
        OUT["E"][f"{key}/{lab}"] = {"A": s_of(a), "A_design_year": s_of(a1), "A_earlier_year": s_of(a2), "BC": s_of(bc)}
print()

# ---------- F. option replay ---------------------------------------------------------------------------------
with gzip.open(A.instruments) as f:
    master = json.load(f)
LOTS = {}
for row in master:
    if row.get("segment") == "NSE_FO" and row.get("instrument_type") in ("CE", "PE"):
        LOTS.setdefault(row.get("underlying_symbol"), int(row.get("lot_size") or 0))


def replay(r, iv, div, spread, itm=0.0):
    """One grade-A trade bought as the option of the nearest monthly expiry (the app's pick).

    ``itm``: strike this fraction of the price in the money (0 = at the money). The spread is the same
    number of rupees for every strike: ``spread`` times the at-the-money premium."""
    call = r["direction"] == "bull"
    s0, stop = r["entry"], r["stop"]
    risk = abs(s0 - stop)
    s1 = s0 + r["r"] * risk if call else s0 - r["r"] * risk
    t_in = r["entry_ts"] + 60
    _, e_ts = next_expiry(t_in)
    t0 = max(e_ts - t_in, 300) / YEAR
    t1 = max(e_ts - r["exit_ts"], 60) / YEAR
    k = s0 * (1 - itm) if call else s0 * (1 + itm)
    half = spread * bs_price(s0, s0, t0, iv, call) / 2
    p0 = bs_price(s0, k, t0, iv, call)
    p_stop = bs_price(stop, k, t0, iv, call)
    p1 = bs_price(s1, k, t1, max(iv + div, 0.05), call)
    lot = LOTS.get(r["symbol"]) or max(1, round(750_000 / s0))
    ask0 = p0 + half
    bid_stop = max(p_stop - half, 0.05)
    bid1 = max(p1 - half, 0.05)
    fee_plan = charges("options", ask0 * lot, bid_stop * lot)
    risk_lot = (ask0 - bid_stop) * lot + fee_plan
    gross_risk = (p0 - p_stop) * lot
    pnl = (bid1 - ask0) * lot - charges("options", ask0 * lot, bid1 * lot)
    cost_r = ((ask0 - p0) + (p_stop - bid_stop)) * lot / gross_risk + fee_plan / gross_risk
    return pnl / risk_lot, (p1 - p0) / (p0 - p_stop), cost_r


print("F. Option replay of every grade-A alert along its real price path (ATM, nearest monthly expiry)")
print("   R = option P&L after spread and charges / option risk the card would show (ask to stop-bid, plus charges)")
OUT["F"] = {}
arows = [r for r in allrows if r["grade"] == "A"]
print("   The volatility levels are a sensitivity grid (assumed, not measured: there are no historical option quotes)")
for iv in (0.20, 0.30):
    raw = stat_of([replay(r, iv, 0, 0)[1] for r in arows], arows)
    print(f"  IV {iv:.0%}: frictionless option R {fmt(raw)} (stock R on the same trades {fmt(s_of(arows))})")
    OUT["F"][f"iv{iv:.2f}/frictionless"] = raw
    for spread in (0.005, 0.01, 0.02):
        cells = []
        for div in (-0.02, 0.0, 0.02):
            res = [replay(r, iv, div, spread) for r in arows]
            s = stat_of([x[0] for x in res], arows)
            cells.append(f"dIV {div * 100:+.0f}: {s['mean']:+.3f}R ±{s['se']:.3f}")
            OUT["F"][f"iv{iv:.2f}/spread{spread}/div{div:+.2f}"] = s
            if div == 0:
                OUT["F"][f"iv{iv:.2f}/spread{spread}/cost_r"] = round(sum(x[2] for x in res) / len(res), 3)
        print(f"    spread {spread:.1%} of premium  " + "   ".join(cells)
              + f"   (costs {OUT['F'][f'iv{iv:.2f}/spread{spread}/cost_r']:.2f}R of gross option risk)")
# by stop width and alert time, ATM and 2% in the money (IV 25%, spread 1% of the ATM premium, no IV change)
print("  By stop width and alert time (IV 25%, spread 1% of the ATM premium, IV unchanged):")
for key, groups in (("stop", [(lo, hi) for lo, hi in BUCKETS]), ("tod", None)):
    labels = groups if groups else sorted({r["tod"] for r in arows})
    for g in labels:
        if key == "stop":
            sub = [r for r in arows if g[0] <= r["risk_bps"] < g[1]]
            lab = f"stop {g[0]:g}-{g[1]:g} bps" if g[1] < 1e8 else f"stop {g[0]:g}+ bps"
        else:
            sub = [r for r in arows if r["tod"] == g]
            lab = f"alert {g}"
        if not sub:
            continue
        atm = stat_of([replay(r, 0.25, 0, 0.01)[0] for r in sub], sub)
        itm = stat_of([replay(r, 0.25, 0, 0.01, itm=0.02)[0] for r in sub], sub)
        fut = s_of(sub, lambda r: net(r, "futures"))
        print(f"    {lab:<20} ATM {fmt(atm)} 2% ITM {fmt(itm)} futures {fmt(fut)}")
        OUT["F"][f"{key}/{lab}"] = {"atm": atm, "itm2": itm, "fut": fut}
# implied volatility noise: how much it widens the spread of option results
random.seed(11)
STOCK_MEAN_A = sum(r["r"] for r in arows) / len(arows)
STOCK_SD_A = math.sqrt(sum((r["r"] - STOCK_MEAN_A) ** 2 for r in arows) / (len(arows) - 1))
print("  IV changes at random between entry and exit (IV 25%, spread 1% of the premium): mean and spread of the result")
for sig in (0.5, 1.0, 2.0):
    res = [replay(r, 0.25, random.gauss(0, sig / 100), 0.01)[0] for r in arows]
    m = sum(res) / len(res)
    sdv = math.sqrt(sum((x - m) ** 2 for x in res) / (len(res) - 1))
    s = stat_of(res, arows)
    print(f"    SD {sig:g} point(s): option R mean {m:+.3f} ±{s['se']:.3f}, SD {sdv:.2f} a trade "
          f"(stock R SD {STOCK_SD_A:.2f})")
    OUT["F"][f"ivnoise{sig}"] = {"mean": round(m, 4), "se": s["se"], "sd": round(sdv, 3)}
# what one point of implied volatility is worth, in the plan's R (vega over the option's entry-to-stop move)
from obscan.options import gamma_vega  # noqa: E402

vprs = []
for r in arows:
    call = r["direction"] == "bull"
    t0 = max(next_expiry(r["entry_ts"] + 60)[1] - r["entry_ts"] - 60, 300) / YEAR
    gross = bs_price(r["entry"], r["entry"], t0, 0.25, call) - bs_price(r["stop"], r["entry"], t0, 0.25, call)
    if gross > 0:
        vprs.append(gamma_vega(r["entry"], r["entry"], t0, 0.25)[1] / gross)
vprs.sort()
def q(f: float) -> float:
    return vprs[int(f * (len(vprs) - 1))]


print(f"  One point of IV in R of the plan (ATM, IV 25%): median {q(0.5):.2f}, quartiles {q(0.25):.2f}-{q(0.75):.2f}, "
      f"10th-90th {q(0.1):.2f}-{q(0.9):.2f}")
OUT["F"]["vol_point_r"] = {"median": round(q(0.5), 2), "q25": round(q(0.25), 2), "q75": round(q(0.75), 2),
                           "p10": round(q(0.1), 2), "p90": round(q(0.9), 2)}
# expiry-day trades
exp_rows = [r for r in arows if r["exp"] == "monthly expiry day"]
if exp_rows:
    res = [replay(r, 0.30, 0, 0.01) for r in exp_rows]
    s = stat_of([x[0] for x in res], exp_rows)
    print(f"  Expiry-day grade-A alerts (IV 30%, spread 1%): option R {fmt(s)}  stock R {fmt(s_of(exp_rows))}")
    OUT["F"]["expiry_day"] = s
    # The replay sells at the bid by the square-off and never holds to the close: no exercise, no assignment.
    # Stock options settle by delivery, so one left open in the money would become a delivery of the shares.
    late = [r for r in exp_rows if r["outcome"] == "timeout" and ist_seconds_of_day(r["exit_ts"]) >= 15 * 3600]
    itm_late = [r for r in late if r["r"] > 0]  # at the money at entry: in the money at exit when the stock gained
    print(f"  Expiry day: {len(late)} of {len(exp_rows)} grade-A trades were still open at the square-off, "
          f"{len(itm_late)} of them in the money; the replay sold each at the bid before the close")
    OUT["F"]["expiry_day_square_off"] = {"trades": len(exp_rows), "open_at_square_off": len(late),
                                         "in_the_money": len(itm_late)}
print()

# ---------- G. forward-test power ----------------------------------------------------------------------------
print("G. Forward test: how many grade-A trades it takes")
sd = math.sqrt(sum((r["r"] - sum(x["r"] for x in arows) / len(arows)) ** 2 for r in arows) / (len(arows) - 1))
stocks = {p: len({r["symbol"] for r in DATA[p]["live_fixed"]}) for p in DATA}
ndays = {p: len({r["day"] for r in DATA[p]["live_fixed"]}) for p in DATA}
na = {p: sum(1 for r in DATA[p]["live_fixed"] if r["grade"] == "A") for p in DATA}
rate = sum(na.values()) / sum(ndays[p] * stocks[p] for p in DATA)
print(f"  SD of grade-A trade R {sd:.2f}; {rate:.3f} grade-A alerts per stock per trading day")
OUT["G"] = {"sd": round(sd, 3), "per_stock_day": round(rate, 4), "n": {}}
for mu, lab in ((0.12, "gross edge +0.12R"), (0.05, "+0.05R"), (0.20, "+0.20R")):
    n = ((1.96 + 0.8416) * sd / mu) ** 2
    print(f"  to confirm {lab} at 80% power (two-sided 5%): {n:,.0f} trades = "
          f"{n / (rate * 50):,.0f} trading days on 50 stocks")
    OUT["G"]["n"][lab] = round(n)
from obscan.protocol import LOOKS, judge  # noqa: E402


def blocks_of(rows, value):
    """Whole trading days of (value less its mean, stock), for the day-block bootstrap."""
    vals = [value(r) for r in rows]
    mean = sum(vals) / len(vals)
    days = defaultdict(list)
    for r, v in sorted(zip(rows, vals, strict=True), key=lambda x: x[0]["entry_ts"]):
        days[(r["ds"], r["day"])].append((v - mean, r["symbol"]))
    return list(days.values()), mean


def oc_table(key, title, blocks, means, seed):
    """The protocol's verdicts over 2,000 runs per true mean, each run drawing whole days with replacement."""
    random.seed(seed)
    OUT["G"]["oc"][key] = {}
    print(f"  {title}")
    for mu in means:
        res = defaultdict(int)
        stop_n = []
        for _ in range(2000):
            vals, days, names = [], [], []
            k = 0
            while len(vals) < LOOKS[-1]:
                for v, sym in random.choice(blocks):
                    vals.append(v + mu)
                    days.append(k)
                    names.append(sym)
                k += 1
            n = LOOKS[-1]
            verdict = judge(vals[:n], days[:n], names[:n])
            res[verdict.decision] += 1
            stop_n.append(verdict.look or n)
        line = "  ".join(f"{d} {res[d] / 2000:4.0%}" for d in ("futility", "success", "inconclusive"))
        print(f"    true mean {mu:+.2f}R: {line}  average trades {sum(stop_n) / len(stop_n):.0f}")
        OUT["G"]["oc"][key][f"{mu:+.2f}"] = {d: round(res[d] / 2000, 3)
                                             for d in ("futility", "success", "inconclusive")}


OUT["G"]["oc"] = {}
print(f"  Registered protocol (looks at {', '.join(map(str, LOOKS))} trades, errors by day and stock), "
      "2,000 day-block bootstrap runs per row:")
stock_blocks, _ = blocks_of(arows, lambda r: r["r"])
oc_table("stock", "Stock R spread (the 0.7.0 table, now with two-way errors)", stock_blocks,
         (-0.30, -0.15, 0.0, 0.06, 0.12, 0.25), 7)
fut_blocks, fut_mean = blocks_of(arows, lambda r: net(r, "futures"))
oc_table("futures", f"Futures after costs and a tick a fill (measured {fut_mean:+.3f}R)", fut_blocks,
         (round(fut_mean, 2), -0.10, -0.05, 0.0, 0.06, 0.12), 7)
random.seed(13)
opt_vals = {id(r): replay(r, 0.25, random.gauss(0, 0.01), 0.01)[0] for r in arows}
opt_blocks, opt_mean = blocks_of(arows, lambda r: opt_vals[id(r)])
osd = math.sqrt(sum((v - opt_mean) ** 2 for v in opt_vals.values()) / (len(opt_vals) - 1))
oc_table("options", f"Options: replay spread (IV 25%, spread 1%, IV noise SD 1 point; SD {osd:.2f} a trade), "
         "at the replay's range of estimates", opt_blocks, (-0.22, -0.11, -0.06, -0.01, 0.0, 0.06, 0.12), 7)
OUT["G"]["option_sd"] = round(osd, 3)
print()

# ---------- H. cross-index lead-lag --------------------------------------------------------------------------
print("H. Cross-index lead-lag, one-minute returns, Dec 2025-Dec 2026 (corr of A now with B k minutes later)")
OUT["H"] = {}
# `obscan fetch --symbols NIFTY,...` writes NIFTY.csv; files saved under Upstox's index names work too.
files = {"NIFTY": "Nifty 50.csv", "BANKNIFTY": "Nifty Bank.csv", "FINNIFTY": "Nifty Fin Service.csv",
         "MIDCPNIFTY": "NIFTY MID SELECT.csv", "SENSEX": "SENSEX.csv", "BANKEX": "BANKEX.csv"}
rets = {}
for name, fn in files.items():
    own = Path(A.index_dir) / f"{name}.csv"
    _, closes = read_index(str(own if own.is_file() else Path(A.index_dir) / fn))
    out = {}
    for (t0, c0), (t1, c1) in zip(closes, closes[1:], strict=False):
        if t1 - t0 == 60 and ist_day(t0) == ist_day(t1) and c0 > 0:
            out[t1] = math.log(c1 / c0)
    rets[name] = out


def corr(a, b, k):
    xs, ys = [], []
    for t, x in a.items():
        y = b.get(t + 60 * k)
        if y is not None:
            xs.append(x)
            ys.append(y)
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    return sxy / math.sqrt(sxx * syy), n


for a, b in (("NIFTY", "BANKNIFTY"), ("NIFTY", "SENSEX"), ("BANKNIFTY", "FINNIFTY"), ("NIFTY", "MIDCPNIFTY"),
             ("SENSEX", "BANKEX"), ("BANKNIFTY", "BANKEX")):
    cells = []
    for k in (-3, -2, -1, 0, 1, 2, 3):
        c, n = corr(rets[a], rets[b], k)
        cells.append(f"{k:+d}:{c:+.3f}")
        OUT["H"][f"{a}->{b}/{k:+d}"] = round(c, 4)
    print(f"  {a:>10} -> {b:<10} " + " ".join(cells) + f"  (n={n:,}, 1/sqrt(n)={1 / math.sqrt(n):.4f})")

with open(A.out, "w") as f:
    json.dump(OUT, f, indent=1)
print(f"\nwrote {A.out}")
