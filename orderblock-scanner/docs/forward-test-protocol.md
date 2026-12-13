# Forward-test protocol

**Registered 13 December 2026** (obscan 0.7.0), before any live grade-A trade was recorded. The numbers below are
constants in [`obscan/protocol.py`](../obscan/protocol.py). Changing them after seeing live results would turn the
test into a search, so a change means a new test with a new registration date, not an edit to this one.

## Why a forward test, and why on paper

The backtest (README, *Re-measured for 0.7.0*) found a small edge before costs in grade-A plans only:
**+0.146R ± 0.026** a trade on 2,857 alerts from stocks and years the rules were not designed on. After costs at
each alert's own stop it is negative in every instrument: futures −0.12R, cash −0.20R, and an ATM option replayed
along the real price paths −0.01R to −0.22R when the spread is 1–2% of the premium (between +0.05R and −0.04R at a
tight 0.5%, which is zero within the noise). One point of implied volatility moves an option trade by about 0.66R
(median; quartiles 0.39–1.08R), more than four times the edge.

So the question the forward test answers is narrow: **does real trading, at real quotes, do better than that
estimate?** It is built to catch a clear loser early. It cannot confirm an edge as small as the backtest's in any
reasonable time (see *Operating characteristics*). That is why the recommendation is to **run it on paper**: let
the app journal every alert with live quotes, and do not put money on the alerts while it runs.

## Hypothesis

* **H1**: grade-A plan alerts, taken the way the app shows them in the instrument you trade, make money after
  real costs (mean R > 0).
* **H0**: they do not (mean R ≤ 0).

## What counts

