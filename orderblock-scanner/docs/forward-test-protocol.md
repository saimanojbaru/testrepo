# Forward-test protocol

**Registered 13 December 2026** (obscan 0.7.0), before any live grade-A trade was recorded. **Amended the same
day** (amendment 1, obscan 0.8.0; see below), also before any forward trade: 13 December 2026 was a Sunday, and no
session has traded since the registration. The numbers below are constants in
[`obscan/protocol.py`](../obscan/protocol.py). Changing them after seeing live results would turn the test into a
search, so a change means a new test with a new registration date, not an edit to this one.

This is the only check in the project on trades that had not happened when the rules were fixed. Every other
number, held-out stocks and earlier years included, is history that existed when the rules were written.

## Why a forward test, and why on paper

The backtest (README, *Re-measured for 0.8.0*) found a small edge before costs in grade-A plans only:
**+0.146R ± 0.027** a trade on 2,857 alerts from stocks and years the rules were not designed on (errors
clustered by trading day and by stock); on the held-out stocks in the design year, the sample closest to today,
**+0.121R ± 0.040**. After costs at each alert's own stop it is negative in every instrument: futures −0.25R (a
one-bp spread plus a tick a fill), cash −0.20R, and an ATM option replayed along the real price paths −0.01R to
−0.22R when the spread is 1–2% of the premium (between +0.05R and −0.04R at a tight 0.5%, which is zero within
the noise). The option figures rest on an assumed volatility and spread: there are no historical option quotes. One
point of implied volatility moves an option trade by about 0.66R (median; quartiles 0.39–1.08R), more than four
times the edge.

So the question the forward test answers is narrow: **does real trading, at real quotes, do better than that
estimate?** It is built to catch a clear loser early. It cannot confirm an edge as small as the backtest's in any
reasonable time, and if the option estimate is right its most likely verdict is *inconclusive* (see *Operating
characteristics*). That is why the recommendation is to **run it on paper**: let the app journal every alert with
live quotes, and do not put money on the alerts while it runs.

## Hypothesis

* **H1**: grade-A plan alerts, taken the way the app shows them in the instrument you trade, make money after
  real costs (mean R > 0).
* **H0**: they do not (mean R ≤ 0).

## What counts

* **Unit**: one grade-A plan alert, the first touch of the card's entry zone, as journalled (`kind: "alert"`).
* **Exit**: the plan's stop, the fixed **2R** target the backtest measured, or the time limit (the lesser of 120
  minutes and 15:25). The card's structural level is context only (amendment 1).
