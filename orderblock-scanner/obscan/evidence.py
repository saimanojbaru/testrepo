"""The measured numbers the app quotes, kept in one place with where each one came from.

Every figure here comes from a run anyone can repeat (README, "Reproduce";
``scripts/evidence_v08.py``). When a study changes one, it changes here, and every screen, alert
and Telegram reply that cites it follows. Screens must show the stock results as *measurements*,
and anything derived from them for an option, a future or a cash trade as an *estimate*: costs,
fills and (for options) volatility are assumed, not observed.

All results use live timing: the plan as the app shows it, entered at the close of the minute
that touched the zone, the bias filter and entry-zone choice applied, fixed 2R target, exit at
the stop, the target, 120 minutes or 15:25. Standard errors are clustered two ways, by trading
day and by stock: a day's market and a stock's habits both repeat across trades. The samples
are all data the rules were not designed on:

* 102 held-out stocks, Dec 2025 - Dec 2026 (other stocks, the design year);
* the same 102 stocks, Dec 2024 - Nov 2025 (other stocks, an earlier year);
* the 16 design stocks, Dec 2024 - Nov 2025 (the same stocks, an earlier year).

None of this is a forward test: every sample is history that existed when the rules were fixed.
The forward test (``obscan.protocol``) is the only truly forward check.
"""

from __future__ import annotations

# Mean trade R per plan touch, before any costs, the three samples pooled.
GRADE_EDGE_R = {"A": 0.146, "B": 0.047, "C": 0.041}
GRADE_EDGE_SE = {"A": 0.027, "B": 0.021, "C": 0.012}
GRADE_N = {"A": 2857, "B": 4551, "C": 12290}
EDGE_SOURCE = ("2,857 grade-A alerts on stocks or years the rules were not designed on (Dec 2024 - Dec 2026), "
               "entry at the alert bar's close, 2R target, before costs")

# Grade A in each sample on its own (label, mean, SE, n). The pooled +0.146R leans on the earlier year;
# the held-out stocks in the design year, the closest thing to the app's present, made +0.121R.
GRADE_A_SAMPLES = (("Held-out stocks, design year (Dec 2025 - Dec 2026)", 0.121, 0.040, 1433),
                   ("Held-out stocks, earlier year (Dec 2024 - Nov 2025)", 0.172, 0.041, 1289),
                   ("Design stocks, earlier year (Dec 2024 - Nov 2025)", 0.160, 0.110, 135),
                   ("Held-out stocks, both years", 0.145, 0.028, 2722))

# Grade A in each half-year of the two 102-stock samples: the edge moves a lot from period to period.
GRADE_A_HALVES = (("Dec 2024 - May 2025", 0.252), ("Jun - Nov 2025", 0.045),
                  ("Dec 2025 - May 2026", 0.108), ("Jun - Dec 2026", 0.138))

# Why grade A needs 13:00 (the afternoon check). Every plan touch in the three samples, all grades (19,698), by the
# hour it came: mean R before costs, two-way clustered SE, n (from, to, mean, SE, n). The line was set on the grade
# study's design data, where touches from 13:00 beat random entries at the same minute by +0.13R in both halves of
# the year, against +0.04R before it. Here the afternoon still did better, by less: +0.080R (SE 0.018, n 7,153)
# against +0.044R (SE 0.014, n 12,545) by the grade's own check, a gap of +0.036R (SE 0.022); over random entries
# +0.053R (SE 0.022). The first 45 minutes did worst, and 12:00-13:00 did as well as any afternoon hour.
EDGE_BY_HOUR = (("09:15", "10:00", -0.001, 0.021, 4336), ("10:00", "11:00", 0.032, 0.023, 2978),
                ("11:00", "12:00", 0.066, 0.028, 2662), ("12:00", "13:00", 0.113, 0.027, 2612),
                ("13:00", "14:00", 0.076, 0.033, 2612), ("14:00", "15:00", 0.102, 0.029, 2701),
                ("15:00", "15:30", 0.049, 0.018, 1797))
AFTERNOON_SPLIT = {"before": (0.044, 0.014, 12545), "after": (0.080, 0.018, 7153), "gap": (0.036, 0.022)}

# An estimate after costs counts as positive only above one standard error of grade A's edge, and never
# below 0.03R. The critical tier and the card's after-costs badge use this same line.
MARGIN_FLOOR_R = 0.03
EDGE_MARGIN_R = max(GRADE_EDGE_SE["A"], MARGIN_FLOOR_R)

