"""The measured numbers the app quotes, kept in one place with where each one came from.

Every figure here comes from a run anyone can repeat (README, "Reproduce"). When a study
changes one, it changes here, and every screen, alert and Telegram reply that cites it follows.
Screens must show these as *measurements on the stock*, and anything derived from them for an
option or a future as an *estimate*.

All results use live timing: the plan as the app shows it, entered at the close of the minute
that touched the zone, the bias filter and entry-zone choice applied, fixed 2R target, exit at
the stop, the target, 120 minutes or 15:25. Standard errors are clustered by trading day. The
samples are all data the rules were not designed on:

* 102 held-out stocks, Dec 2025 - Dec 2026 (other stocks, the design year);
* the same 102 stocks, Dec 2024 - Nov 2025 (other stocks, an earlier year);
* the 16 design stocks, Dec 2024 - Nov 2025 (the same stocks, an earlier year).
"""

from __future__ import annotations

# Mean trade R per plan touch, before any costs, the three samples pooled.
GRADE_EDGE_R = {"A": 0.146, "B": 0.047, "C": 0.041}
GRADE_EDGE_SE = {"A": 0.026, "B": 0.021, "C": 0.012}
GRADE_N = {"A": 2857, "B": 4551, "C": 12290}
EDGE_SOURCE = ("2,857 grade-A alerts on stocks or years the rules were not designed on (Dec 2024 - Dec 2026), "
               "entry at the alert bar's close, 2R target, before costs")

# Grade A in each half-year of the two 102-stock samples: the edge moves a lot from period to period.
GRADE_A_HALVES = (("Dec 2024 - May 2025", 0.252), ("Jun - Nov 2025", 0.045),
                  ("Dec 2025 - May 2026", 0.108), ("Jun - Dec 2026", 0.138))

# Grade A after costs, every alert at its own stop (cost in R = round trip in bps / stop in bps):
# futures at Rs 10 lakh a lot (4.1 bps), cash intraday at Rs 5 lakh (5.5 bps). (mean, SE)
GRADE_A_NET = {"futures": (-0.117, 0.029), "cash": (-0.204, 0.031)}

# The option replay: the ATM call or put of the nearest monthly expiry, bought at the ask and sold at
# the bid along each grade-A trade's real price path, Black-Scholes at a fixed volatility, charges in.
# Keys: implied volatility and spread as a share of the premium. (mean R over the card's option risk, SE)
OPTION_REPLAY = {"iv20_spread1": (-0.012, 0.032), "iv30_spread1": (-0.113, 0.025),
                 "iv20_spread2": (-0.102, 0.031), "iv30_spread2": (-0.220, 0.024)}
# One point of implied volatility in R of a grade-A plan, ATM at 25% volatility (quartiles 0.39-1.08).
VOL_POINT_R_MEDIAN = 0.66

# Grade A's median stop distance in basis points of price, and how often it fires.
GRADE_A_MEDIAN_STOP_BPS = 23.3
GRADE_A_PER_STOCK_DAY = 0.052

# Grade-A alerts from this IST minute on lasted a median 6 minutes before the square-off time-out.
LATE_MIN = 15 * 60

# Trades a forward test needs to tell +0.12R from zero (80% power, two-sided 5%, SD of R 1.25).
TRADES_TO_CONFIRM_A = 853


def edge_of(grade: str | None) -> float | None:
    return GRADE_EDGE_R.get(grade or "")

# What the app is fit for, in one statement: the first line of the README, the audit pack, the app's
# first screen and the Telegram bot's /start. Kept here so every place says the same thing.
FITNESS_BADGE = "Negative expectancy after costs (estimate)"
FITNESS = ("Stock-zone context with a measured negative option expectancy. Grade-A setups made "
           f"+{GRADE_EDGE_R['A']:.2f}R a trade before costs on stocks and years the rules were not designed on; "
           "at typical stops every way of trading them costs more than that "
           "(options about -0.01 to -0.11R at a 1% spread, "
           f"futures {GRADE_A_NET['futures'][0]:+.2f}R, cash {GRADE_A_NET['cash'][0]:+.2f}R after costs). "
           "Use it on paper until the forward test decides.")


def evidence_payload() -> dict[str, object]:
    """The measured numbers, shaped for a screen: every figure with its standard error and sample."""
    options = []
    for key, (mean, se) in OPTION_REPLAY.items():
        iv, spread = key.split("_")
        options.append({"iv_pct": int(iv[2:]), "spread_pct": int(spread[6:]), "mean_r": mean, "se": se})
    return {
        "fitness": FITNESS, "badge": FITNESS_BADGE, "source": EDGE_SOURCE,
        "grades": [{"grade": g, "edge_r": GRADE_EDGE_R[g], "se": GRADE_EDGE_SE[g], "n": GRADE_N[g]} for g in "ABC"],
        "halves": [{"period": p, "edge_r": r} for p, r in GRADE_A_HALVES],
        "net": [{"instrument": k, "mean_r": m, "se": s} for k, (m, s) in GRADE_A_NET.items()],
        "options": options, "vol_point_r": VOL_POINT_R_MEDIAN, "median_stop_bps": GRADE_A_MEDIAN_STOP_BPS,
        "per_stock_day": GRADE_A_PER_STOCK_DAY, "trades_to_confirm": TRADES_TO_CONFIRM_A,
    }