* **Result**, in R, for the instrument set in *Settings → How you trade the setups*:
  * **options** (the default): the `option_outcome` row. Bought at the ask read moments after the alert
    (`option_entry`), sold at the bid when the stock hit its stop or target or the plan timed out, less brokerage,
    STT, exchange fees, GST and stamp duty, divided by the option risk the card showed (ask to the premium at the
    stop's bid, plus charges);
  * **futures** or **cash**: the stock's R (`outcome` row) less the round-trip cost in basis points divided by the
    stop distance in basis points (`obscan/costs.py`, at your position size). Futures also pay **one tick a fill**
    beyond the quoted spread (amendment 1). A future is judged on the stock's price path: the assumption is that it
    moves with the stock for the minutes a trade lasts (the basis holds). Slippage beyond the spread and the tick
    is not modelled in any instrument.
* **Included**: real feeds only (rows from the simulator, a replay or practice option quotes carry
  `practice: true` and are left out); alerts on or after 13 December 2026 (IST); closed trades only.
* **Order**: trades in the order their alerts fired. Each alert counts once.
* **Instrument**: choose it before you start. Switching it re-scores the whole test with the other instrument's
  rows, which is a second test, not a continuation: note the date if you do.
* **Rules**: every session row in the journal carries the configuration hash and the index-weights version. If the
  rules that make an alert change (zones, grade, plan, costs), the test ends and a new one starts with a new
  registration; the hash lets anyone check which rows belong to which rules.

**Missing option quotes** (amendment 1). With options, a trade counts only if its alert carried a priced contract
and both quotes came back. The app prices the plans nearest their entry zones every 30 seconds (at most eight
stocks at a time), and an alert carries a price only if it is under two minutes old; if the quote at the alert or
at the exit fails, the `option_outcome` row is written without a result. If quotes go missing more often in fast
markets, the priced trades lean toward calm conditions. So:

* when more than **25%** of the grade-A trades up to a look have no option result, that look **cannot stop for
  success**, and the last look is **inconclusive whatever the mean**. Futility can still stop the test: stopping a
  loser early is never the costly mistake;
* the status always reports the **stock R of every grade-A trade** (intent to treat, before costs) and of the trades
  without a quote, so a gap between priced and unpriced trades shows.

## When it is judged

At **75, 150, 225 and 300** trades, never in between. At each look, with the mean and a standard error clustered by
**trading day and by stock** (amendment 1; Cameron, Gelbach and Miller: the day and stock variances less the
day-and-stock variance, never below either one alone) over the trades so far:

| Look | Trades | Stop for futility if | Stop for success if |
|---|---|---|---|
| 1 | 75 | mean + 2.33 × SE < 0 | mean − 3.29 × SE > 0 |
| 2 | 150 | mean + 2.33 × SE < 0 | mean − 3.29 × SE > 0 |
| 3 | 225 | mean + 2.33 × SE < 0 | mean − 3.29 × SE > 0 |
| 4 | 300 | mean + 1.96 × SE < 0 | mean − 1.96 × SE > 0 |

At 300 trades with neither: **inconclusive**, which for a strategy this marginal means *not proven*. The early
success bar is deliberately high (a Haybittle-Peto style bound) so that peeking three times barely inflates the
chance of a false success; the futility bound is looser because stopping a loser early costs nothing.

**Described, never tested** (amendment 1): results by alert time (13:00–14:00, 14:00–15:00, after 15:00) and, for
options, by implied volatility at the alert (under 15%, 15–20%, 20–25%, 25–30%, 30% and up). They are there to
read live results against the replay's volatility grid, which was an assumption; no verdict is drawn from a
subgroup.

## What each verdict means

* **Futility**: even an optimistic bound is below zero. Stop taking these alerts in this instrument with these
  costs. Do not retune the rules on the same trades and restart under a new name: that is the search this protocol
  exists to prevent.
* **Success**: the lower bound is above zero. The edge is real at that size but still small. Only about a quarter
  of grade-A trades (26%) reached the 2R target in the backtest, so size positions to survive long losing runs.
* **Inconclusive**: the edge, if there is one, is too small to rely on, or too many option quotes were missing to
  judge it. Either way: do not trade it with money.

## Operating characteristics

2,000 runs per row: whole trading days of the 2,857 backtest grade-A trades drawn at random (keeping each day's
trades together, so the clustering is realistic), shifted to each true mean, and judged with the rules above,
two-way errors included.

**Stock R** (SD 1.25R a trade):

| True mean per trade | Futility | Success | Inconclusive | Average trades used |
|---|---|---|---|---|
| −0.30R | 96% | 0% | 4% | 167 |
| −0.15R | 47% | 0% | 53% | 256 |
| 0.00R | 5% | 2% | 94% | 294 |
| +0.06R | 1% | 10% | 90% | 298 |
| +0.12R | 0% | 28% | 72% | 296 |
| +0.25R | 0% | 86% | 14% | 267 |

**Futures** after costs and a tick a fill (the estimate is −0.246R): futility 71% at −0.25R, 15% at −0.10R and 6%
at −0.05R; success 28% at +0.12R.

**Options**, drawn like the replay (IV 25%, spread 1%, implied volatility moving at random by one point over a
trade: SD 1.36R a trade), at the replay's range of estimates:

| True mean per trade | Futility | Success | Inconclusive | Average trades used |
|---|---|---|---|---|
| −0.22R | 73% | 0% | 27% | 207 |
| −0.11R | 36% | 0% | 64% | 264 |
| −0.06R | 18% | 0% | 81% | 280 |
| −0.01R | 7% | 1% | 92% | 293 |
| 0.00R | 6% | 1% | 92% | 292 |
| +0.06R | 2% | 7% | 91% | 297 |
| +0.12R | 0% | 21% | 79% | 298 |

**What to expect.** If the option replay is right (−0.01R to −0.11R a trade), the test most likely ends
**inconclusive** (64–92% of runs); it reaches futility only 7–36% of the time and almost never succeeds. Its most
likely verdict will not settle the question in either direction. That, and not only the size of the edge, is why
the advice is to run it on paper.

For scale: telling +0.12R from zero with 80% power at a two-sided 5% level takes **853 trades**; +0.20R takes 307;
+0.05R takes 4,916. There are 0.052 grade-A alerts per stock per trading day, about 2.4 a day on a 47-stock watch
list, so 75 trades take roughly 31 trading days and 300 about 123 (six months).

## Amendment 1 (13 December 2026, obscan 0.8.0)

Made after the third-pass audit and before any forward trade (the registration and the amendment fall on the
same Sunday; the last session before them was Friday 11 December):

1. Standard errors clustered by trading day **and by stock** (was: by day), so one stock's lucky run cannot carry
   the verdict.
2. With options, more than 25% of grade-A trades without an option result blocks success and makes the last look
   inconclusive; the stock R of all grade-A trades is reported alongside (intent to treat).
3. Futures pay a tick a fill, and the basis assumption is stated.
4. Every plan exits at the fixed 2R target the backtest measured (was: the card's structural target when it had
   one; on the same alerts the two did not differ, +0.011R ± 0.024).
5. Results by alert time and by implied volatility are reported as description only.

Nothing in the stopping rules (looks, bounds, the unit, the instrument) changed.

## Amendment 2 (13 December 2026, obscan 0.9.0)

Made after the fourth-pass audit (F-80), again before any forward trade: a plan closed at 15:25 only when its own
stock's bar ending then arrived, so a stock that went quiet or was halted in its last minutes kept the plan, and
an option leg on it, open into the 15:30 close, where a stock option in the money settles by delivery. Now a plan
still open when any later minute closes is closed **by the clock** at its deadline (15:25, or two hours after the
alert if earlier) at the stock's last price, and the option leg is sold at the bid read then. When the bar does
arrive nothing changes. The rule (exit at 2R, the stop, two hours or 15:25) is the same; only the case of a
missing bar is new. Nothing in the stopping rules changed.

## Where to see it

`/record` in Telegram, `obscan record`, `GET /api/record` (`protocol`) and the *Forward test* bar in the Alerts
panel show the trades counted, the next look, the verdict and, for options, how many trades had no option result,
the intent-to-treat stock R and the descriptive subgroups. The journal holds every row the verdict is computed
from: `~/.obscan/journal/*.jsonl` on a desktop, the app's private storage on the phone.

## Reproducing the evidence

Every number in `obscan/evidence.py`, the README's *Re-measured for 0.8.0* and this document comes from one script,
[`scripts/evidence_v08.py`](../scripts/evidence_v08.py), run on the exports below. Rerunning it on the same inputs
printed the same numbers to the last digit (checked on 13 December 2026). The 0.7.0 figures (errors by day only,
futures without the tick) came from `scripts/evidence_v07.py` at commit 1780b7b.

**Code and runtime**: obscan 0.8.0 (the commit that amends this file), Python 3.13; the test suite also passes on
Python 3.11. The script imports the `obscan` package of its own checkout.

**Data**: NSE one-minute bars (09:15-15:29 IST) from Upstox's public historical-candle API, fetched with
`obscan fetch`:

| Sample | Stocks | Period | Out of sample in |
|---|---|---|---|
| `ho` | the 102 held-out stocks | 1 Dec 2025 - 11 Dec 2026 | stocks |
| `oh` | the same 102 | 2 Dec 2024 - 28 Nov 2025 | stocks and time |
| `od` | the 16 design stocks | 2 Dec 2024 - 28 Nov 2025 | time |

* **Design stocks (16)**: AXISBANK BAJFINANCE BHARTIARTL HDFCBANK HINDUNILVR ICICIBANK INFY ITC KOTAKBANK LT MARUTI
  RELIANCE SBIN SUNPHARMA TATASTEEL TCS. The grade was designed on these, 1 Dec 2025 - 11 Dec 2026.
* **Held-out stocks (102)**: ABB ADANIENSOL ADANIENT ADANIGREEN ADANIPORTS ANGELONE APOLLOHOSP ASHOKLEY ASIANPAINT
  AUBANK AUROPHARMA BAJAJ-AUTO BAJAJFINSV BANDHANBNK BANKBARODA BEL BHARATFORG BPCL BSE CANBK CDSL CHOLAFIN CIPLA
  COALINDIA COFORGE CONCOR CUMMINSIND DIXON DLF DRREDDY EICHERMOT ETERNAL FEDERALBNK GODREJPROP GRASIM HAL HCLTECH
  HDFCAMC HDFCLIFE HEROMOTOCO HINDALCO HINDPETRO ICICIGI IDEA IDFCFIRSTB INDHOTEL INDIANB INDIGO INDUSINDBK IRCTC
  JIOFIN JSWSTEEL JUBLFOOD KPITTECH LICHSGFIN LICI LODHA LUPIN M&M MANKIND MAXHEALTH MCX MPHASIS MUTHOOTFIN NAUKRI
  NESTLEIND NTPC OBEROIRLTY ONGC PAYTM PERSISTENT PFC PHOENIXLTD PIIND PNB POLYCAB POWERGRID PRESTIGE RBLBANK RECLTD
  SBICARD SBILIFE SHRIRAMFIN SIEMENS SOLARINDS SRF SUPREMEIND TATACONSUM TATAPOWER TECHM TITAN TMCV TMPV TORNTPOWER
  TRENT TVSMOTOR ULTRACEMCO UNIONBANK VEDL VOLTAS WIPRO YESBANK.
* **Indices**: NIFTY 50 one-minute bars for both years (day-range regimes); all six indices for 1 Dec 2025 -
  11 Dec 2026 (lead-lag).
* **Instrument master**: Upstox's `NSE.json.gz` as of December 2026, for option lot sizes and to check the futures
  tick bands.

**Steps**. Fetch the bars (stock lists comma-separated, as above):

```bash
obscan fetch --symbols <102 held-out stocks> --since 2025-12-01 --to 2026-12-11 --out ho
obscan fetch --symbols <102 held-out stocks> --since 2024-12-02 --to 2025-11-28 --out oh
obscan fetch --symbols <16 design stocks>    --since 2024-12-02 --to 2025-11-28 --out od
obscan fetch --symbols NIFTY --since 2024-12-02 --to 2025-11-28 --out nifty-earlier
obscan fetch --symbols NIFTY,BANKNIFTY,FINNIFTY,MIDCPNIFTY,SENSEX,BANKEX --since 2025-12-01 --to 2026-12-11 --out idx
```

Score every touch in each sample (`ho`, `oh`, `od`), three ways:

```bash
mkdir -p exports
for s in ho oh od; do
  obscan calibrate --dir $s --live               --json exports/${s}_live_fixed.json
  obscan calibrate --dir $s --live --target card --json exports/${s}_live_card.json
  obscan calibrate --dir $s --entry close        --json exports/${s}_study_close.json
done
```

Then compute everything from the nine exports:

```bash
python -I scripts/evidence_v08.py --exports exports --nifty nifty-earlier/NIFTY.csv --nifty idx/NIFTY.csv \
    --index-dir idx --instruments NSE.json.gz --out evidence.json > evidence.txt
```

**Randomness**: three fixed seeds. 11 for the replay with random IV changes, 7 for the protocol bootstrap (2,000
day-block runs per true mean), 13 for the simulated option results in the options table. Everything else is
deterministic.

**What the option replay assumes**: the ATM call (long) or put (short) of the nearest monthly expiry, priced with
Black-Scholes at a fixed implied volatility (20%, 25% or 30%) and a 6.5% rate along the stock's minute-by-minute
path; bought at mid plus half the spread, sold at mid minus half; the spread a fixed share of the ATM premium at the
alert (0.5%, 1% or 2%); FY2025-26 charges; lots from the instrument master. Each option trade exits where the stock
trade did, at the fixed 2R target. IV is held constant within a trade except in the rows that add random IV changes
(means −0.067R, −0.058R and −0.024R for a typical change of 0.5, 1 and 2 points). Real IV moves, and real spreads
widen in fast markets; neither is measured, which is why the grid is a sensitivity analysis and every option figure
in the app is labelled an estimate. On a monthly expiry day 34 of 129 grade-A trades were still open at the 15:25
square-off, 19 of them in the money: the replay sold them at the bid; a stock option held to the close settles by
physical delivery, which is not modelled.