# Grade A after costs, every alert at its own stop (cost in R = round trip in bps / stop in bps):
# futures at Rs 10 lakh a lot (4.1 bps with a 1 bp spread, plus a tick a fill: median 1.4 bps a
# round trip), cash intraday at Rs 5 lakh (5.5 bps). Estimates: the costs are a model. (mean, SE)
GRADE_A_NET = {"futures": (-0.246, 0.037), "cash": (-0.204, 0.033)}
# The same at wider spreads, in bps of the price, paid once a round trip: (instrument, spread, mean, SE).
COST_SENSITIVITY = (("futures", 1, -0.246, 0.037), ("futures", 2, -0.310, 0.038), ("futures", 3, -0.374, 0.040),
                    ("cash", 1, -0.204, 0.033), ("cash", 2, -0.268, 0.035), ("cash", 3, -0.332, 0.037))

# The option replay: the ATM call or put of the nearest monthly expiry, bought at the ask and sold at
# the bid along each grade-A trade's real price path, Black-Scholes at a fixed volatility, charges in.
# The volatility levels and spreads are a sensitivity grid, assumed, not measured: there are no
# historical intraday option quotes (NSE publishes end-of-day prices only). (IV %, spread % of the premium, mean R
# over the card's option risk, SE)
OPTION_REPLAY = ((20, 0.5, 0.045, 0.034), (20, 1, -0.012, 0.033), (20, 2, -0.102, 0.032),
                 (30, 0.5, -0.042, 0.027), (30, 1, -0.113, 0.026), (30, 2, -0.220, 0.025))
# Volatility that changes at random between entry and exit (IV 25%, spread 1%): (SD in points, mean, SE,
# SD of R a trade). The mean stays at or below zero; the spread of single results grows.
IV_NOISE = ((0.5, -0.067, 0.030, 1.20), (1, -0.058, 0.031, 1.36), (2, -0.024, 0.038, 1.79))
# One point of implied volatility in R of a grade-A plan, ATM at 25% volatility (quartiles 0.39-1.08).
VOL_POINT_R_MEDIAN = 0.66
# Expiry day: of 129 grade-A trades, 34 were open at the square-off, 19 of them in the money. The replay
# sold each at the bid before the close; a stock option held to the close settles by delivery.
EXPIRY_SQUARE_OFF = (34, 129, 19)

# The card's first structural target against the fixed 2R, same grade-A alerts: (card - 2R, SE, pairs).
CARD_VS_2R = (0.011, 0.024, 2776)

# Grade A's median stop distance in basis points of price, and how often it fires.
GRADE_A_MEDIAN_STOP_BPS = 23.3
GRADE_A_PER_STOCK_DAY = 0.052

# Every number here is for a plan that exits at a fixed 2R target, its stop, or the time limit.
PLAN_RR = 2.0

# Grade-A alerts from this IST minute on lasted a median 6 minutes before the square-off time-out.
LATE_MIN = 15 * 60

# What made the grade-A alerts lose, measured on the held-out stocks' two years (Dec 2024 - Dec 2026, 2,722
# grade-A alerts, 504 trading days; the factor study of 23 Dec 2026, README "Why the grade-A alerts lost money").
# Alerts at or after the 15:25 square-off: the plan closes as it opens, so every one made 0R before costs.
SQUARE_OFF_ALERTS = (152, 2722)
# Alerts before 15:25 whose after-cost estimate at the touch (``costs.after_costs``, the app's own, Rs 5 lakh) was
# zero or less: (mean R after costs, SE, alerts) by instrument. Their edge before costs was the same as the rest's
# (+0.15R): their stops were narrow, so the fixed costs were a large share of R.
COST_NEGATIVE_A = {"futures": (-0.301, 0.042, 2079), "cash": (-0.253, 0.039, 2003)}
# The grade-A alerts that still reach the phone at its default level (high) under both rules, same sample:
# (mean R after costs, SE, alerts). About one a trading day; not shown to be above zero.
LOUD_AFTER_RULES = {"futures": (0.055, 0.051, 491), "cash": (0.049, 0.049, 567)}
# A late entry, grade A, the three samples pooled (2,857 alerts): bought or sold at the close of the bar d minutes
# after the alert's bar, the plan's stop and target unchanged, skipped (0R) if either was reached first.
# (minutes late, mean R before costs, SE, change from entering on time, SE of the change; paired, by day).
LATE_ENTRY_A = ((0, 0.146, 0.026, 0.0, 0.0), (1, 0.090, 0.024, -0.055, 0.009), (2, 0.072, 0.023, -0.074, 0.012),
                (3, 0.060, 0.022, -0.086, 0.013), (5, 0.059, 0.021, -0.086, 0.015))