* **Unit**: one grade-A plan alert, the first touch of the card's entry zone, as journalled (`kind: "alert"`).
* **Result**, in R, for the instrument set in *Settings → How you trade the setups*:
  * **options** (the default): the `option_outcome` row. Bought at the ask read moments after the alert
    (`option_entry`), sold at the bid when the stock hit its stop or target or the plan timed out, less brokerage,
    STT, exchange fees, GST and stamp duty, divided by the option risk the card showed (ask to the premium at the
    stop's bid, plus charges);
  * **futures** or **cash**: the stock's R (`outcome` row) less the round-trip cost in basis points divided by the
    stop distance in basis points (`obscan/costs.py`, at your position size).
* **Included**: real feeds only (rows from the simulator, a replay or practice option quotes carry
  `practice: true` and are left out); alerts on or after 13 December 2026 (IST); closed trades only.
* **Order**: trades in the order their alerts fired. Each alert counts once.
* **Instrument**: choose it before you start. Switching it re-scores the whole test with the other instrument's
  rows, which is a second test, not a continuation: note the date if you do.
* **Rules**: every session row in the journal carries the configuration hash and the index-weights version. If the
  rules that make an alert change (zones, grade, plan, costs), the test ends and a new one starts with a new
  registration; the hash lets anyone check which rows belong to which rules.

Known gap: with options, a trade counts only if its alert carried a priced contract and both quotes came back.
The app prices the plans nearest their entry zones every 30 seconds (at most eight stocks at a time), and an alert
carries a price only if it is under two minutes old; if the quote at the alert or at the exit fails, the
`option_outcome` row is written without a result. Either way the trade is left out. If quotes go missing more often
in fast markets, the options test leans toward calm conditions, so the status says how many finished grade-A trades
had no option result. A large share missing is a reason to doubt the options verdict.

## When it is judged

At **75, 150, 225 and 300** trades, never in between. At each look, with the mean and a standard error clustered by
trading day over the trades so far:

| Look | Trades | Stop for futility if | Stop for success if |
|---|---|---|---|
| 1 | 75 | mean + 2.33 × SE < 0 | mean − 3.29 × SE > 0 |
| 2 | 150 | mean + 2.33 × SE < 0 | mean − 3.29 × SE > 0 |
| 3 | 225 | mean + 2.33 × SE < 0 | mean − 3.29 × SE > 0 |
| 4 | 300 | mean + 1.96 × SE < 0 | mean − 1.96 × SE > 0 |

At 300 trades with neither: **inconclusive**, which for a strategy this marginal means *not proven*. The early
success bar is deliberately high (a Haybittle-Peto style bound) so that peeking three times barely inflates the
chance of a false success; the futility bound is looser because stopping a loser early costs nothing.

## What each verdict means

* **Futility**: even an optimistic bound is below zero. Stop taking these alerts in this instrument with these
  costs. Do not retune the rules on the same trades and restart under a new name: that is the search this protocol
  exists to prevent.
* **Success**: the lower bound is above zero. The edge is real at that size but still small. Only 29% of grade-A
  trades reached the card's target in the backtest, so size positions to survive long losing runs.
* **Inconclusive**: the edge, if there is one, is too small to rely on.

## Operating characteristics

2,000 runs per row: whole trading days of the 2,857 backtest grade-A trades drawn at random (keeping each day's
trades together, so the clustering is realistic), shifted to each true mean, and judged with the rules above.

| True mean per trade | Futility | Success | Inconclusive | Average trades used |
|---|---|---|---|---|
| −0.30R | 97% | 0% | 3% | 156 |
| −0.15R | 52% | 0% | 48% | 246 |
| 0.00R | 6% | 3% | 91% | 291 |
| +0.06R | 2% | 12% | 86% | 294 |
| +0.12R | 1% | 33% | 67% | 291 |
| +0.25R | 0% | 88% | 12% | 251 |

These use the stock's R, whose standard deviation is 1.25R a trade. An option's R varies more: 1.36R when implied
volatility drifts at random by one point (standard deviation) over a trade, 1.79R at two points. So for options every
row above is a little less decisive.

For scale: telling +0.12R from zero with 80% power at a two-sided 5% level takes **853 trades**; +0.20R takes 307;
+0.05R takes 4,916. There are 0.052 grade-A alerts per stock per trading day, about 2.4 a day on a 47-stock watch
list, so 75 trades take roughly 31 trading days and 300 about 123 (six months).

## Where to see it

`/record` in Telegram, `obscan record`, `GET /api/record` (`protocol`) and the *Forward test* bar in the Alerts
panel show the trades counted, the next look, the verdict and, for options, how many trades had no option result.
The journal holds every row the verdict is computed from: `~/.obscan/journal/*.jsonl` on a desktop, the app's
private storage on the phone.

## Reproducing the evidence

Every number in `obscan/evidence.py`, the README's *Re-measured for 0.7.0* and this document comes from one script,
[`scripts/evidence_v07.py`](../scripts/evidence_v07.py), run on the exports below. Rerunning it on the same inputs
printed the same numbers to the last digit (checked on 13 December 2026).

**Code and runtime**: obscan 0.7.0 (the commit that adds this file), Python 3.13; the test suite also passes on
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
* **Instrument master**: Upstox's `NSE.json.gz` as of December 2026, for option lot sizes.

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
python -I scripts/evidence_v07.py --exports exports --nifty nifty-earlier/NIFTY.csv --nifty idx/NIFTY.csv \
    --index-dir idx --instruments NSE.json.gz --out evidence.json > evidence.txt
```

**Randomness**: two fixed seeds. 11 for the replay with random IV changes, 7 for the protocol bootstrap (2,000
day-block runs per true mean). Everything else is deterministic.

**What the option replay assumes**: the ATM call (long) or put (short) of the nearest monthly expiry, priced with
Black-Scholes at a fixed implied volatility (20%, 25% or 30%) and a 6.5% rate along the stock's minute-by-minute
path; bought at mid plus half the spread, sold at mid minus half; the spread a fixed share of the ATM premium at the
alert (0.5%, 1% or 2%); FY2025-26 charges; lots from the instrument master. Each option trade exits where the stock
trade did, with the fixed 2R target (on the same alerts the card's own target did no worse: +0.011R ±0.022). IV is
held constant within a trade except in the rows that add random IV changes. Real IV moves, and real spreads widen in
fast markets; neither is modelled, which is why every option figure in the app is labelled an estimate.