# The 0.11.0 risk-profile study (scripts/profile_study.py; README "Risk profiles"): the two held-out years, grade A,
# 1,433 + 1,289 alerts over 256 + 248 trading days. Each factor's fixed contrast, mean R before costs with it minus
# without it, errors clustered by day and stock: (design year, z; the year before, z; both pooled, z). A factor
# would have been used only at |z| >= PROFILE_Z_SELECT in the design year (Bonferroni over 15) and the same sign at
# z >= 1.645 the year before. None was.
PROFILE_Z_SELECT = 2.935
PROFILE_DAYS = 504
FACTOR_TESTS: dict[str, tuple[float, float, float, float, float, float]] = {
    "bear": (-0.011, -0.14, -0.112, -1.21, -0.060, -0.97),
    "all_checks": (-0.063, -0.88, -0.050, -0.66, -0.055, -1.08),
    "nifty_expiry": (0.100, 1.10, 0.107, 1.25, 0.103, 1.71),
    "monthly_expiry": (-0.070, -0.30, 0.136, 0.90, 0.044, 0.34),
    "big_gap": (0.047, 0.68, -0.034, -0.45, 0.007, 0.13),
    "against_move": (-0.153, -0.91, 0.163, 0.78, -0.028, -0.21),
    "high_rvol": (0.033, 0.36, 0.007, 0.07, 0.021, 0.35),
    "quiet_nifty": (-0.092, -0.90, 0.001, 0.01, -0.052, -0.65),
    "high_vix": (-0.022, -0.30, 0.066, 0.69, 0.002, 0.04),
    "at_extreme": (0.602, 1.27, -0.306, -0.49, 0.313, 0.74),
    "wide_yesterday": (-0.051, -0.63, -0.084, -0.84, -0.068, -1.12),
    "liquid": (0.031, 0.39, 0.123, 1.62, 0.074, 1.34),
    "heavyweight": (0.065, 0.40, -0.088, -0.66, -0.009, -0.09),
    "crowded": (-0.103, -1.09, -0.108, -1.07, -0.108, -1.57),
    "nifty15_with": (0.086, 1.00, 0.117, 1.22, 0.095, 1.46),
}
# Median 20-day turnover of the stocks behind the grade-A alerts, Rs crore a day (design year): the "liquid" split.
LIQUID_TURNOVER_CR = 223.0
# Each profile on the two held-out years pooled, as the app runs it (its tiers, caps and exit), per instrument:
# (trades, trades a day, mean R after costs, SE (day and stock), design year's mean, the year before's mean,
#  share that lost the whole stop, worst drawdown in R, worst day in R, longest run of trades lost after costs,
#  share of trades that lost money after costs: a trade closed at its entry loses the costs).
ProfileRow = tuple[int, float, float, float, float, float, float, float, float, int, float]
PROFILE_RECORD: dict[str, dict[str, ProfileRow]] = {
    "careful": {"futures": (198, 0.39, 0.104, 0.086, 0.107, 0.101, 0.33, -12.9, -2.2, 13, 0.58),
                "cash": (202, 0.40, 0.017, 0.074, 0.002, 0.034, 0.36, -11.3, -2.2, 13, 0.59)},
    "tested": {"futures": (491, 0.97, 0.054, 0.051, 0.070, 0.037, 0.35, -13.8, -3.7, 8, 0.54),
               "cash": (567, 1.12, 0.049, 0.049, 0.080, 0.012, 0.36, -15.9, -4.7, 12, 0.54)},
    "bold": {"futures": (474, 0.94, 0.064, 0.057, 0.116, 0.002, 0.37, -17.5, -3.7, 8, 0.56),
             "cash": (543, 1.08, 0.048, 0.054, 0.103, -0.017, 0.38, -21.5, -4.7, 12, 0.55)},
}
# Bold as first planned also took the plans whose costs exceed their edge (the medium tier): (trades, a day, mean R
# after costs, SE, worst day R, worst drawdown R). Why the app's Bold takes only the plans Tested takes.
BOLD_AS_PLANNED = {"futures": (1964, 3.90, -0.216, 0.049, -39.4, -456.1),
                   "cash": (1967, 3.90, -0.169, 0.043, -25.5, -382.3)}

# Trades a forward test needs to tell +0.12R from zero (80% power, two-sided 5%, SD of R 1.25).
TRADES_TO_CONFIRM_A = 853
# The registered protocol run on option results drawn like the replay's (IV 25%, spread 1%, volatility
# noise of one point: SD 1.36R a trade), 2,000 runs a row: (true mean R, futility, success, inconclusive).
OC_OPTIONS = ((-0.22, 0.726, 0.000, 0.274), (-0.11, 0.357, 0.000, 0.643), (-0.06, 0.185, 0.002, 0.814),
              (-0.01, 0.074, 0.008, 0.918), (0.00, 0.062, 0.013, 0.924), (0.06, 0.019, 0.068, 0.913),
              (0.12, 0.005, 0.209, 0.786))


# Every alert that is not a zone event, tested (scripts/alert_study.py): the next 30 minutes
# in the alert's own direction (a bearish sweep scores when the price falls), gross, in basis points, from the
# close of the minute it fired on, standard errors clustered by day. Two samples: the design year (Dec 2025 -
# Dec 2026: the six indices and the 16 design stocks) and the year before (NIFTY alone, the same 16 stocks).
# For a heavyweight it is its index's move: the index it weighs most in, NIFTY the year before.
# key -> ((mean bp, SE) design year, (mean bp, SE) year before, what was measured, the year before's sample)
ALERT_TESTS = {
    "index_sweep": ((-0.91, 0.54), (0.17, 0.79), "major sweeps on an index", "NIFTY"),
    "index_breakout": ((1.23, 1.03), (1.60, 1.37), "PDH/PDL breakouts on an index", "NIFTY"),
    "index_choch": ((0.48, 0.52), (-0.13, 0.60), "changes of character on an index", "NIFTY"),
    "heavy_sweep": ((-0.40, 0.40), (-0.33, 0.32), "a heavyweight's major sweeps, its index's move", "NIFTY"),
    "heavy_breakout": ((1.52, 1.02), (1.22, 0.83), "a heavyweight's PDH/PDL breakouts, its index's move", "NIFTY"),
    "stock_sweep": ((-2.00, 0.65), (-1.00, 0.60), "major sweeps on other stocks", "stocks"),
    "stock_breakout": ((3.05, 1.37), (-1.00, 1.31), "PDH/PDL breakouts on other stocks", "stocks"),
    "minor_sweep": ((-0.61, 0.26), (-0.44, 0.26), "minor sweeps on stocks", "stocks"),
}
ALERT_TEST_HORIZON_MIN = 30

def edge_of(grade: str | None) -> float | None:
    return GRADE_EDGE_R.get(grade or "")


# NIFTY's realised daily move over the move India VIX priced (scripts/vix_study.py: 508 sessions, Dec 2024 - Dec 2026;
# mean |move| over an at-the-money straddle's price at the VIX, SE 0.03). Option buyers paid for more than happened.
VIX_REALISED_RATIO = 0.87
VIX_REALISED_SE = 0.03
VIX_STRADDLE_WON = 0.34   # share of sessions a straddle priced at the VIX paid more than it cost

# The Flow tab's option levels against what followed (scripts/chain_study.py: NSE's end-of-day F&O files, 509
# sessions, Nov 2024 - Dec 2026, every level read at the close before). Walls: share of next sessions that broke
# the wall, and the share that break any level that far (in VIX-implied SDs). Expiry: the expiry close's mean
# distance, % of the price, from max pain, from the pin and from the strike at the money the evening before.
# Straddle: the at-the-money call and put at a close, held to expiry: payoff over price (mean, SE, closes).
CHAIN_TESTS = {
    "NIFTY": {"call_wall": (0.21, 0.21), "put_wall": (0.29, 0.29), "expiries": 107,
              "max_pain_pct": 0.663, "pin_pct": 0.659, "atm_pct": 0.628, "straddle": (0.93, 0.05, 505)},
    "BANKNIFTY": {"call_wall": (0.30, 0.29), "put_wall": (0.33, 0.35), "expiries": 26,
                  "max_pain_pct": 0.922, "pin_pct": 0.910, "atm_pct": 0.861, "straddle": (1.08, 0.16, 495)},
}

# What the app is fit for, in one statement: the first line of the README, the audit pack, the app's
# first screen and the Telegram bot's /start. Kept here so every place says the same thing. The advice
# follows the measurement: no way of trading grade A is above zero after costs, so it is not traded.
FITNESS_BADGE = "Paper only: negative after costs (estimate)"
FITNESS = ("Stock-zone context with a negative option expectancy, estimated from real price paths at an assumed "
           "volatility and spread. Do not trade it with money: use it on paper until the forward test decides. "
           f"Grade-A setups made +{GRADE_EDGE_R['A']:.2f}R a trade before costs on stocks and years the rules were "
           "not designed on; after costs no way of trading them is above zero beyond the margin of error "
           "(estimates: options -0.11 to -0.01R at a 1% spread of the premium, -0.04 to +0.05R at 0.5%; "
           f"futures {GRADE_A_NET['futures'][0]:+.2f}R; cash {GRADE_A_NET['cash'][0]:+.2f}R). "
           "On an index nothing it detects is a tested signal, and over two years NIFTY moved less than its options "
           f"priced ({VIX_REALISED_RATIO:.2f} of the daily move India VIX implied).")

# The same verdict in plain words, for the places a newcomer meets first (the phone's banner, the Telegram /start);
# the exact statement above stays one tap away (Evidence, /help, README, audit pack).
FITNESS_PLAIN = ("Not a tip service. In two years of tests the alerts made nothing you could count on after trading "
                 "costs, so practise with them on paper until the forward test decides.")


def evidence_payload() -> dict[str, object]:
    """The measured numbers, shaped for a screen: every figure with its standard error and sample."""
    return {
        "fitness": FITNESS, "fitness_plain": FITNESS_PLAIN, "badge": FITNESS_BADGE, "source": EDGE_SOURCE,
        "plan_rr": PLAN_RR, "margin_r": EDGE_MARGIN_R,
        "grades": [{"grade": g, "edge_r": GRADE_EDGE_R[g], "se": GRADE_EDGE_SE[g], "n": GRADE_N[g]} for g in "ABC"],
        "samples": [{"label": lab, "edge_r": m, "se": se, "n": n} for lab, m, se, n in GRADE_A_SAMPLES],
        "halves": [{"period": p, "edge_r": r} for p, r in GRADE_A_HALVES],
        "hours": [{"from": lo, "to": hi, "mean_r": m, "se": se, "n": n} for lo, hi, m, se, n in EDGE_BY_HOUR],
        "afternoon": {k: list(v) for k, v in AFTERNOON_SPLIT.items()},
        "net": [{"instrument": k, "mean_r": m, "se": s} for k, (m, s) in GRADE_A_NET.items()],
        "sensitivity": [{"instrument": k, "spread_bps": b, "mean_r": m, "se": s} for k, b, m, s in COST_SENSITIVITY],
        "options": [{"iv_pct": iv, "spread_pct": sp, "mean_r": m, "se": s} for iv, sp, m, s in OPTION_REPLAY],
        "iv_noise": [{"sd_points": sd, "mean_r": m, "se": s, "sd_r": spread} for sd, m, s, spread in IV_NOISE],
        "vol_point_r": VOL_POINT_R_MEDIAN, "median_stop_bps": GRADE_A_MEDIAN_STOP_BPS,
        "expiry_square_off": dict(zip(("open", "trades", "in_the_money"), EXPIRY_SQUARE_OFF, strict=True)),
        "card_vs_2r": dict(zip(("diff_r", "se", "n"), CARD_VS_2R, strict=True)),
        "per_stock_day": GRADE_A_PER_STOCK_DAY, "trades_to_confirm": TRADES_TO_CONFIRM_A,
        "oc_options": [{"mean_r": m, "futility": f, "success": s, "inconclusive": i} for m, f, s, i in OC_OPTIONS],
        "alert_tests": [{"key": k, "what": what, "horizon_min": ALERT_TEST_HORIZON_MIN, "earlier_sample": earlier,
                         "design_bp": a[0], "design_se": a[1], "earlier_bp": b[0], "earlier_se": b[1]}
                        for k, (a, b, what, earlier) in ALERT_TESTS.items()],
        "vix_test": {"ratio": VIX_REALISED_RATIO, "se": VIX_REALISED_SE, "won": VIX_STRADDLE_WON},
        "chain_tests": [{"symbol": sym, **{k: list(v) if isinstance(v, tuple) else v for k, v in row.items()}}
                        for sym, row in CHAIN_TESTS.items()],
        "profiles": {key: {inst: dict(zip(("trades", "per_day", "mean_r", "se", "design_r", "earlier_r",
                                           "full_stop_share", "max_drawdown_r", "worst_day_r", "worst_streak",
                                           "losing_share"),
                                          row, strict=True)) for inst, row in rows.items()}
                     for key, rows in PROFILE_RECORD.items()},
        "bold_as_planned": {inst: dict(zip(("trades", "per_day", "mean_r", "se", "worst_day_r", "max_drawdown_r"),
                                           row, strict=True)) for inst, row in BOLD_AS_PLANNED.items()},
        "factor_tests": [{"key": key, "design": [row[0], row[1]], "earlier": [row[2], row[3]],
                          "pooled": [row[4], row[5]]} for key, row in FACTOR_TESTS.items()],
        "factor_z_select": PROFILE_Z_SELECT,
    }
