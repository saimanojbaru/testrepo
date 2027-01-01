# obscan: live order blocks & liquidity for NSE F&O underlyings

> **What it is fit for.** Stock-zone context with a negative option expectancy, estimated from real price paths at
> an assumed volatility and spread. **Do not trade it with money:** use it on paper until the forward test decides.
> Grade-A setups made +0.15R a trade before costs on stocks and years the rules were not designed on; after costs
> no way of trading them is above zero beyond the margin of error (estimates: options −0.11 to −0.01R at a 1% spread
> of the premium, −0.04 to +0.05R at 0.5%; futures −0.25R; cash −0.20R). On an index nothing it detects is a tested
> signal, and over two years NIFTY moved less than its options priced (0.87 of the daily move India VIX implied).

A personal scanner in the spirit of order-block.com. It watches the F&O stocks and the six option
indices (NIFTY, SENSEX, BANKNIFTY, BANKEX, FINNIFTY, MIDCPNIFTY), finds
**order blocks** (supply/demand zones), **liquidity pools** (swing highs/lows, equal highs/lows,
previous-day and opening-range levels) and **liquidity sweeps**, and turns each stock into **one plan**:
which way, where to enter, where the stop and targets are, and a **grade** whose meaning was measured
on two years of real NSE data.

![obscan 0.9.0 on practice data: fitness banner, the Market | Flow switch, market screen, chart, and a grade-A card with the after-cost rows](docs/screenshot.png)

> The screenshots show **practice (simulated)** data. Nothing here is investment advice.

**Read this first** (numbers from *Re-measured for 0.8.0* below; all on stocks or years the rules were not
designed on, entry at the alert, standard errors clustered by trading day and by stock). Results on the stock are
measurements. Anything for an option, a future or a cash trade is an estimate: costs, fills and volatility are
assumed, not observed.

- **Before costs there is a small edge, and only in grade A:** +0.146R ± 0.027 a trade (2,857 alerts, three
  samples pooled). The pooled figure leans on the earlier year: the held-out stocks in the design year, the sample
  closest to today, made **+0.121R ± 0.040**; the same stocks a year earlier +0.172R ± 0.041. It also moves a lot
  from one half-year to the next (+0.25, +0.05, +0.11, +0.14R). Grades B and C made about +0.04R.
- **After costs it is gone.** Costs are a fixed number of basis points, so they weigh more the tighter the stop.
  The median grade-A stop is 23 bps; a round trip costs about 4.1 bps in futures (₹10 lakh) plus a tick a fill
  (median 1.4 bps), and 5.5 bps in cash (₹5 lakh). Every alert taken at its own stop: futures **−0.25R ± 0.04**,
  cash **−0.20R ± 0.03**, and worse at wider spreads (2 and 3 bps: futures −0.31 and −0.37R, cash −0.27 and
  −0.33R). Stops of 25 bps and wider only reach break-even, and none clears it beyond the margin of error.
- **In options the result is mostly a bet on volatility.** Buying the ATM option on every grade-A alert, replayed
  along the real price paths at an assumed volatility and spread (there are no historical intraday option quotes), came out
  between +0.05R ± 0.03 (IV 20%, spread 0.5% of the premium) and −0.22R (IV 30%, spread 2%); at a 1% spread,
  −0.01 to −0.11R. With volatility moving at random between entry and exit the mean stays at or below zero
  (−0.02 to −0.07R). One point of implied volatility moves a trade by about **0.66R** (median), four times the edge.
- **The forward test is the only truly forward check, and it cannot prove an edge this small.** Telling +0.12R
  from zero takes about 850 trades: some 330 trading days on 50 stocks. The registered test
  ([docs/forward-test-protocol.md](docs/forward-test-protocol.md)) stops early for a clear loser. If the option
  replay is right (−0.01 to −0.11R), it most likely ends *inconclusive* (64-92% of runs) and reaches futility in
  only 7-36%. **Run it on paper.**

The app says all of this where you decide: a banner on the first screen, the after-cost estimate on every setup
and card, the evidence behind it one tap away, and the forward test's progress next to the alert list.

## What is wrong with it (0.9.1, tested on a live session)

On 14 Dec 2026 the app ran on the real session (*Live session* below) and every feature that had not been tested
was tested (*Every other alert, tested*; *Flow*; *Option levels, tested*). Ranked by what each costs you:

| # | Drawback | Status |
|---|---|---|
| 1 | **No tested edge for buying index options**, the use it was built for. Nothing it detects on an index moved the index by more than about 1.5 bp in the next 30 minutes (sweeps, breakouts, changes of character; zone trades did 0.06R worse than random; breadth, concentration and the *active* flag had no direction). And buying options started behind: over two years NIFTY moved 0.87 (± 0.03) of the daily move India VIX priced, and its at-the-money straddles, bought at a close and held to expiry, paid back 0.93 (± 0.05) of their price before charges (NSE's end-of-day prices, 505 closes) | A finding, not a bug: no code fixes it. Said on the first screen, in `/start` and in each alert's reason |
| 2 | **The default notifications were noise.** At this morning's open 0.9.0 buzzed 10 times by 09:30, all index sweeps (the six indices at 09:20, then four again from the 15m chart), and used up the hourly cap; a grade-A alert in that hour would have been held back. Over the backtest year: a median 29 such alerts a day | **Fixed**: tiers follow the tests; a sweep is one event across timeframes (same extreme); the six indices count as one move. The same morning: no buzz (no grade-A setup yet) |
| 3 | **"Reversal watch" was wrong on stocks.** After a major sweep a stock more often kept going (−2.0 and −1.0 bp in the next 30 minutes, two years) | **Fixed**: the alert says what happened, is not coloured as a call, and is *low* |
| 4 | **Heavy minutes were mostly the opening auction.** 36% of stock-days were "heavy" at 09:15; this morning 36 of 47 stocks had a heavy minute by 09:56 | **Fixed**: each of the first five minutes is measured against the same minute on past days (4%, like later minutes); this morning 21 of 47 |
| 5 | **The forward test cannot finish soon.** Telling +0.12R from zero takes about 850 grade-A trades: roughly a year of every session, and on option results the registered rules most likely end *inconclusive* | Not fixable by code; the app shows the progress |
| 6 | **Never run on a real broker connection.** The Kite and Upstox streams, logins and option quotes follow the brokers' documentation and are tested against recorded message shapes, but no session has run on a real account (no credentials here); today ran on Upstox's public candles | Your first morning is the real integration test: watch the health panel; nothing it shows is a trade |
| 7 | **No option data without a broker login.** Today the option card, the chain levels and the option items of the risk strip were empty | Log in; NSE's end-of-day files are used for the tests, not for live levels |
| 8 | **The phone can still stop it.** The engine runs in a foreground service with a partial wake lock and asks to be exempt from battery optimisation, but it has not run a full session on a real phone, and many Android skins sold in India (MIUI/HyperOS, ColorOS, Funtouch OS, One UI) stop background apps unless *autostart* is allowed and battery is set to *no restrictions* | Set both (see *Android app*), and keep the Telegram bot as a second channel |
| 9 | **A broker login every morning.** Access tokens expire daily; without a fresh login there is no data | Not fixable by the app: the brokers require it |
| 10 | **Live minutes are built from quote snapshots; the tests used exchange candles.** A snapshot can miss the extreme trade of a minute, so live zones and sweeps can differ a little from the tested ones | Unmeasured: there is no tick history to compare with |
| 11 | **A late start loses the open.** The warm-up downloads about five sessions for every symbol; today 103 instruments took 38 to 70 s on a fast link | Start the app before 09:10 |
| 12 | **Two different day changes on the phone** (found in 0.10.1 against NSE's record). Tiles measured from the last 1-minute close, the drivers card from the exchange's previous close: on 14 Dec at 15:29 NIFTY read −0.22% on its tile and −35.95 points (−0.14%) on the drivers card; NSE's own change was +0.04% | **Fixed in 0.10.1**: both use the exchange's figure |
| 13 | **For four months the backtest's last minute is not ordinary trading.** From August to 4 December 2026 Upstox's archive ends each stock's day on NSE's closing-auction print | Measured: without it the held-out grade A is +0.119R instead of +0.121R (*Checked against NSE's own record*) |
| 14 | **The phone buzzed for trades it had already priced as losing** (found in 0.10.2, replaying 23 Dec). The default level took every grade-A touch: the three in four whose own after-cost estimate was below zero, and touches after the 15:25 square-off. All four of 23 Dec's buzzes were one or the other | **Fixed in 0.10.2**: those are *medium* and *low*. About one grade-A buzz a day remains, at break-even after costs within the margin of error (*Why the grade-A alerts lost money*) |
| 15 | **The edge is in the first minute.** Entered one minute after the alert, grade A made +0.090R before costs instead of +0.146R; three minutes late, +0.060R. A buzz read and acted on by hand gives up much of it | Not fixable by a rule: act inside the Board's one-minute window, or not at all |
| 16 | **There are no safe bets in these alerts** (0.11.0). The Careful profile, critical plans only, two a day, the stop to the entry at +1R, made +0.10R ± 0.09 a trade after futures costs on the two held-out years: not told apart from zero, and it still lost 58% of its trades after costs; a third of all its trades lost the whole stop. Taking more plans for more risk means taking cost-negative ones (−0.22R a trade, worst day −39R) | A finding: shown in Settings, the evidence and `/profile`. The app's Bold never takes cost-negative plans (*Risk profiles*) |
| 17 | **No other factor beats the grade.** Fifteen were tested on two years (expiry days, gaps, volume, VIX, NIFTY's own move, crowding, turnover and more); none reached the bar, and news, the F&O ban list, macro days, global cues, flows and the order book are not measured at all | Every grade-A plan lists all 32 factors with its own values, what decides it, the tested context and what to check yourself |

What did hold up: grade-A stock zones before costs (+0.146R ± 0.027, still negative after costs); index drivers (the
members' points add up to the index's move: this morning −32.1 against −32.4 for NIFTY); and relative volume, which
says how far a stock is likely to move in the next half hour, though not which way (*Flow*).

## Live session, 14 Dec 2026

The app ran on the day's real minutes as a phone would have from 09:15: the previous five sessions as warm-up, then
every closed minute through the runtime (alerts, plans, tiers, routing, the tracker, the Flow book). The data came
from Upstox's public candle endpoints with the app's own REST code, so minutes are exchange candles rather than
quote snapshots, and there were no option quotes (no login). The harness is `scripts/live_day.py`.

By 09:56: 755 alerts on 53 symbols, the same 755 under 0.9.0 and 0.9.1 (the detection did not change).

| | 0.9.0 | 0.9.1 |
|---|---|---|
| Phone buzzes at the default level | **10**: NIFTY, SENSEX, BANKNIFTY, BANKEX, FINNIFTY and MIDCPNIFTY swept their previous-day or equal highs at 09:20 (*bearish reversal watch*), then BANKEX, BANKNIFTY, FINNIFTY and MIDCPNIFTY again at 09:30 from the 15m chart at the same extremes | **0** (no grade-A setup by 09:56; everything else is *low*) |
| Held back by the hourly cap | 12 | 0 |
| Stocks with a heavy minute | 36 of 47 | 21 of 47 |

What the 09:20 sweeps did next: 30 minutes later five of the six indices were lower, NIFTY by 1.7 bp (about
4 points, roughly 2 points on an at-the-money option before charges and decay), MIDCPNIFTY by 34 bp; FINNIFTY rose
15 bp. One morning that went the alert's way does not outweigh 256 days in which the same alert averaged −0.9 bp.
NIFTY was −32.4 points at 09:56; its members added up to −32.1, the five largest contributors −36.6 (Bharti Airtel,
SBI, Titan and ITC down, Sun Pharma up) against +4.5 for the rest; India VIX 14.99, the 61st percentile (*normal*).
Three plans had resolved (two grade-C wins, one grade-B loss), none of them grade A.

**The whole session**, graded after the close: all 375 minutes through the same harness, under 0.10.0 (0.9.1's
rules: it adds two tabs and changes none) and under 0.9.0 on the same minutes.

| Whole session | 0.9.0 | 0.10.0 |
|---|---|---|
| Alerts | 2,860 | 2,860, the same |
| Phone buzzes at the default level | **19**: 17 index sweeps (six at 09:20, four at 09:30, seven from 10:30 to 15:25) and the two grade-A plans | **2**: the two grade-A plans |
| Held back by the hourly cap | 13, all between 09:30 and 10:05 | 0 |
| Stocks with a heavy minute | 46 of 47 (1,162 heavy minutes) | 46 of 47 (1,122) |

Every plan, in stock R before costs (there were no option quotes):

| Plans | Count | Won (2R) | Stopped | By the clock | Mean R | Total R |
|---|---|---|---|---|---|---|
| Grade A, first touches | 2 | 0 | 2 | 0 | −1.00 | −2.00 |
| Grade B, first touches | 6 | 3 | 2 | 1 | +0.94 | +5.63 |
| Grade C, all of them retests | 56 | 14 | 25 | 17 | +0.05 | +2.79 |
| All | 64 | 17 | 29 | 18 | +0.10 | +6.42 |

- **Both buzzes lost.** VEDL (bullish, 13:57) went 1.41R its way, then hit the stop 11 minutes after the touch;
  TATAPOWER (bearish, 14:06) got to 0.84R and was stopped after 62 minutes. In the backtest 26% of grade-A trades
  reached 2R, so two without a win is the ordinary two-trade day (0.74² = 55% if the two are independent), not a
  verdict. Nor does this replay count toward the forward test, which counts only alerts the app journalled live on
  a real feed.
- **64 plans came from 21 zones on 15 stocks.** Every touch of a zone makes a plan: one ADANIPORTS zone made
  eight, POWERGRID's and HAL's six each. Only 8 were first touches; the other 56 were retests, which are never
  graded above C because the calibration measured first touches only. One day of this orders nothing.
- **The index sweeps followed the morning, not the sweep.** 25 major index sweeps had 30 minutes of session left:

  | Major index sweeps, next 30 minutes | Sweeps | Went its way | Mean, its way |
  |---|---|---|---|
  | 09:20-09:30, bearish | 12 | 10 | +8.7 bp |
  | 09:40-10:05, bullish | 8 | 1 | −5.7 bp |
  | 10:30-14:45, four bullish, one bearish | 5 | 1 | −3.7 bp |
  | The day | 25 | 12 | +1.6 bp (median −2.2) |

  The indices drifted lower until noon (NIFTY 25,977 at 09:16, 25,857 at 12:00), so the bearish sweeps went their
  way and the bullish ones did not. They fired in ten distinct minutes and the six indices move together, so these
  are a few readings of one market, not 25 tests; 256 days put the same alert at −0.9 bp. The 15 that 0.9.0 buzzed
  for with 30 minutes left made +4.6 bp on average, all of it at 09:20 and 09:30.
- **Heavy minutes stop picking stocks out by the close.** A heavy minute trades five times the usual volume for its
  slot, 4 to 7% of minutes on past data, so by 15:30 a stock has about two dozen (1,122 across 47 stocks, 6.4% of
  minutes). The morning's 36 against 21 was the opening-minute rule at work; by the close the two versions differ
  by 40 heavy minutes. Read the count as a rate, and the net value traded in heavy minutes as the content.
- **The index drivers held.** NIFTY closed −56.1 points and its members added up to −55.6; SENSEX −224.7 (members
  −229.8), BANKNIFTY −358.0 (−360.1), MIDCPNIFTY −98.5 (−99.6). BANKEX (−389.2 against −423.1) and FINNIFTY (−8.4
  against −11.6) fit least well. India VIX 14.95, the 60th percentile (*normal*). These changes run from the last
  trade of 11 Dec to the last trade of 14 Dec, the only frame a replay has. NSE's own changes, official close to
  official close, were NIFTY +9.7, BANKNIFTY −161.25, FINNIFTY +57.7 and MIDCPNIFTY −58.1 (*Checked against NSE's
  own record*, below).
- **A touch after 15:25 became a 0R trade.** BPCL touched its zone on the last minute; the tracker opened the plan
  and closed it at its 15:25 deadline, five minutes before the touch, at 0R. The backtest scores such touches at 0R
  too, so the two agree, but nobody can take that trade. It was grade C; a grade-A touch after 15:25 would enter
  the forward test the same way. Leaving those out is a protocol amendment, to be decided before the first look and
  without looking at results, so nothing was changed.

## Checked against NSE's own record (0.10.1)

Claude has two NSE connectors: an end-of-day one (NSE's bhavcopy: daily open, high, low, close and volume for every
listed stock and index since December 2021, and corporate actions) and a live one (index and stock quotes that NSE
publishes every one to five minutes). They answer Claude, in a chat or a Claude Code session. **The phone and the
Telegram bot cannot call them**, and neither carries what the app runs on: no 1-minute candles, no ticks, no order
book, no option quotes. So they cannot feed an alert, a grade or the forward test; those still need the phone logged
in to Kite or Upstox from 09:15. What they are good for is checking the app's data against the exchange's own record,
and finding the corporate actions the calendar needs.

**How to use it.** Ask Claude to fetch with the connectors and save each answer as it came (for example: *NSE's bulk
quotes for the watch list and the Nifty 50 index snapshot for 22 Dec, each saved as JSON*), then:

```bash
python -I scripts/nse_check.py fetch 2026-12-22 minutes.json    # that session's 1-minute candles (Upstox, no login)
python -I scripts/nse_check.py candles minutes.json quotes.json nifty.json
python -I scripts/nse_check.py actions vedl.json angelone.json --from 2026-12-01    # lines for the calendar
```

`candles` also reads a replay's `today.json` and `past_*.json` (`scripts/live_day.py`), and fails only when an open,
high or low disagrees for no known reason.

| Check | Result |
|---|---|
| 22 Dec 2026: 47 stocks and five NSE indices, Upstox's 1-minute candles against NSE's end of day | Opens and lows exact on all 52. Highs exact on 48; on the other four (SBIN, JSWSTEEL, ONGC, ULTRACEMCO) NSE's high is its official close, above every 1-minute trade |
| 14 Dec 2026, the replay's minutes | NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY and India VIX exact on open, high and low |
| Last 1-minute close against NSE's official close | 22 Dec: median −14.1 bp, from −53.5 to +33.2 bp. 14 Dec: NIFTY's official close was 45.65 points above its last trade |
| 1-minute volume against NSE's | 0.8 to 7.2% less (median 3.8%) |
| India VIX year, refreshed to 22 Dec 2026 (254 sessions from 12 Dec 2025) | The seven new closes and the first two equal NSE's; the 247 sessions shared with the old file did not change |

- **The official close is not the last trade.** NSE sets it after continuous trading ends (a closing auction), so it
  can lie outside the day's 1-minute range and appears in no 1-minute candle. Anything measured from the last candle,
  like a replay's or a backtest's previous close, is a little off the figure NSE publishes.
- **The phone showed two different day changes; fixed in 0.10.1.** The stock and index tiles and cards measured the
  change from the previous session's last 1-minute close; the drivers card from the exchange's previous close, which
  the feed sends with every tick. On 14 Dec at 15:29 NIFTY's tile read −0.22% (from 25,941.95, the last trade of
  11 Dec) while the drivers card counted −35.95 points (−0.14%, from NSE's close of 25,921.80); NSE's own change for
  the day, once it had set the close, was +9.7 points (+0.04%). Tiles and cards now use the exchange's figure
  whenever the feed sends one, as the broker apps do; replays and backtests have no ticks and keep the last 1-minute
  close. Nothing that makes, grades or ranks an alert reads it, and the configuration hash is unchanged.
- **Upstox's history is adjusted for splits and bonuses, not for demergers.** At the eight splits and bonuses in the
  backtest data (KOTAKBANK 5:1, ANGELONE 10:1, BAJFINANCE, HDFCBANK, NESTLEIND, BSE, WIPRO, TECHM) the overnight move
  was −0.5 to +2.4%. At the four demergers the full drop is there: TMPV −39.9% (14 Oct 2025), VEDL −62.6% (30 Apr
  2026), ITC −5.9% (6 Jan 2025), HINDUNILVR −1.7% (5 Dec 2025). The warm-up cuts a stock's history at an overnight
  jump of 20% or more and reports one from 8%; ITC's and HINDUNILVR's drops are below both, so only a calendar line
  cuts there (`actions` writes it).
- **No corporate action to enter now.** Asked on 23 Dec for ex-dates through June 2027, the connector lists no split,
  bonus or demerger for the 47 stocks after TECHM's bonus on 30 Nov 2026. Whether it lists an announced ex-date
  before the day is not known, so ask again each week. `actions` ignores the connector's adjustment factor: it reads
  1.0 for VEDL's demerger, and 0.2 for TVSMOTOR's "bonus" of August 2025, which was preference shares (the share
  price moved +0.6%).
- **Four months of the backtest end on an auction print.** In Upstox's archive from 3 Aug to 4 Dec 2026, the 15:29
  candle of nearly every stock is one flat print at NSE's official close (SBIN's carried 4.56 million shares on
  30 Nov and none on 1 Dec). Before August and from 7 Dec that minute is ordinary trading, as in the 14 and 22 Dec
  candles checked above. It is in 8,515 of the held-out year's stock-days (97% of those months) and in the design
  stocks' data of the same months; the earlier year's samples do not have it. Rerun without those candles, the
  held-out year's grade A went from **+0.121R ± 0.036 (1,433 trades) to +0.119R ± 0.037 (1,408)**: 40 grade-A
  touches existed only because of them (20 on the auction print itself, scored 0R because trades square off at
  15:25) and 15 appear only without them. By half-year grade A reads +0.111R and +0.131R (was +0.134R); against
  random entries at the same minute its second half fell from +0.155R ± 0.060 to +0.104R ± 0.065. Grade B went from
  +0.009 to +0.008R, grade C from +0.032 to +0.027R. The published figures stand within their errors; only the
  2R-target run was repeated.

## Why the grade-A alerts lost money (0.10.2)

On 23 Dec 2026 the phone did not run. The session was replayed after the close on real 1-minute candles (104 symbols,
375 minutes each, none missing) with 0.10.1, as a look-back: it is not part of the forward test.

| | 0.10.1 | 0.10.2 |
|---|---|---|
| Phone buzzes, trading options (a replay has no option quotes) | **4**: JSWSTEEL 14:26, HAL 14:52, ANGELONE 15:27, VEDL 15:30 | **2**: JSWSTEEL, HAL |
| The same, trading futures or cash | 4 | **0**: all four were below zero on the app's own after-cost estimate |

The four grade-A plans: **JSWSTEEL** bear, 13.7 bp stop, stopped out in 3 minutes (−1R; its estimate after futures costs
was −0.27R before it started); **HAL** bull, 21.3 bp stop, timed out at +0.49R (estimate −0.13R); **ANGELONE** at 15:27 and
**VEDL** at 15:30, after the 15:25 square-off: no trade was possible, 0R. Grade A made −0.51R before costs over the four.
Grade B made +3.5R over five plans and grade C +22.4R over 41: one day, against two years in which both made about
+0.04R before costs. No index sweep buzzed (all *low*); the 26 major ones went +11.8 bp their way over the next 30 minutes
(naive SE 3.1): one day, against the two-year test that found no edge.

**What was tested, on two years rather than the one day** (`scripts/factor_study.py`, grade A, R before costs / after a
5.5 bp round trip, errors clustered by day; the samples as in *Re-measured for 0.8.0*):

| Factor | Held-out stocks, design year | Same stocks, the year before | Verdict |
|---|---|---|---|
| Stop under 15 bp, against 50 bp and wider | +0.20 / −0.58, against +0.15 / +0.07 | +0.20 / −0.62, against +0.10 / +0.02 | The direction call is no worse with a tight stop; the costs are. Already in the app's estimate; now in the routing too |
| Alert at or after 15:25 | 82 alerts: 0R before costs, −0.35R after | 70: 0R, −0.36R | Cannot be traded. Now *low* |
| Entry one minute late (three samples pooled) | +0.146R → **+0.090R** (change −0.055 ± 0.009) | three minutes late: +0.060R | Real: the edge sits in the first minute. Not a rule: act inside the Board's one-minute window |
| NIFTY's last 15 minutes, with the plan against it | +0.19 against +0.08 | +0.27 against +0.10 | Same sign in all three samples, about 1.9 SE pooled: short of what six tests at once need. Even *with* lost after costs (−0.06R in both years) |
| NIFTY from the open, against → with (four bands) | +0.17, −0.10, +0.15, +0.17 | +0.09, −0.02, +0.18, +0.28 | No consistent order |
| Stop in 1-minute ranges (ATR 14): <1, 1-2, 2-3, 3+ | +0.40, +0.03, +0.07, +0.16 | +0.24, +0.20, +0.22, +0.08 | No consistent order; nothing beyond the stop's width in bp |

**What changed: the routing only.** A tier is not one of the rules that make an alert (zones, grade, plan, costs), so the
forward test registered on 13 Dec continues unchanged and still scores every grade-A alert.

1. A grade-A touch at or after the square-off (15:25; five minutes before a special session's own close) is **low**.
2. A grade-A touch whose after-cost estimate for your instrument is zero or less is **medium**, below the phone's default
   level. On the held-out stocks' two years these were 2,079 of 2,722 grade-A alerts with futures (2,003 with cash).
   They made +0.15R before costs like the others, and lost **0.30R ± 0.04** a trade after futures costs
   (cash 0.25R ± 0.04). The alert says so.
3. A grade-A plan's broken zone buzzes only if its touch did.

Replayed over the same two years at the default level: from 5.4 grade-A buzzes a day to about one, and from −0.24R a
buzz after futures costs to **+0.05R ± 0.05** (cash: −0.20R to +0.05R ± 0.05). That is break-even within the margin of
error, not a proven profit. With options the rule needs the contract's live quote (a broker login); without one the
option's costs are not priced and the touch stays *high*.

**What did not change, and why.** No grade or plan rule. Of the factors, one was already in the app (costs), one cannot
be a rule (a late entry), and the one with a consistent sign (NIFTY's last 15 minutes) is not strong enough after six
tests. A grade or plan change would end the forward test ("If the rules that make an alert change (zones, grade, plan,
costs), the test ends and a new one starts with a new registration") on evidence that does not meet its own bar. That
is your call, not the app's.

## Risk profiles: safe bets and high risk (0.11.0)

Three ways to trade the same grade-A plans, chosen in Settings (*How you trade the setups*) or with `/profile`. Their
rules were written down before any result was seen (one change after, labelled below) and replayed on the two held-out
years exactly as the app runs them (`scripts/profile_study.py`; the exports and 1-minute candles of *Why the grade-A
alerts lost money*; errors clustered by day and by stock).

**The finding first.** A profile changes how often you trade and how a bad day looks. It does not change the edge: after
costs no profile is told apart from zero, or from another. *Safe bets* in the sense of a high win rate do not exist in
these alerts: Careful still loses money on 58% of its trades after costs, about as often as Tested (54%, a gap well
inside the noise), and a third of all its trades lose the whole stop. A trade that reaches +1R and comes back closes at
the entry, and after costs that is a loss. What Careful makes smaller is the bad day, by its limits: worst day −2.2R
against Tested's −3.7R. Settings shows the chosen profile's record, how often it lost first, before you save it.
A *high-risk* set that takes more plans has to take the ones whose costs exceed their edge, and those lose: −0.22R a
trade after futures costs, worst day −39R.

| Profile | Takes | Exit | Daily limits |
|---|---|---|---|
| **Careful** (safe bets) | grade-A plans in the *critical* tier: the plan's own stop clears your costs with margin, before 15:00 | 2R; the stop moves to the entry from the minute after the trade is 1R up | 2 trades; no new trade once the day's closed trades are at −2R after costs |
| **Tested** (default) | *critical* and *high*: the 0.10.2 routing, unchanged | 2R, as registered | none |
| **Bold** (high risk) | *critical* and *high* | 3R | 6 trades; −3R |

Measured on the two held-out years (the held-out stocks in the design year and the same stocks the year before),
futures costs, each profile's own exit and limits:

| Profile | Trades a day | After costs, a trade | Design year / year before | Lost money after costs | Lost the whole stop | Reached the target | Worst day | Worst run | Losing streak |
|---|---|---|---|---|---|---|---|---|---|
| Careful | 0.4 | **+0.10R ± 0.09** | +0.11 / +0.10 | 58% | 33% | 17% | −2.2R | −12.9R | 13 |
| Tested | 1.0 | **+0.05R ± 0.05** | +0.07 / +0.04 | 54% | 35% | 17% | −3.7R | −13.8R | 8 |
| Bold | 0.9 | **+0.06R ± 0.06** | +0.12 / +0.00 | 56% | 37% | 8% | −3.7R | −17.5R | 8 |
| Bold as first written (also the *medium* tier) | 3.9 | **−0.22R ± 0.05** | −0.26 / −0.17 | 63% | 54% | 17% | −39.4R | −456R | 20 |

With cash costs: Careful +0.02R ± 0.07, Tested +0.05R ± 0.05, Bold +0.05R ± 0.05, Bold as first written −0.17R ± 0.04.
Options cannot be replayed this way (no historical option quotes); the app shows the futures figures for them, labelled.
At ₹1,000 risked a trade (*Risk per trade* in Settings), Careful's worst day was about −₹2,200 and its worst run
−₹12,900; Bold's −₹3,700 and −₹17,500. No profile takes grade B or C: before the square-off grade B made +0.05R ± 0.02
before costs and −0.20R after futures costs (4,293 plans).

**Exits, every grade-A plan, before costs** (paired: the same alerts, each exit against 2R):

| Exit | Design year | Year before | Against 2R: design year / year before | Losing trades |
|---|---|---|---|---|
| 1R | +0.091 | +0.141 | −0.030 ± 0.023 / −0.030 ± 0.027 | 42% / 40% |
| 1.5R | +0.103 | +0.143 | −0.018 ± 0.016 / −0.029 ± 0.018 | 49% / 48% |
| **2R (registered)** | +0.121 | +0.172 | | 53% / 51% |
| 3R | +0.142 | +0.206 | +0.021 ± 0.018 / +0.035 ± 0.019 | 56% / 54% |
| 2R, stop to entry at +1R | +0.095 | +0.131 | −0.026 ± 0.016 / −0.040 ± 0.018 | 42% / 40% |

A nearer target or a stop moved to the entry wins more often and makes less; 3R is ahead of 2R by about one standard
error in each year, short of a finding. The rule fixed in advance: on the profile's own alerts, an exit passes if it is
no worse than −0.03R (the app's margin) against 2R in both years; Careful then takes the passing exit with the fewest
losing trades, Bold the one with the largest target. For Careful that was the stop moved to the entry (+0.005 ± 0.042,
+0.023 ± 0.033 against 2R); for Bold, 3R (+0.050 ± 0.022, −0.006 ± 0.036). Neither is better than 2R beyond the
errors: they shape the trade, not the result.

**Every factor, tested.** Fifteen candidates were written down before the replay, each compared as grade-A plans with
it against without it, before costs. To count, one had to reach |z| 2.935 in the design year (5% across fifteen tests)
and z 1.645 or more the same way the year before:

| Factor | Design year | Year before | Both years |
|---|---|---|---|
| Supply (short) plan, against demand | −0.01R (z −0.1) | −0.11R (z −1.2) | −0.06R (z −1.0) |
| All three core checks, not two | −0.06R (z −0.9) | −0.05R (z −0.7) | −0.06R (z −1.1) |
| NIFTY weekly expiry day | +0.10R (z +1.1) | +0.11R (z +1.2) | +0.10R (z +1.7) |
| Monthly expiry day (stock options) | −0.07R (z −0.3) | +0.14R (z +0.9) | +0.04R (z +0.3) |
| Gap of 50 bp or more at the open | +0.05R (z +0.7) | −0.03R (z −0.5) | +0.01R (z +0.1) |
| Against the stock's move since the open by 1%+ | −0.15R (z −0.9) | +0.16R (z +0.8) | −0.03R (z −0.2) |
| Volume 1.5x usual for the time of day | +0.03R (z +0.4) | +0.01R (z +0.1) | +0.02R (z +0.3) |
| NIFTY's range so far under 0.5% | −0.09R (z −0.9) | +0.00R (z +0.0) | −0.05R (z −0.7) |
| India VIX in the top third of its year | −0.02R (z −0.3) | +0.07R (z +0.7) | +0.00R (z +0.0) |
| At the day's extreme (13 alerts) | +0.60R (z +1.3) | −0.31R (z −0.5) | +0.31R (z +0.7) |
| Yesterday's range 1.5x its 20-day median | −0.05R (z −0.6) | −0.08R (z −0.8) | −0.07R (z −1.1) |
| Turnover above its sample's median (₹223 cr a day) | +0.03R (z +0.4) | +0.12R (z +1.6) | +0.07R (z +1.3) |
| A stock at 5%+ of an index | +0.07R (z +0.4) | −0.09R (z −0.7) | −0.01R (z −0.1) |
| Two or more other grade-A plans in the last 15 minutes | −0.10R (z −1.1) | −0.11R (z −1.1) | −0.11R (z −1.6) |
| NIFTY's last 15 minutes with the plan by 5 bp+ | +0.09R (z +1.0) | +0.12R (z +1.2) | +0.10R (z +1.5) |

None reached the bar, so none is used. The four strongest over both years (pooled |z| 1.3 or more, the same sign each
year: NIFTY's weekly expiry day, a crowded quarter-hour, NIFTY's last 15 minutes, turnover) are worth watching in your own
record, not trading on. After costs some look stronger (all three checks −0.35R, z −4.1; NIFTY with the plan
+0.19R, z +2.5). The extra is the stop's width: costs came to 0.58R a trade with all three checks against 0.28R
without (narrower stops), and to 0.31R against 0.41R with NIFTY behind the plan. Costs are already in the routing.

Described, not tested: by weekday, Friday was below the average in both years (+0.05R and +0.09R, against +0.12R and
+0.17R), but the weakest day changed (Friday, then Wednesday at +0.06R). Plans alone or with one other did better than
plans with two or more others in the last 15 minutes (+0.12R and +0.13R alone, +0.04R and +0.08R with two or more).
India VIX's bottom third was the weakest in both years (+0.08R, +0.13R); the other two thirds swapped places.
Sectors did not repeat: across the 21 with 15 or more plans in each year, their ranks in the two years correlated
−0.34.

**What every grade-A plan now shows.** *Every factor* under the alert (and `/factors SYMBOL` in Telegram) lists 32 in
three groups: what **decides** the grade and the buzz (zone untested, the 13:00-15:30 window, two of three core
checks, costs, the clock, entry within a minute), each ticked for this plan; the **context** above, with this plan's
value and its test; and what the app does **not measure** at all, to check yourself: news and results, the F&O ban
list, RBI, budget and other macro days, global cues, FII and DII flows, the order book, and option IV and open-interest
history. The profile's verdict sits on the alert: its exit and limits, or why it skips the plan, which also holds the
buzz back ("Careful skips it: Careful's 2 trades for today are taken").

**What did not change.** No zone, grade, plan, cost or tier rule. The forward test registered on 13 Dec continues and
still scores every grade-A plan at 2R whatever the profile; a test replays four practice days under each profile and
checks the alerts and the forward test's outcomes are identical. The profile's own exit is followed by a separate
tracker and journalled apart (`profile_outcome` rows, with net R). Its daily limits survive a restart and a switch of
profile: each profile keeps its own day, follows its open trades to their exit whichever profile is in use, and one
first chosen mid-session takes up its day from the journal.

**Chosen after seeing the data, and labelled so.** Bold as first written also took the *medium* tier and lost as shown;
the app's Bold takes only *critical* and *high*, a change made after the replay. Its +0.06R is therefore optimistic.
The share of trades that lost the whole stop was added to the report after the first run.

## Can a newcomer use it? (0.12.0)

A new user's first session, measured rather than judged: a Pixel 7 (412 × 839), the practice feed, every screen
opened in turn, and its words, numbers, font sizes and tappable things counted by a script
(`node scripts/ux_capture.cjs <dir>`, then `python scripts/ux_score.py <dir>/screens.json`; jargon is a fixed list
of 74 trading and statistics terms).

**Before 0.12.0 a basic trader could read the market screens but could not act on the buzz.**

- The alert said *Price in fresh 5m supply 1,310.25-1,315.60*: no buy or sell, no rupees at risk, no word about
  which option. The direction showed only as red text.
- One trade, two plans: the alert's (entry 1,310.25, target 1,297.75) and the card's, planned again from the price
  when it was opened (1,311.05, 1,300.15), with nothing saying why they differ.
- A bullish card could show its target below today's price (a plan that waits for a pullback), unexplained.
- Every explanation was a hover hint, and a phone has no hover; one screen even said *hover or tap*.
- The first thing on screen was a paragraph of statistics (*negative option expectancy, estimated from real price
  paths at an assumed volatility and spread*).
- Changing the timeframes, the alert score, the instrument, the trade value or the maximum spread in Settings
  changes the rules the forward test judges, and nothing said so.
- With one day of trades the record showed *±0.00*, which reads as certainty, not as *cannot be measured yet*.
- Telegram's /start listed 22 commands.
- 62 different trading or statistics terms appeared across the screens, with no glossary.

**What 0.12.0 changes.** None of it touches an alert, a tier, the grade, the plan, the costs or the forward test:
the help layer only reads them.

- **Every plan alert leads with one plain line**, on the phone's notification, the alert list, the desktop
  notification and Telegram: *Buy idea: get in near ₹1,511.85, get out at ₹1,505.56 if wrong (-₹6.29 a share), take
  profit at ₹1,524.44 (+₹12.59 a share). In options: buy a call (CE) and exit it when the stock reaches these
  prices. Paper only for now.* A bearish plan says *Sell idea* and a put (PE). A card whose plan waits for a pullback
  says so: *Buy idea, only if the price comes back to ₹1,512.35: …*
- **A card opened from an alert shows that alert's plan** above its own: *The Practice record scores that plan. The
  lines below plan again from the price now.*
- **A guide behind the ? button**, which opens by itself the first time. *Start here* has six lines: the verdict,
  what the app does, what to do when it buzzes, how to tell it is working, what must happen before real money, and
  how to get help. *Screens* says what each of the nine screens is for; after the first time, ? opens it at the screen you are on. *Words* has
  50 terms, searchable, with the app's own numbers (implied volatility: *about 0.66R of a grade-A plan, more than its
  average gain*). Telegram has the same text: /start, /guide and /words with a term. The text lives in one place
  (`obscan/guide.py`) and takes its numbers from the evidence constants, so it cannot drift from them.
- **Press and hold** anything with a hint to read it on a phone. Holding does not press the button.
- **The banner speaks plainly**: *Not a tip service. In two years of tests the alerts made nothing you could count
  on after trading costs, so practise with them on paper until the forward test decides.* The exact statement is
  still in Evidence and /help.
- **Settings marks the five tested rules.** Change one and, before you save, it says the forward test does not
  separate trades made before and after the change, so the test would have to start again. *Save* becomes *Save
  and change tested rules*.
- **The margin of error waits for two days of trades**: until then the record shows *±—* and says why.
- **Bigger where it is read and tapped**: alert text 13-14 px; header buttons 44 px (40 px below 411 px wide); alert
  buttons 36 px; links 32 px and the *Every factor* toggle 31 px. The PRACTICE or LIVE label is never cut, down to 320 px.
  The routing note says *no buzz on phone: …* instead of *held*.

Measured again the same way (the stock on the first tile differs between runs, so its card is left out):

| Screen | Words | Jargon terms | Text under 12 px | Taps under 24 px |
|---|---|---|---|---|
| First screen, before | 183 | 15 | 29 of 58 | 1 of 37 |
| First screen, 0.12.0 (behind the guide) | 106 | 8 | 22 of 51 | 0 of 37 |
| Guide, *Start here* (new) | 276 | 6 | 0 of 15 | 0 of 4 |
| Alerts, Priority, before | 46 | 8 | 46 of 69 | 2 of 18 |
| Alerts, Priority, 0.12.0 (with the plain lines) | 83 | 9 | 28 of 57 | 0 of 18 |
| Settings, before | 568 | 21 | 5 of 24 | 4 of 13 |
| Settings, 0.12.0 | 578 | 21 | 7 of 25 | 4 of 13 (20 px boxes in full-row labels) |

Every term the screens use is now in *Words*: 51 of the 62 by name and the other 11 inside a definition (1R and
3R under R, strike under ATM).

**Still hard, said plainly.** Flow, Board, Research and Evidence stay dense (759, 727, 492 and 1,403 words). They
are for checking the app, not for deciding a trade, and the guide says so. The jargon is explained, not removed.
Some labels on the Market tiles are still under 12 px. The Research banner keeps its registered wording, including
the path to `docs/forward-test-protocol.md`, which a phone cannot open.

**Needs your decision.** The forward test counts every grade-A trade since 13 Dec 2026, whatever the settings were.
The configuration hash is written into the journal but trades are not separated by it. 0.12.0 warns before a tested
rule changes. It does not change the counting, because that would change the registered test.

## The price record as a second CSV (0.26.1)

Asked for on 1 Jan 2027: Share 7 days also sends the price record the app saved around each news item, as a second
file beside the news. Install before 09:00 IST or after 15:31 on a trading day, never in between. Nothing else
changes: no zone alert, tier, grade, plan, cost, rule, count or fingerprint. The price record is made as before; the
export only reads it.

**Two files in one share.** On the phone both go to the share sheet together. On a computer, Download 7 days
downloads one after the other; a browser may ask once to allow several downloads from the page.

| File | Rows |
|---|---|
| `obscan-news-YYYY-MM-DD-to-YYYY-MM-DD.csv` | Each saved news item, as in 0.26.0, with one column added at the end: `item_id` |
| `obscan-news-prices-YYYY-MM-DD-to-YYYY-MM-DD.csv` | One row per stock or index checked, for the items of the same 7 days, in the order the items came. Written only when those days hold a check; the message under the button says when there is none |

`item_id` is `n` followed by the first 12 hex digits of the SHA-256 of the item's key. It is the same in both files
and in every export, so each price row joins its item, and one week's files merge with the next: keep one row per
`item_id` in the news, and one per `item_id` and `symbol` in the prices. The 0.26.0 columns keep their names and
order.

| Column | What it holds |
|---|---|
| `item_id` | The item the row belongs to, as in the news file |
| `arrived_ist`, `arrived_epoch` | When this app recorded the item (t0): every price is measured from it |
| `source`, `title` | The item's source and headline; the title is empty when the news file does not hold the item |
| `symbol` | The stock or index checked; up to 3 per item |
| `status` | `ok`, `closed`, `off feed` or `no price` (below) |
| `price_before_2m`, `price_arrival_min`, `price_after_2m`, `price_after_5m`, `price_after_10m`, `price_after_30m` | The last trade the app saw in the minute 2 minutes before t0, in t0's minute, and 2, 5, 10 and 30 minutes after |
| `move_before_bps` | From 2 minutes before to t0, in basis points (100 bps = 1%) |
| `move_after_bps` | From t0 to 30 minutes after |
| `left_after_2m_bps` | From 2 minutes after (about as soon as a person could trade) to 30 minutes after |
| `move_total_bps` | From 2 minutes before to 30 minutes after |
| `cost_bps` | A round trip at your trade value (Settings), charges and slippage: the app's cost model, an estimate |
| `moved` | `yes` when the total move is 20 bps or more, either way |
| `news_first` | `yes` when it moved and at least half of the move, the same way, came after t0 |
| `beat_cost` | `yes` when the move left after 2 minutes was bigger than `cost_bps`: what a trade the right way would have kept. Hindsight: nothing in the file says which way anyone could have known |

* **Statuses.** `ok`: priced. `closed`: the 32 minutes around the item were not all inside market hours (on a
  weekday, t0 from 09:17 to 15:00), so no price is taken; most news outside the session reads this way. `off feed`:
  the stock is not on the app's price feed (your watchlist and, with the index-members setting on, the members of
  the indices on it). `no price`: a minute in the window had no fresh price, a gap in the feed or a holiday. Without
  prices, every number and yes/no cell is empty: not known, rather than no.
* **Which items have rows.** Live items that named a stock or index, came while the app was reading their source
  (not backlog) and are not practice items. In market hours the check is made 31 to 55 minutes after the item, so
  the app has to be running then; an item it missed has no row (the Events tab says missed).
* Each price is the last trade the app saw in that minute, so a move in the same minute as the item counts as
  before it: `news_first` can only understate how often the news came first.
* The phone keeps the price record 7 days, like the news.

Display only and market data only. Not financial advice.

## Bank Nifty, India VIX and the five-level book; the news as a CSV (0.26.0)

Two changes asked for by the research-lab channel on 1 Jan 2027, so intraday news reactions can be studied against
the order book and not only the last trade. Install before 09:00 IST or after 15:31 on a trading day, never in
between. Nothing else changes: no zone alert, tier, grade, plan, cost, rule, count, fingerprint, stream setting or
stock-feed subscription.

**The option-chain recorder gains four columns** at the end of each row (details in
[`docs/option-chain-recorder.md`](docs/option-chain-recorder.md)):

| Column | What it holds |
|---|---|
| `banknifty` | Bank Nifty's index level at the snapshot; empty when the broker did not price it |
| `vix` | India VIX at the snapshot, the same way |
| `bid_qty5` | Quantity on the best five bids of that NIFTY option, summed, in units; empty without a book or bids |
| `ask_qty5` | Quantity on the best five offers, summed; empty without a book or offers |

* **Index levels, not Bank Nifty options.** No Bank Nifty option is recorded, so their bid and ask are still not on
  the phone. The two levels ride in each snapshot with NIFTY: in the quote request, and on the option stream while
  it is live (2 of its 300 keys a day). On Kite the stream subscribes them by their index tokens, 260105 and 264969;
  the draft had left these out, so every streamed snapshot would have sent a quote request for the two.
* **Five levels** come from both brokers' streams (full mode sends five) and from the quote request (empty levels
  skipped; a deeper book counts its best five).
* A day's file begun by an older version keeps its columns to the end of that day. Files grow to about 34 MB a day,
  from about 27 (estimated from a typical row, not measured on a phone), so the 10 days kept can use about 340 MB.

**Events: Share 7 days** (Download 7 days on a computer) sends every news item the phone saved in the last 7 Indian
days, today's included (all the phone keeps), as one CSV file: `obscan-news-YYYY-MM-DD-to-YYYY-MM-DD.csv`, one row
per item in the order the items arrived. The next export replaces it.

| Column | What it holds |
|---|---|
| `arrived_ist`, `arrived_epoch` | When this app recorded the item: Indian time to the second, and Unix seconds (the phone's clock) |
| `source_time_ist`, `source_time_epoch` | The source's own time; empty when the source gives none |
| `gap_sec` | Arrival minus source time, in seconds; empty without a source time; below zero if the phone's clock is slow |
| `backlog` | `yes` when the item was already out before the app began reading that source: its gap is time the app was not reading, not the source's delay |
| `source`, `source_time_is` | The source, and what its time means (`NSE published`, `Published`, `GDELT saw`, `Released`) |
| `kind`, `title`, `detail` | `filing` or `headline`; the headline, or the company for a filing; a filing's subject, or a GDELT story's outlet |
| `stocks`, `link` | The stocks tagged when it was saved, separated by spaces; the link to the filing or article |
| `nse_file_time_ist` | NSE filings only: the time stamped in the filing's file name |

* It holds the items as they were saved. Practice items are never saved. The May move sectors and the live tracker
  are worked out for the screen, so they are not in this file. The price record around each item (for a stock or
  index on the app's feed, the price from 2 minutes before to 30 minutes after) comes as a second file since 0.26.1
  (above). News is saved only while the app reads it (Settings, Events), so a time the app was not running is a
  gap.
* A cell that starts with `=`, `+`, `-` or `@` gets a leading `'`, so a spreadsheet shows a headline instead of
  running it, and every item stays on one line.
* The phone writes the file and then opens the share sheet. On a busy week this can take a few seconds.

Display only and market data only. Not financial advice.

## Expired option history from Upstox (0.25.1)

*Settings, Tools, Fetch expired option history* downloads the 1-minute prices of expired NIFTY and Bank Nifty
contracts with this app's own Upstox login (Upstox serves expired contracts on its Plus plan). It is read-only and
separate from the scanner: it changes no zone, grade, idea, count, fingerprint or stream setting. Install 0.25.1
after 15:31 IST on a trading day, or before 09:00.

**What it asks Upstox** (`api.upstox.com/v2/expired-instruments`, the token goes nowhere else):

1. `/expiries?instrument_key=NSE_INDEX|Nifty 50` (and `NSE_INDEX|Nifty Bank`): the expired expiry dates.
2. `/option/contract` or `/future/contract` with `instrument_key` and `expiry_date`: every contract of one expiry,
   with its lot size.
3. `/historical-candle/{expired_instrument_key}/1minute/{to}/{from}`: one request per contract per calendar month,
   over max(1 Jul 2026, expiry minus 3 months) to the expiry for Set A, and expiry minus 3 months to the expiry for
   Set B.

No order, portfolio, funds or profile call; the live price feed and the option stream are not touched.

**What it fetches**

| Choice | Expiries | Each contract from |
|---|---|---|
| Set A (always) | NIFTY and Bank Nifty, 1 Jul to 30 Sep 2026 | 1 Jul 2026, or 3 months before expiry if later |
| Set B: index futures | NIFTY and Bank Nifty monthly futures that expired before Jun 2026, as far back as Upstox serves | 3 months before expiry |
| Set B: Bank Nifty weeklies | Bank Nifty weekly options that expired before Mar 2024, as far back as Upstox serves | 3 months before expiry |

Set A runs first, then the futures, then the weeklies.

**What it saves.** One expiry at a time, as zips of at most 24 MB, each holding one CSV, named
`{UNDERLYING}_{EXPIRY}_pNN.zip` (`NIFTY_2026-08-25_p01.zip`; futures as `NIFTYFUT_...`). The columns are `date,
timestamp, underlying, expiry, strike, option_type, open, high, low, close, volume, oi, instrument_key, lot_size`:
the timestamp carries its IST offset (`2026-07-01T09:15:00+05:30`), option_type is CE or PE, lot_size comes from the
contract list, and futures leave strike and option_type empty. The phone keeps them in *Download/upstox_expired*
(Android 10 and later; on older phones the app's own *Android/data/com.obscan.app/files/Download/upstox_expired*,
and the screen shows which). Each file has a Share button, and the button under the list shares up to the last 30 at once.

**How it runs**

* **Test (1 contract) first.** It takes the last Set A NIFTY expiry, its middle-strike call, fetches its whole window
  and saves `NIFTY_{EXPIRY}_test.zip`. Start stays off until a test passes: the test checks the login, the Plus plan,
  the dates and the saving in about a minute.
* **Only outside 09:00-15:31 IST on trading days.** It waits through market hours and carries on at 15:31. A trading
  day here is a weekday that is not one of NSE's fixed-date holidays; on a lunar-calendar holiday it waits as well,
  which is slower but safe.
* **Within Upstox's limits** (50 a second, 500 a minute, 2,000 in 30 minutes per user): at most one request a second
  and 1,500 in any 30 minutes, remembered across restarts. On 429 or a 5xx answer it waits 30 s, doubling to 10
  minutes, for up to eight retries, then pauses. Any other refusal skips that month and is listed; 25 in a row
  pause the job.
* **The login.** Upstox ends every login at 03:30. A running job then waits, and carries on by itself after the
  morning login. A 403 (the Plus plan) pauses it.
* **Resumable.** Every finished contract is kept as it completes. Stop, closing the app or a crash costs at most the
  contract in progress; Resume starts from there. Clear forgets the job but keeps the saved files and the test.
* **Progress.** The screen says *Expiry n of N: NIFTY options expiring 25 Aug 2026, contracts done d of c*, the
  requests and megabytes so far, and the requests left with the time they take at this pace.

**How long, estimated, not measured.** Set A is roughly 10,000 to 15,000 requests: 3 to 5 hours at this pace, plus
the waits for market hours and the login. Its zips may come to a few hundred megabytes, up to about 1 GB. The Bank
Nifty weeklies are far larger, likely tens of thousands of requests over several nights, with early months that
Upstox may not serve. The real count shows on the screen once each expiry's contracts are listed. Use Wi-Fi and
keep the phone charging. While a job is active the app does not stop itself after 15:45 (Settings, Auto-run).

## Trading ideas: a check that cannot apply, and two failed checks (0.24.2)

The confidence rule changes in two ways, approved on 28 December 2026. Display only: no rule, count, fingerprint or
stream setting changes.

* **A check that cannot apply is left out.** The research marked *another market* n/a for both ideas on single
  stocks. It now shows as ○ *does not apply* and neither passes nor blocks High. A check with no result (not
  reported or not computed) still never counts as passed.
* **Two or more failed checks make an idea Experimental.**

The rule on the tab now reads:

* **High:** positive after costs in both periods, every check that applies passed, at least 100 trades in the
  untouched period, and today's setup inside what was tested.
* **Medium:** positive in both periods, but one check failed or has no result, the sample is thin, or today's setup
  is not yet known to match.
* **Experimental:** two or more checks failed, the two periods not both positive, today's setup outside what was
  tested, or a shadow-bucket idea, which stays Experimental until it passes its own forward test.

| Idea | Checks passed | Grade |
|---|---|---|
| Results-day short | 5 of 5 (another market does not apply) | High on a day its setup is inside what was tested; Medium before that day's idea |
| Gap-down rebound buy | 1 of 5 (4 failed; another market does not apply) | Experimental |
| Expiry-day option skew buy | 1 of 6 (3 failed, 2 with no result) | Experimental |
| Expiry-eve range trade (condor) | 2 of 6 (3 failed, 1 with no result) | Experimental |

* **Where it shows**: the evidence panel's heading (for example *Why Experimental: the evidence · 1 of 5 checks
  passed, 1 does not apply*), Telegram's `/ideas` and each new-idea alert.
* **What it does not change**: the registered forward test still counts both registered ideas' paper trades from
  29 December 2026 exactly as registered, whatever their grade. The fingerprints are unchanged: `8531f2d9a3bd`,
  `8fe07fd89a4a`, `1aab2422a3c2` and `505fdd780f03`.

Not financial advice.

## Trading ideas: the research's full figures (0.24.1)

The evidence panel on every trading idea now shows the figures the research thread read from its research files on
28 December 2026:

* each period with its dates, trades and win rate;
* all six checks, with what the research said;
* its notes and caveats;
* what was tested.

They replace the 0.23.0 table further down. Display only: no rule, count, fingerprint or stream setting changes, and
the app has not re-measured any figure.

| Idea | Rules picked | Untouched | Checks passed | Grade |
|---|---|---|---|---|
| Results-day short | Feb–Dec 2024: +78 bps, 211 trades, 63% won | 9 Jan 2025 – 16 Nov 2026: +69 bps, 460 trades, 61.5% won | 5 of 6 (another market not tested) | Medium |
| Gap-down rebound buy, a wider version | 2022–24: +52.5 bps, 403 trades, 52.6% won | 10 Jan 2025 – 16 Dec 2026: +61.8 bps, 284 trades, 55.3% won | 1 of 6 (deflated Sharpe, placebo, bootstrap and slower fills failed) | Medium |
| Expiry-day option skew buy | 17 Mar 2022 – 19 Dec 2024: +9.2% of premium, 141 trades, 62.4% won | 2 Jan 2025 – 19 May 2026: +10.4%, 73 trades, 63% won | 1 of 6 (placebo) | Experimental |
| Expiry-eve range trade (condor) | 5 Jan 2022 – 18 Dec 2024: +3.37% of max loss, 146 trades, 53.4% won | 1 Jan 2025 – 18 May 2026: +5.55%, 66 trades, 54.5% won | 2 of 6 (placebo, bootstrap) | Experimental |

* **Results-day short**:
  * On cleaned data: +74 and +68 bps, the figures in the rule's own claim.
  * Without its best 5 days: +46 bps a trade in the untouched period.
  * All 12 quarters since the start of 2024 were positive.
  * The rules were picked on one short year.
* **Gap-down rebound buy**:
  * The figures are for a realistic version, wider than the rule traded here: EQ-series stocks from a broad liquid
    set, not only F&O stocks, with days a stock opened at its price band or was locked left out. The table's caption
    says so.
  * The rule's own claim stays beside them: +40 and +20 bps.
  * Without its best 10 days it made about 0 in the untouched period.
  * The long side was split out after the results were seen, so it is a hypothesis.
* **Skew buy**:
  * By year: 2022 +1.5%, 2023 +14.1%, 2024 +13.1%, 2025 +2.4% (t 0.5), first half of 2026 +31.7%.
  * The research expects +3% to +8% of premium.
  * Its backtest took monthly expiries, each as that week's expiry, so a monthly expiry now shows ✓.
* **Condor**:
  * The stop was hit on 60% of trades in 2022-24 and 55% in 2025-26.
  * Since NIFTY's expiries moved to Tuesday: t 0.91.
  * Its 53 monthly nights were mixed: −0.66% of the maximum loss a trade in 2022-24, +12.9% in 2025-26. A monthly
    expiry such as Tue 29 Dec shows –: inside what was tested, but how it does is not known.
* **The grades did not change.** The rule is the same, and a check with no result never counts as passed.
  * The results short stays Medium on its one untested check (another market).
  * The gap-down buy is Medium too, though four of its six checks failed, because Medium asks only that both periods
    be positive. The panel's heading now says how many checks passed, for example *Why Medium: the evidence · 1 of 6
    checks passed*. Telegram's `/ideas` says the same on each idea's line.
* **Unchanged**: the four fingerprints (`8531f2d9a3bd`, `8fe07fd89a4a`, `1aab2422a3c2`, `505fdd780f03`), the rules,
  the counts, the option stream and the stock feed.

Not financial advice.

## Trading ideas: NIFTY option prices streamed (0.24.0)

From Tuesday 29 December, the option-chain recorder and the shadow ideas' fills can price NIFTY options from a live
stream instead of one request each snapshot. The stock feed, the registered ideas and the zone alerts are untouched.
Everything is in [`docs/option-chain-recorder.md`](docs/option-chain-recorder.md#the-option-stream-0240).

* **When**: 09:15 to 15:10 on trading days, on a connection of its own. It connects only after the stock feed has
  been connected for a minute, and it closes at 15:10, before the registered ideas' 15:14 close.
* **Falls back by itself**: a price is streamed only while the stream is connected, has sent something in the last
  5 seconds and is no more than 3 seconds behind the broker's clock. Otherwise that snapshot asks for it in a
  request, as in 0.23.0, and goes back to the stream once it is live again.
* **The stock feed comes first**: if it drops while the stream runs, the stream closes for the rest of the day. On
  Upstox's standard plan a user may hold 2 connections, so the stock feed's reconnect must find one free. Stopping
  the app closes the stream first.
* **Limits**: at most 3 connections a day; a reconnect waits 30 seconds, then 60. A refusal from the broker, or a
  close within 10 seconds of opening, stops it for the day. Each Settings save while it runs restarts the scanner,
  so it uses one of the 3.
* **Off switch**: Settings, Trading ideas, *Stream NIFTY option prices* (on by default). Off, every price is a request.
* **Where each price came from**: the recorder's file has a new last column, `source` (`stream` or `request`). A
  day's file begun by 0.23.0 keeps its 14 columns until the next day. Each shadow fill's quote records `src` too.
  The condor's 15:20 decision and fills, and any exit after 15:10, are always requests.
* **Never streamed**: plans, option watch, costs and the zone alerts. Each is still one request.
* **Unchanged**: the four fingerprints (`8531f2d9a3bd`, `8fe07fd89a4a`, `1aab2422a3c2`, `505fdd780f03`), the
  rules, the counts and the stock feed's watch list.
* **The recorder card** on Trading ideas says where the prices come from now, with today's counts of streamed and
  requested prices. Telegram `/strategies` adds the same line.

Mobile data with the stream is not measured yet. Market data only: no order is placed. Not financial advice.

## Trading ideas: plain names, what to do, and how sure (0.23.0)

The Signals tab is now **Trading ideas**, and it reads as things to do instead of codes. This is display only: no
rule, number, fingerprint or count changed, and the app still places no order.

**Plain names.** The research's codes now appear only in each idea's evidence panel ("Research code") and in the files.

| Name on screen | Research code | Was called | Bucket |
|---|---|---|---|
| Results-day short | S2_G | Results-day short | registered |
| Gap-down rebound buy | S1b, long only | Auction gap fade | registered |
| Expiry-day option skew buy | SHADOW_WING_RATIO | Expiry-day wing ratio | shadow |
| Expiry-eve range trade (condor) | SHADOW_EVE_CONDOR | Expiry-eve iron condor | shadow |

**What to do, on every card.** Each idea says what to buy or sell, when to get in, when to get out, the stop rule and
the size. For example, for a made-up stock: *Buy EXAMPLE-A in the pre-open: order between 09:00 and 09:07, filled at
the auction price at about 09:08. Sell it at the 15:14 close (the last price before 15:15). No stop-loss: none was
tested. Size ₹2,00,000, about 161 shares at ₹1,240.50.* An idea seen after 09:07 says it cannot be entered at the
price that was tested. Each shadow card names the exact strikes at NIFTY's price now: the skew buy's call or put 100
points in the money, and the condor's four legs.

**A confidence grade, by a fixed rule shown on the tab** (*How the confidence grade works*):

* **High:** positive after costs in both periods (2022-24, when the rules were picked, and 2025-26, untouched),
  every check passed, and today's setup inside what was tested.
* **Medium:** positive in both periods, but a check failed or was not reported, or the sample is thin (under 100
  trades in 2025-26, or not reported).
* **Experimental:** a shadow-bucket idea, today's setup outside what was tested, or the two periods not both shown
  positive. A shadow idea never shows above Medium until it passes its own forward test.
* "Not reported" never counts as passed. The reasons show as ✓ passed, ✗ failed and – not reported or not known
  yet, each with its words for a screen reader, never as a percentage.

**The evidence panel** (*Why Medium: the evidence*) on every idea has four parts:

* the backtest by period, with trades and win rate;
* the six robustness checks: deflated Sharpe, placebo dates, bootstrap, slower fills, another market, and
  significance (t ≥ 1.96);
* today's fit (below);
* the live forward test so far.

**The figures, exactly as the research thread reported them.** The app has not re-measured any of them.

| Idea | 2022-24 | 2025-26 | 2025-26 trades | Checks reported | Also reported |
|---|---|---|---|---|---|
| Results-day short | +74 bps | +68 bps | 455 | none | with the weak-open filter; without it +42 and +56 |
| Gap-down rebound buy | +40 bps | +20 bps | not reported | none | the short side made about 0 in 2025-26; ETFs' stale opening prices had made 36% of the earlier result |
| Expiry-day option skew buy | +9.2% of premium | +10.4% of premium | not reported | significance failed (t 1.88); slower fills not reported | the research expects +3% to +8% of premium once fills are slower |
| Expiry-eve range trade (condor) | not split | not split | not reported | significance failed (t 1.94); another market failed (Sensex) | +5.55% of the maximum loss a trade |

No idea has a win rate reported. The skew buy's two figures are read in the order the research thread's note gave
them (2022-24, then 2025-26).

**Today's fit.** Each registered idea is checked against what was tested:

* inside the rule's numbers (the gap, and NIFTY's or the market's open);
* turnover the session before, against the research's ₹50 crore floor (the research used a 20-day median);
* when the results were filed;
* whether all the night's filings were read;
* whether the gap was read from the 15:29 price;
* whether it was seen by 09:07;
* whether it was made under the registered settings.

Each shadow idea is checked on its expiry. A weekly expiry is what was tested. A monthly one is flagged, because the
research has not said whether its backtest took monthly expiries. That includes Mon 25 Jan 2027, the January monthly
expiry moved a day earlier by Republic Day.

**Grades tonight:**

| Idea | Grade |
|---|---|
| Results-day short | Medium |
| Gap-down rebound buy | Medium |
| Expiry-day option skew buy | Experimental |
| Expiry-eve range trade (condor) | Experimental |

Both registered rules are Medium because none of their six checks has been reported. **Nothing is High.** An idea
reaches High only when three things hold:

* the research reports its checks and its 2025-26 trade count;
* they pass;
* the day's setup is inside what was tested.

**The forward test** is shown beside the grade as a running estimate. No stopping rule or verdict threshold is
registered ([`docs/signals-forward-test.md`](docs/signals-forward-test.md)), so it never moves the grade.

**Elsewhere:**

* A new-idea alert now ends with *no stop-loss; ₹2,00,000 a trade* (at the default size) and *Confidence: Medium; the
  reasons are on the Trading ideas tab*.
* Telegram has `/ideas`; `/strategies` and `/signals` give the same answer.
* The guide has two new words: *Confidence* and *Robustness checks*.

**Unchanged, and pinned by the tests:**

* the fingerprints: results short `8531f2d9a3bd`, gap-down rebound buy `8fe07fd89a4a`, skew buy `1aab2422a3c2`,
  condor `505fdd780f03` (a name, a code or the plain words are not part of any fingerprint);
* the rules, the shadow rules' text, the counts and the files;
* the zone side.

Not financial advice.

## Auto-run and four tabs (0.22.0)

You asked for two things: the app should run by itself while the market is live, and it had too many tabs.

**Auto-run** (*Settings → Auto-run*, on the phone, on by default):

* **08:30 on every NSE trading day** the scanner starts by itself. That leaves time to log in before the 09:00
  pre-open, where the Signals ideas start. Trading days are weekdays that are not a fixed-date holiday (26 Jan,
  14 Apr, 1 May, 15 Aug, 2 Oct, 25 Dec). On a moving holiday, such as Holi or Diwali, it starts anyway and sees a
  closed market.
* **After a restart or an update** it starts again, if it would be running then.
* **It keeps running overnight by default.** Stopping at 15:45 would void the next morning's Signals session:
  * both registered rules check the NSE filings from 15:30 the evening before to 09:07;
  * NSE's filings feed lists only its latest 120 items, which on 28 Dec 2026 covered 18:57-19:50, under an hour
    of an evening's filings;
  * so a scanner that sleeps through the night misses filings, and that morning's ideas are then shown but not
    counted.

  *Stop after 15:45* is there as a switch, for the battery. Its label says what it costs. It also stops only when no
  app screen is open, and the *Stop scanner* button in the notification still stops it at once. After that button
  it stays stopped until the next trading day's 08:30.
* **The broker login cannot be automated.** Upstox's login ends at 03:30 and Kite's at 06:00, and only you can log
  in. From 08:30 to 09:07 on a trading day, if the feed needs a login, a notification says so. Tap it to land on the
  login in Settings. It shows once a day, and not while the app is open.
* **The wake lock is now renewed every hour.** Before, it lasted 10 hours from the start and then let the phone
  sleep, which could stall the overnight filings reads.
* **What Android needs:**
  * battery use set to **Unrestricted**; the card has a button for it;
  * on Xiaomi, Oppo, Vivo and similar phones, **Autostart** on for obscan in the phone's own settings;
  * "Alarms and reminders" stays allowed. Android 13 and later grants it at install; the card warns if it was
    turned off.

  If Android still refuses the start, a notification says so and opens the Auto-run card.

**Four tabs instead of eight** (phone):

| Tab | What it is for |
| --- | --- |
| **Signals** (home) | The two registered paper strategies at the open, the shadow bucket's two NIFTY options experiments, and the option-chain recorder. |
| **Events** | News and NSE filings from every source, timed to the second, with the sectors and stocks each may move. |
| **Market** | Two sub-tabs. *Market*: your watchlist, the indices and the breadth. *Flow*: where today's money is going (a description, not a signal). |
| **Zones** | The zone scanner's four screens as sub-tabs: *Board* (setups near a zone, with option and costs), *Chart* (zones drawn on the price), *Alerts* (the day's zone alerts and the practice record) and *Research* (how finished plan trades turned out). |

*Settings → Screens* can hide Zones on the device. That is for the screen only: zone alerts still arrive as set
under *Notifications*, and the zone forward test carries on. The phone's Back button now returns to Signals.

On a computer the left column's switch reads *Signals · Events · Market · Flow · Board · Research* and opens on
Signals. Hiding Zones there drops Board and Research; the chart and alert columns stay.

**Unchanged:**

* the registered Signals rules (results-day short `8531f2d9a3bd`, gap fade `8fe07fd89a4a`);
* the shadow bucket (wing ratio `1aab2422a3c2`, condor `505fdd780f03`);
* the zone alerts, grades, plans, costs and the zone forward test.

Auto-run and the Zones switch live on the phone, outside the settings those fingerprints cover.

Paper only: no order is placed. Not financial advice.

## Signals: the shadow rules as the research checked them (0.21.1)

On 28 Dec 2026 the research thread checked the shadow bucket's rules as built. It asked for three changes before the
wing ratio's first day (Tuesday 29 Dec, from 12:01). All three are in 0.21.1. The rest it confirmed as built.

* **Wing ratio timing**: it decides at the close of the 1-minute bar starting on each 5-minute mark, from the 12:00
  bar to the 14:50 bar, as the backtest's 1-minute candles do. That is 12:01:00, 12:06:00 ... 14:51:00. 0.20.0 and
  0.21.0 waited for 5-minute bars to close (12:05 ... 14:55), four minutes late. The hour's mean and sd still follow
  the bar's start.
* **Option STT**: 0.15% of the sell premium from 1 April 2026 (Finance Act 2026), not 0.1%. Both experiments' costs
  use it.
* **Labels**: each fill and exit is looked at twice.
  * **t+60s is the backtest-equivalent fill**: the backtest fills at the close of the next 1-minute candle.
  * **t+0 is a faster fill**: the quote at the decision itself.

  The tab and Telegram now show the tally at both, t+60s first.
  * **Condor exits**: the backtest exits about 60 s after the stop minute and after 15:20. Its t+60s look is the
    backtest's exit; the 15:20:00 close is a minute early.
  * **Wing exits**: 45 minutes after the fill, with the same two looks. The 15:14 cap is a deliberate change: the
    backtest capped at 15:20.
* **New fingerprints**: wing ratio `1aab2422a3c2` (was `afc27aa0acb1`), condor `505fdd780f03` (was `39395a1f5042`).
  * Rows made under the old fingerprints are kept apart, as under older rules.
  * A condor already open when 0.21.1 starts keeps its entry and closes under the new fingerprint, at the new STT.
    Its entry rules did not change.

**Not moved yet: the zone side's costs.** The same budget raised STT on futures sales from 0.02% to 0.05%. These
still use the earlier (FY2025-26) rates:

* the zone alerts' futures costs, 3 bps a round trip too low;
* the option overlay's charges;
* the journal's option outcomes;
* the news tracker.

Changing them changes what the zone side reports, so it waits for the owner's decision. The registered Signals tests
are not affected. Their paper cost stays at the research's 17 bps floor under either table, at every trade size from
Rs 1 lakh to Rs 50 lakh, so their fingerprints stay. The new table is `RATES_FROM_APR_2026` in
[`obscan/costs.py`](obscan/costs.py).

Sources:

* [NSE circular FATAX73524](https://nsearchives.nseindia.com/content/circulars/FATAX73524.pdf)
* [Zerodha's bulletin](https://zerodha.com/marketintel/bulletin/445377/revision-in-stt-securities-transaction-tax-from-1st-april-2026)

Paper only: no order is placed, and no alert is sent. Not financial advice.

## Signals: a NIFTY option-chain recorder on the phone (0.21.0)

The research thread asked for NIFTY's option chain to be recorded through the app's own broker login, so the
expiry-day studies have their own data. From 0.21.0 the app saves it on the phone. Everything about it is in
[`docs/option-chain-recorder.md`](docs/option-chain-recorder.md).

* **What**: NIFTY calls and puts of the current weekly expiry and the next, at the 13 strikes nearest the money
  (50-point steps). That is 52 contracts, plus NIFTY itself (and from 0.26.0 Bank Nifty and India VIX), in one
  quote request.
* **When**: every 5 seconds from 09:05:00 to 15:30:00 IST on trading days.
* **Columns**: `time, epoch, spot, expiry, strike, type, ltp, bid, bid_qty, ask, ask_qty, oi, volume,
  last_trade_epoch` (and from 0.24.0 `source`: `stream` or `request`; from 0.26.0 `banknifty, vix, bid_qty5,
  ask_qty5`). Quantities are in units, times are IST, and epochs are Unix seconds.
* **Files**: one CSV a day, `nifty-chain-YYYY-MM-DD.csv`, about 34 MB from 0.26.0 (an estimate). The phone keeps
  the newest 10 days.
* **Share**: on the Signals tab, *Option-chain recorder* lists each day with a Share button that opens the Android
  share sheet. On the desktop the button is Download.
* **Shadow fills**: when the shadow bucket needs quotes, its legs join that moment's snapshot. One request serves
  both, so the file holds the exact quotes each paper fill used, including the condor's wings outside the 13 strikes.
* **Read-only**: quote requests only. A test fails if any engine file names a broker order endpoint.
* **Off when**: the feed is the practice feed, or the feed is not running (not logged in). It runs whether Signals is
  on or off.
* **Costs**: about 45-50 MB of mobile data a day (an estimate) and up to about 340 MB of storage. That is 360 of
  Upstox's 2,000 quote requests allowed per 30 minutes.

For a full day, the app must be open and logged in to the broker from 09:05. The broker's login lasts one day.
Market data only. Not financial advice.

## Signals: the shadow bucket's two NIFTY options experiments get their rules (0.20.0)

On 28 Dec 2026 the research thread sent the rules for the shadow bucket's two NIFTY options experiments. They are
now paper-traded, apart from the registered test and never counted with it. The full rules, with every number, are
in [`docs/signals-forward-test.md`](docs/signals-forward-test.md#the-shadow-bucket-0200).

| Experiment | When | What it does (paper) |
|---|---|---|
| Expiry-day wing ratio (SHADOW_WING_RATIO) | NIFTY's expiry day, at the close of the 1-minute bar on each 5-minute mark: 12:01:00-14:51:00 (from 0.21.1; 0.20.0 checked at 12:05-14:55) | z of ln(put 200 below / call 200 above) by hour; z >= +1.576 buys the call 100 in the money, z <= -1.703 the put; out 45 minutes later, 15:14 at the latest; Rs 25,000 of premium |
| Expiry-eve iron condor (SHADOW_EVE_CONDOR) | 15:20 the session before expiry, when expiry is the next calendar day | sells the call and put 100 points out, buys them 500 out; closes the minute after NIFTY closes further from K than the 15:19 straddle, else 15:20 on expiry day; sized to 10% of Rs 10 lakh |

* **Prices**: NIFTY's minute closes from the live feed; the option quotes (last, bid, ask, last-trade time) from the
  broker's quote request at each decision, fill and exit, and again a minute later. They are not streamed, so the
  live feed the registered test runs on is unchanged.
* **Results**: in rupees after costs (Rs 20 an order, STT, exchange fee, GST, stamp duty, plus 0.5% of the premium
  slippage per leg per fill) at last prices, and at the bid and ask, at the fill and a minute later.
* **On the tab**: each card shows the exact rules, the next window, any open paper position, the last check, its
  own tally, and days skipped or missed with the reason. Telegram's /strategies shows the same lines.
* **First trades**: the condor today, Monday 28 Dec 2026, if 0.20.0 is running at 15:20 (else Monday 4 Jan 2027;
  a miss on the day the rules came is not recorded); the wing ratio on Tuesday 29 Dec. The app must be running at
  those times.
* **Tested**: `tests/test_shadow.py` runs both experiments from entry to exit on made-up quotes: skips, misses,
  restarts, failed requests, the costs and both results.

Paper only: no order is placed, and no alert is sent. Not financial advice.

## Signals: the chosen rules, a registered forward test and a shadow bucket (0.19.0)

On 28 Dec 2026 the Signals rules were settled from the research's proposal of 24 Dec, and amended the same day
(0.19.1), before any counted session: both rules exit at the **15:14 close** instead of the 15:00-15:30 VWAP.
* The results-day short (the research's S2_G, with a weak-open filter) is the main signal.
* The gap fade buys only, and on stocks only (its S1b).
* The order-win fade is removed.

The paper trades now count in a **registered forward test** from **Tuesday 29 December 2026**. Two NIFTY options
experiments sit apart from it in a **shadow bucket**. The registration, with every number, is
[`docs/signals-forward-test.md`](docs/signals-forward-test.md).

| Strategy | Label on the tab | What changed | Research before this app |
|---|---|---|---|
| Results-day short | works (backtest) | sits the day out when NIFTY opens below −0.09% from its 15:29 price | +74 bps a trade after costs in training and +68 in the test period (455 test trades) with the filter; +42 and +56 without it |
| Auction gap fade | paper-trade | buys gap-downs only, F&O stocks only (no ETF, no BE series) | on stocks: +40 bps in training, +20 in the test period; the short side made about 0 in the test, and ETFs' stale opening prices had made 36% of the earlier result |
| Order-win fade | removed | | it lost money in 2026 |

- **The weak-open filter.** The research offered "halve the size or skip". The app registers the skip, so every
  counted trade weighs the same.
  - NIFTY's open is known only at about 09:08, after orders close at 09:07.
  - While NIFTY's indicative gap is below −0.09%, results-short ideas are shown but not alerted.
  - The rule is decided on the actual open. When the 09:06 reading and the open disagree, the trade or the skipped
    idea says so.
- **F&O stocks only.** Both rules read the app's F&O list. That leaves out ETFs and BE-series stocks, and lets the
  short go through the stock future. The up to 100 extra stocks of 0.18.0 are gone, and a list saved by 0.18.0 is
  ignored.
- **The registered forward test.** Each paper trade carries a *settings fingerprint*: 12 hex digits of a SHA-256 over
  its rule's numbers, whether the F&O list is priced, and its round-trip cost.
  - The registered prints are `8531f2d9a3bd` (results short) and `8fe07fd89a4a` (gap fade), and the tests pin
    them. 0.19.0's prints (`6e757d8e6fe7`, `1929c2496acb`, VWAP exit) never counted a trade.
  - A trade counts only when it has its rule's registered print, is from 29 Dec 2026 on, and every check could be
    made.
  - Trades under changed settings, and trades from before the test (0.18.0's included), are listed apart and never
    counted.
  - No stopping rule or verdict threshold is registered yet, so the tally is a running estimate only.
- **The shadow bucket** holds two NIFTY options paper experiments:
  - the expiry-day wing ratio, 13:00-14:50 on expiry day;
  - the expiry-eve iron fly, at 15:20 the session before expiry.

  NIFTY expires on Tuesday. When that Tuesday is a fixed-date holiday, expiry moves to the session before: Republic
  Day 2027 is one. In 0.19 their rules were still to come and they traded nothing; 0.20.0 (above) has the rules,
  and the iron fly became an iron condor. Their trades go to their own file and tally, never into the registered
  test.
- **The exit: the 15:14 close** (0.19.1), the last traded price before 15:15. Brokers square off intraday (MIS)
  positions inside the VWAP window the rules were first tested with: their published times run from 15:15 to 15:26
  by broker and segment. The research's rerun put the 15:14 close within 2 bps a trade of the VWAP; this app has
  not rerun it. Check your broker's own cut-off. The app still needs to run past 15:30, for the 15:29 prices the next
  session's gaps are read from.
- **Unchanged**: entry at the pre-open auction, the 15:29 base, the liquid filter, the day's top 5, costs (17 bps at
  ₹2,00,000), alerts and Telegram. The price book's VWAP, which only the old exit read, is gone. Nothing here
  changes a zone alert, a grade, a plan or the zone forward test.
  Paper only: no order is placed. Not financial advice.
- **Tested**: `tests/test_strategies.py`, `tests/test_strategydesk.py` and `tests/test_shadow.py`, plus the tab in a
  browser (`tests/ui/smoke.cjs`).

**Install 0.19.1 before 15:10 or after 15:31**, never from 15:10 to 15:31: that window holds the 15:14 exits and
the 15:29 prices the next session's gaps are read from.

## Signals: three paper strategies at the open, and updates inside the app (0.18.0)

*Partly replaced by 0.19.0 above: the order-win fade is removed, the gap fade buys only, and the extra stocks are
gone.*

Two things were asked: put three intraday strategies from earlier research into the app, each day's candidates with
the reason, the entry, the planned exit and a running paper result after costs, plus a forward tally for each, as
display and alerts only; and a way to update the app from inside it instead of reinstalling an APK each time.

**The Signals tab** (phone: the bolt tab; computer: *Signals* above the chart). Three rules, run on the live feed:

| Strategy | When it fires | Entry | Paper exit | Research before this app |
|---|---|---|---|---|
| Auction gap fade | a liquid stock opens 2-8% from its 15:29 price the session before (3-8% for a NIFTY 50 stock), the same way as the market gap, and the company filed nothing with NSE from 15:30 to 09:07 except a fund's NAV; the day's 5 largest gaps | the pre-open auction price (an order placed 09:00-09:07): buy a gap down, sell a gap up | the 15:00-15:30 VWAP | +52.6 bps a trade after costs over 1,991 trades (2022-24), +51.4 over 1,241 (2025-26); entering at 09:15 instead lost most of it |
| Results-day short | filed *Financial Result Updates* or *Integrated Filing- Financial* with NSE from 15:30 to 09:07 and opens less than 2% from its 15:29 price; the day's 5 most traded | sell at the auction price | the 15:00-15:30 VWAP | +44.4 bps over 316 trades (2024), +56.3 over 732 (2025-26); needs an intraday short or the stock future |
| Order-win fade | filed *Bagging/Receiving of orders/contracts* with NSE from 15:30 to 09:15, and its move by the 09:16 close is more than 1 point ahead of or behind NIFTY's (both from 15:29) | fade it at the 09:16 close: sell if ahead, buy if behind | the 09:46 close | +31 to +46 bps over 51 trades since Feb 2024, with no separate test period; 09:20 in and 10:20 out also held |

These are the exact rules the research tested, given on 24 Dec 2026, with its correction that "the previous close"
means the last traded price at 15:29, for the stocks and for NIFTY alike.

- **The base is the 15:29 price.** The official close is the 15:00-15:30 average, which the research did not use.
  The app gets the 15:29 prices only by running: once the feed has streamed in the 15:29 minute it keeps each
  stock's last price before 15:30, saves them after 15:30 (`strategies/close1529.json`) and reads them the next
  morning. **If the app was not running through 15:30 the session before**, the gaps are read from the official
  close and every idea is shown but not counted; the tab says so. The same happens after a holiday the app's
  calendar does not know.
- **Liquid** here means a price of at least ₹50 and at least ₹50 crore traded the session before (when the app
  recorded it). The research also asked for a 20-day median of ₹50 crore and 60 days listed; the F&O list the app
  prices stands in for those. A stock whose split, bonus or demerger goes ex today, from the events you enter in
  Settings, is left out. The **market gap** is the median gap of those liquid stocks (at least 20 priced); the gap
  fade goes with the market's direction, not NIFTY's.
- **The VWAP exit** comes from the feed's traded value and volume: the stocks priced only for these rules now stream
  in Upstox's full mode (Upstox allows 2,000 instruments in it; the app prices about 300), and Kite's quote mode
  carries them. When a feed sent no volume, the average of the minutes' prices stands in and the row says so.
  **Brokers square off intraday (MIS) positions at about 15:15-15:20, before that window ends**: to follow the rule
  for real, use the stock future, or sell in slices from 15:00 to your broker's cut-off.
- **Costs** are the charges on a ₹2,00,000 trade plus 3 bps slippage a side, never less than the research's 17 bps a
  round trip. The app's own charge table comes to about 12 bps at that size, so the 17 bps floor is what applies.
- **An order win heard only in headlines**, with no NSE filing, is shown apart and not counted.
- **Each idea** shows why it was picked (its gap, the market's and NIFTY's, the filing with a link to it), when the
  app saw it, the entry and planned exit, and the result after costs, live while it is open.
- **The forward tally** counts each strategy's paper trades in this app: how many, how many won, the mean after
  costs with its error, and apart from those, ideas seen too late to enter as tested and nights whose filings could
  not be checked. *A few trades say little: one trade can swing by more than the whole edge.*
- **Alerts**: a new idea buzzes the phone and goes to Telegram (`/strategies`, also `/signals`); entries and exits
  arrive quietly. They skip the zone alerts' priority routing and caps, and nothing here changes a zone alert, a
  grade, a plan, the costs or the registered forward test (`tests/test_strategydesk.py` guards the imports).
- **What it needs.** The app running **from before 15:29 the session before**, through the night with the NSE filings
  source on (Settings, News), and the feed logged in **before 09:00**: the rules check the company's filings from
  15:30 to 09:07 (09:15 for order wins), and a night with a gap in the record is shown but not counted. **Upstox** sends the auction's indicative price while orders are taken;
  **Kite** sends the price only at about 09:08, after the order window shuts at 09:07, so with Kite every auction
  idea arrives too late to enter as tested (the tab says so). It prices every F&O stock for these rules (about 200
  more quotes, no chart or zone alert for them) plus up to 100 stocks you add in Settings, Signals.
- **Limits.** The research behind the numbers used the final auction price; live, the app sees the indicative price
  before the auction ends, which can differ. The order-win fade rests on 51 trades with no separate test period.
  Paper only: the app places no order. The practice feed has no
  pre-open, so it shows three made-up rows labelled EXAMPLE-A, B and C. Not financial advice.

**App updates** (Settings, App updates, in the Android app). It shows the version installed, checks this
repository's GitHub releases for a newer one (on a tap, and when the app opens at most every 6 hours, which can be
switched off), shows what is new and its size, and installs it in place on a tap.

- **Your data stays**: settings, broker logins, the journal and the forward test, because the update is signed
  with the same key as the app installed. The app checks that key before downloading, checks the download's size
  and SHA-256 against the release's `obscan-update.json`, reads the file's own key before installing, and Android
  checks the key again as it installs. A release signed with another key is refused with a plain reason, never
  installed over the app.
- **The first time**, Android asks you to allow installs from this app (the card's *Allow* button opens that
  switch). After that, Android 12 and later install without another screen; older versions show Android's own
  confirm screen.
- **Installing closes the app and stops the scanner** until you open it again; a notification says when the update
  is in. Update before 09:00 or after 15:30.
- **Releases** are tagged `obscan-v<version>` and carry the APK and `obscan-update.json`
  (`scripts/release_manifest.py` writes it and refuses an APK signed with any other key). The check asks GitHub
  only; it sends nothing about you or your trades. On a computer the card stays hidden: update with `git pull`.
- **No release is published yet**, so until one is the card says *No app release is published on GitHub yet* and
  0.18.0 is installed from the APK once more. Releases are published by `.github/workflows/obscan-release.yml`
  whenever a push changes the app's version, but only once the repository has the Actions secret
  `OBSCAN_SIGNING_KEY`: the signing key every APK since 0.4.0 carries, base64-encoded. Until then the workflow says
  so and stops. That key exists only on the machine that built the APKs; if it is lost, no later version can
  install over this one, and moving to a new key means uninstalling, which wipes settings, logins and the journal.
- **Tested**: the release choice, the update file, the link rules, the key and version decision and the hashed
  download (`UpdateCheckTest`, JVM), and the card in a browser with a stand-in for the app (`tests/ui/smoke.cjs`).
  The install itself has not been tried on a phone.

## A live tracker on every event, and why grade A needs 13:00 (0.17.0)

Two things were asked: a live tracker beside each news item, like a timer, showing whether the news was already in
the price or not; and why the grading only counts touches after 1 pm.

**The live tracker.** Under each headline on the Events tab:

- **A clock** that ticks each second from the news time: the source's own time (when NSE, the outlet or the RBI put
  it out), or when the app got it if the source gives no time or one later than the app's (*since the app got it*).
- **For the stocks the item names or may move** (up to 12 priced, the strongest 3 drawn): the move *since the news*,
  measured from the last price in the minute before it; the move in the *15 minutes before the news*; *today's*
  move; and a small line from 15 minutes before the news to an hour after (the dashed line is the news, the dot is
  now). The words say which it was: *▲ up since the news, the way the link says* (or *against the link*), *moved
  before the news, little since: maybe expected or already out*, or *no clear move before or since the news (under
  0.2%)*. The line and its colour only repeat the words and numbers.
- **The market beside them**: NIFTY since the news, so a stock that only moved with the market is not read as a
  reaction to the news.
- **News that came while the market was shut** is measured from the close before it, from the next open, with a
  countdown to the open (*market shut · opens in 2:14:09*; exchange holidays are not known to the app).
- The % on the *May move* lines is the same *since the news* figure. The numbers of the rows on screen refresh
  every 5 seconds (and as soon as scrolling stops) and the clocks every second, without redrawing the list, so an
  open line stays open and nothing moves under a finger.
- **Telegram** `/news` adds a line under each item: `live: out 4:32 · BPCL +1.00% since (15 min before +0.10%) ·
  market NIFTY +0.10%`.
- **Limits.** Only stocks on the app's price feed have a tracker (the watchlist, the indices and their members).
  The price record reaches about an hour back, so an item that came more than an hour before the app started reading
  prices says *no price from before the news*. A minute's price is its last trade, so a move inside the news minute
  counts as after the news. It reads prices: it does not say the news caused a move, or whether to trade.
- **Practice items** are made up: they are tracked from when they arrive, on the practice feed's own clock, and start
  again when the practice feed starts a new day (its warm-up replays the day before).
- **Display only**: no alert, grade, plan, cost or forward-test count reads it (`tests/test_news.py` now covers
  `obscan/newstrack.py` too).

**Why 13:00.** In the study that set the grades (*Setup grade* below: 18,394 first touches, each half of the year
judged on its own), a touch from 13:00 did about three times better than a morning touch in both halves (+0.129R and
+0.118R against +0.039R and +0.042R, edge over random entries, before costs). Checked again on the 19,698 plan
touches from stocks and years the rule was not set on, all grades, before costs, errors clustered by day and by
stock:

| The touch came | Mean R before costs | ± | Touches |
|---|---|---|---|
| 09:15-10:00 | −0.001 | 0.021 | 4,336 |
| 10:00-11:00 | +0.032 | 0.023 | 2,978 |
| 11:00-12:00 | +0.066 | 0.028 | 2,662 |
| 12:00-13:00 | +0.113 | 0.027 | 2,612 |
| 13:00-14:00 | +0.076 | 0.033 | 2,612 |
| 14:00-15:00 | +0.102 | 0.029 | 2,701 |
| 15:00-15:30 | +0.049 | 0.018 | 1,797 |
| **Before 13:00** | **+0.044** | 0.014 | 12,545 |
| **From 13:00** | **+0.080** | 0.018 | 7,153 |

- The afternoon still comes out ahead, by less: +0.036R (±0.022, under twice its error); measured as edge over
  random entries at the same stock and minute, +0.053R (±0.022). By sample: held-out stocks in the design year
  +0.026 (±0.030), held-out stocks in the year before +0.055 (±0.034), the design stocks in the year before about
  zero. A lean, not a law.
- 13:00 is a round line, not a switch: 12:00 to 13:00 did as well as the afternoon, and the first 45 minutes did
  worst. A likely reason, not tested: the morning is still settling the overnight news and the opening gap, so zones
  get run over; by midday the day's range and VWAP are set.
- **The line stays at 13:00.** Moving it after seeing these numbers would fit the rule to the past, and the forward
  test checks the rule as it was registered. A morning setup can still be grade B, never A.
- In the app: **? → Grades → Why 13:00?** (a bar for each hour, before and from 13:00 marked in words), the
  *Afternoon* check's text, and Telegram `/grades why`. All of it is before costs: after costs grade A lost money
  (about −₹246 per ₹1,000 risked in futures and −₹204 in cash).

## Grades in plain words, and the Events tab (0.16.0)

Two things were asked: the grades were explained nowhere in the app, and the news tab should bring real-time news
from every kind of source, at any hour, saying which sectors and stocks each item may move.

**Grades.** The rule that sets a grade is unchanged (a test reads every new explanation back against
`insights.grade_of`, for every combination of checks). What is new is that the app says what a grade means wherever
it shows one:

- **? → Grades** (also *What A, B, C mean* above the setups, and a tap on the grade of a stock's card) opens one
  sheet: what each grade asks for, in plain words; what it made before costs, in rupees for every ₹1,000 risked
  (A about +₹146 over 2,857 past trades, B +₹47 over 4,551, C +₹41 over 12,290); what grade A came to after costs
  (about −₹246 per ₹1,000 risked in futures and −₹204 in cash; options between −₹110 and −₹10 at a 1% spread); the
  five checks by name (*Afternoon*, *Fast zone*, *VWAP side*, *Room to run*, *First touch*); what R is; the tiers.
- Opened from a stock's card, it starts with *This setup: grade B*, one sentence on why (*2 of the 3 core checks,
  but before 13:00 (A needs the afternoon), so grade B.*) and each check passed or failed. The card's chip reads
  *Grade B · middle of 3*, and the card's *Why grade B* gives the same sentence under its checks.
- Every grade letter in a list says what it means when pressed and held.
- Telegram: `/grades` sends the sheet, and the plain line of every plan alert ends *Grade A is the top of three: a
  ranking, not a buy signal (/grades).*

**The Events tab** (was News) reads 21 sources in five groups, straight from the phone, day and night:

| Group | Sources (read every) |
|---|---|
| Exchange filings | NSE filings (30 s) |
| Markets | ET Markets (1 min), Business Standard (2 min), CNBC-TV18 (2 min), Mint (1 min), BusinessLine (2 min), NDTV Profit (2 min), Business Today (3 min), GDELT (5 min) |
| Economy and policy | ET Economy (2 min), BS Economy (2 min), Mint Economy (5 min), BusinessLine Economy (5 min), RBI press releases (2 min; not routine auctions and money-market notes) |
| Companies and industry | ET Industry (2 min), BS Companies (2 min), Mint Companies (3 min), BusinessLine Companies (3 min) |
| World | US Federal Reserve (2 min; rate decisions, statements and minutes only), BBC Business (5 min), OilPrice.com (5 min) |

- **At any hour.** From 23:00 to 07:00 the Indian sources are read five times less often and the world sources at
  full pace: the Fed decides around midnight Indian time and crude trades while India sleeps. Each row says when it
  came: *Before the open*, *Market hours*, *After the close*, *Overnight* or *Weekend*.
- **May move.** The sectors and F&O stocks an item may move, which way and why, in three kinds of link, strongest
  first. *Named*: the item names the stock; when the wording is an order win, a downgrade, profit up or down or an
  FDA warning letter, the link gives the usual direction. *Theme*: the item is about something a group of stocks
  depends on; 45 themes (crude oil, the rupee, Indian and US rates, inflation, the monsoon, steel, gold, tariffs, US
  visas, the F&O rules and more), each written down with the group's usual direction and its reason, and when the
  headline says which way the theme moved (*crude falls 3%*) the link says *likely helped* or *likely hurt*. *Same
  sector*: results or big news at one bank, IT company, carmaker or drugmaker often move its peers the same way, less
  strongly. Theme and sector links are **textbook links, not tested by the app**, and each one says so.
- **The reaction beside the news.** Next to each stock, its move since the app recorded the item (within the hour)
  or on the day, so the market's answer is in front of you before you act. *Reaches your watchlist* names the
  watched stocks an item touches.
- A strip of sectors above the list filters by sector; the filters are *All*, *Stocks*, *Watchlist* and *Filings*.
  The same story from several outlets is shown once, with *Also from …* and how much later it came there.
- **How often there is a link.** Of 536 headlines read from 14 of the 21 sources at 06:29 on 24 Dec 2026 (repeats
  removed), 170 (32%) got one: economy and policy 48%, companies 27%, markets 25%, world 13%. The others show the
  headline and its times only. No link does not mean no effect: the app has no rule for that item.
- **Data.** With every source on, about 90 MB a day; Settings → *Events (news)* shows each source's share.
- **Display only**, as before: no alert, grade, plan, cost or forward-test count reads it (`tests/test_news.py`
  checks that none of the modules behind them imports the news code).

## Is the news early enough to trade? (0.15.0)

Two things were asked: test whether reading a company's results the moment they are filed, and trading at
minute 2, pays after costs; and show on the phone, for every headline, whether it arrived before the price moved.

**Test 1: trade the results filing's own numbers at minute 2. Rejected.**

- *Data.* Every results filing made in market hours (09:15-14:55, weekdays) by an F&O stock in a public record of
  526,846 NSE announcements timed to the second (1 Feb 2024 to 23 Dec 2026; the last results filing in it fell on
  13 Nov 2026): 714 stock-days (2024: 213, 2025: 224, 2026: 277). The filing PDFs were downloaded from NSE, turned
  into text (pdftotext) and parsed for this quarter's profit and revenue against the same quarter a year earlier
  (consolidated, or standalone for banks). Only filings out within 60 s of the first one counted as known at entry. 547 stock-days had a readable
  profit figure; 539 of those also had 1-minute prices (Upstox's public candles): 155 in 2024, 384 in 2025-26.
- *Trade.* Enter at the open of the first minute starting 2 minutes after the filing, exit 30 minutes after it.
  Costs: the app's cash charges at Rs 10 lakh (4.0 bps a round trip) plus slippage of 3 bps a side on Nifty 50
  stocks and 5 bps on the rest, 13.1 bps a round trip on average. A rule was chosen on 2024 among 32 (profit growth
  above 0, 10, 20 or 30%; revenue agreeing or not; long only or both ways; with or without the first two minutes'
  move agreeing) and checked on 2025-26.
- *Result.* The best 2024 rule (profit up more than 30% on the year, buy): +26.4 bps a trade after costs on 62
  trades (t 0.92, not significant even where it was chosen); on 2025-26 **−9.7 bps on 138 trades** (t −0.63, 51% hit;
  −18.7 bps with double slippage). Buying or selling in the direction of the first two minutes lost too: −36.7 bps
  (2024, t −2.17) and −13.5 bps (2025-26) a trade.
- *Why.* The numbers do move the price, inside the first two minutes, before a person could open the PDF: stocks
  whose profit rose more than 30% gained 36 bps on average in the first two minutes, those whose profit fell more
  than 30% lost 21 bps. After minute 2 the link is gone: the rank correlation between profit growth and the next 28
  minutes was 0.12 in 2024 and **0.008 in 2025-26**, and the direction of profit growth matched the minute-2-to-30
  move 49% and 52% of the time. Those moves are large (median 1.0% either way) but they follow what the market
  expected, which no filing contains, not the year-on-year change.
- *Limits.* Year-on-year profit is a crude reading of a result; analysts' estimates (what the surprise is measured
  against) are not free. 167 of the 714 stock-days had no profit figure readable by minute 1 (scanned pages, unusual layouts). BSE Ltd was left out
  by the filter that removed index underlyings. The scripts and data stayed in the working folder of this session.

**On the phone: three more outlets, and the price around every headline**

- The News tab now also reads CNBC-TV18, Mint and BusinessLine (see the table below), and tags every F&O stock by
  the names headlines use (218 stocks, `obscan/stocknames.py`), with guards so *Reserve Bank of India* is not Bank of
  India, *City Union Bank* is not Union Bank and *SBI Securities* is not SBI.
- In market hours, a row that names a stock or an index shows its price **2 minutes before the app recorded the item
  and 30 minutes after**, once the 30 minutes are up: *news came first* (it moved 0.2% or more and at least half the
  move came after the app got the item), *price moved first*, or *no real move*; and *from minute 2*, what was left
  to a fast trade, against a round trip's costs at your trade value (it does not say which way to trade).
- Each source shows, over the last 7 days, how many tags were checked, how many moved, in how many the news came
  first, and in how many enough was left after costs. Telegram `/news` adds the same lines.
- Prices come from the app's own feed, so only what it already prices is checked: your watchlist and, with *Index
  drivers: also price each index's other members* on (the default), the members of the indices on it. A tag that is not on the feed says so. Each
  price is the last tick of its minute, so a move in the same minute as the item counts as before it: the check can
  only understate how often the news came first.
  Nothing is checked while the market is shut, for practice news, or for items already out when the app began
  reading. The checks are kept for 7 days on the device.
- Like the rest of the tab, this is observation only: no alert, grade, plan, cost or forward-test count reads it
  (`tests/test_news.py` follows every import from the alert path).

## Events: news from every source, timed to the second (0.14.0, 0.16.0)

The **Events** tab (second on the phone; *Market | Events | …* above the left column on a computer; called News
before 0.16.0) lists NSE company filings and news from 21 sources as they arrive, with what each may move (see
*Grades in plain words, and the Events tab* above). Every row carries three times, Indian time, to the second:

| On the row | What it is |
|---|---|
| **NSE published**, **Published** or **GDELT saw** | the source's own time: when NSE put the filing on its announcements feed, the outlet's own time on its feed, or when the GDELT project's crawler first saw the story |
| **App recorded** | when the source's reply reached this app, stamped by this device's clock in the thread that read it, before the app did anything else with it |
| **Gap** | recorded minus the source's time: the source's delay in listing the item plus up to one read of this app |

An NSE filing also shows **Filed**: the time stamped in its attachment's file name (`SYMBOL_ddmmyyyyHHMMSS_…`), and
how long before NSE's published time that was. On the feed read in the early hours of 24 Dec 2026, four filings
were stamped 3 s, 25 s, 4 m 00 s and 4 m 47 s before NSE published them.

| Source | Read from | Every | Its time |
|---|---|---|---|
| NSE filings | NSE's online-announcements RSS feed | 30 s | NSE published (Indian time, to the second) |
| ET Markets | The Economic Times markets RSS feed | 1 min | Published (the outlet's own, to the second) |
| Business Standard | Business Standard markets RSS feed | 2 min | Published |
| CNBC-TV18 | CNBC-TV18 market RSS feed | 2 min | Published |
| Mint | Mint markets RSS feed | 1 min | Published |
| BusinessLine | The Hindu BusinessLine markets RSS feed | 2 min | Published |
| GDELT | GDELT DOC API: Indian sources in English naming the Sensex, the Nifty, the stock market, SEBI or the Reserve Bank | 5 min | GDELT saw (in 15-minute batches, not the publisher's time) |

From 23:00 to 07:00 each Indian source is read five times less often; the world sources keep their pace. Each feed is read straight from the phone (or the
computer running the server), with no account and no server of ours in between. A read sends back the feed's ETag
and Last-Modified, so a feed that has not changed answers *304 Not Modified* with no body; NSE's, ET's and Business
Standard's feeds were checked to do so. CNBC-TV18, Mint and BusinessLine do not: each read sends the whole feed,
about 47, 9 and 11 KB compressed (24 Dec 2026): roughly 25, 10 and 6 MB over a whole day (from 23:00 to 07:00
the Indian sources are read five times less often). The sources added in 0.16.0 are listed above, with how often
each is read; with all 21 on, expect about 90 MB a day. **Settings → Events (news)** turns the tab off or picks
the sources.

**What the gap measures, and what it does not**

- Items already out when the app began reading a source (when the app started, when the source was switched on,
  or after a break longer than two reads plus a minute, such as the phone losing its network) are marked *already
  out when the app began reading*. Their gap is time the app was not reading, so each source's *typical gap* (the
  median over today's other items) leaves them out. A restart never re-times an item already recorded: items are
  kept for seven days and the last three days are shown again with their first times.
- The ruler is this device's clock: one that runs fast or slow shifts every gap by the same amount, so keep the
  phone's automatic time on.
- NSE rewrites its feed about once a minute and the app reads it every 30 s, so an NSE gap of up to about 90 s is
  normal even when nothing is wrong.
- GDELT's time is its crawler's, in 15-minute batches, so a GDELT gap is mostly GDELT's own delay. GDELT could not
  be reached from the cloud machine this was built on: its reader is tested against the documented format only.
  The phone uses its own connection.

**Tags.** A row naming an index, an F&O stock or a watched stock (by symbol or company name) is tagged, with the stock's estimated
weight in each index. *Bank Nifty* is not tagged NIFTY, *Vedanta Aluminium* is not Vedanta, *SBI Life* is not SBI.
*Watchlist* lists only those rows, and on the phone the tab shows a dot when a fresh one arrives while you are on
another tab.

**It changes nothing else.** No alert, grade, plan, cost or forward-test count reads the news: a test checks that
none of the modules behind them imports the news code, even indirectly, and the tab says *Shown as it arrives, day
and night. May move links are textbook, not tested: check the live % before acting. It changes no alert, grade or
plan.* By the time news reaches any app the market has often moved: use it to see why
something is moving, not as a signal.

On the phone the tab reads the real sources whenever news is on in Settings, practice prices or not. `obscan serve`
does the same with the saved feed; with `--feed sim` or `--feed replay` it shows made-up items instead, each titled
*Practice sample:* under *Practice: made-up sample items, not real news.* `--news live|sample|off|settings` chooses
explicitly. In Telegram, `/news` lists the latest ten and `/news SBIN` one symbol's.

## What you see

**The top bar** shows the exchange time of the latest price and whether the market is open, the data source
(**PRACTICE DATA** in amber on the simulator or a replay; the broker and *LIVE* otherwise; red with the reason
when the feed fails), market breadth, a **data-health** chip (*Data OK*, *2 gaps*, *Clock skew*, *Feed error*:
tap it for the feed, exchange-clock offset, stale prices, gaps, corporate-action jumps found in the warm-up,
the warm-up cache, the option watch, the configuration hash, the index-weights version and the journal schema),
**Evidence**, **Settings** and **?** (the guide). Anything with a hover hint shows it on a phone too: press and hold
it.

**On a phone** (0.13.0) the top bar names the tab you are on and says in one line what it is for, as a broker
app's screens do:

| Tab | The line under its name |
|---|---|
| Market | The market and your watchlist, right now |
| Events | News from every source, and what it may move |
| Flow | Where today's money is going, not a signal |
| Board | Setups near a zone, with option and costs |
| Chart | Price chart with buyer and seller zones |
| Alerts | Today's alerts and how the plans did |
| Research | How finished plan trades turned out |

Next to the name are the PRACTICE or LIVE pill, **Settings** and **?** (the guide, open at the tab you are on). The
pill is never cut: on a narrow phone the icons narrow first. Under the bar, at all times, a **data line** starts
with the exchange clock and says the data-health chip's news in words (*10:41:07 · Data OK · 0 gaps in 30 min · 0
corporate-action cuts today*, plus large gaps to check and stale prices); tap it for the details. When it does not
fit on one line it wraps between its parts, never inside one, so a warning at its end is never cut. Breadth heads
the Market tab (*Stocks up vs down today*, with its bar), and the Flow, Board and Research tabs drop the heading the
bar already shows. Cards sit on the page colour without outlines, and the watchlist and the setups are lists, one
row per stock: name and state on the left, the day's line in the middle, price and change on the right (below 375 px
the day's line steps aside so the names fit). The guide's *Start here* explains each part of the bar. The layout is
the phone's own; the tabs, their names and everything they show are as before.

**The fitness banner** under it is always there and cannot be closed, on every screen: *Paper only: negative after
costs (estimate)*, and on a computer the statement above. A phone keeps the verdict on one line; **Why** opens the
statement and the *Evidence* link under it. *Evidence* opens the numbers: edge by grade with two-way standard
errors, grade A sample by sample, grade A after costs at three spreads, the option sensitivity grid and the
random-volatility means, the card's level against the tested 2R, grade A by half-year, and the forward test: its
rules, what it can and cannot show, and where it stands.

**The market screen** answers "where is the action?" in one glance, live:

- **Indices** first: NIFTY, SENSEX, BANKNIFTY, BANKEX, FINNIFTY and MIDCPNIFTY with price, day change, structure
  direction, a sparkline and an **EXPIRY** tag on the day its options expire. Under each, a bar shows how much of
  the index's weight is rising. Tap one for its context card: direction, the nearest support and resistance
  zones (or the band where they overlap), day range, the last sweep or break, and what is moving it (see
  *Index drivers*). Indices get **no grade and no trade plan** (see *Indices* for why).
- **Today's calendar**: the expiries (NSE on Tuesdays, BSE on Thursdays) and the events you entered in Settings
  (results, policy days), with the next week's events.
- **Sector chips**, strongest first. Tap one to filter everything below.
- **Since the open**: every stock's move from 09:15 as a line. The three strongest and weakest are coloured and
  named; the rest are grey context; NIFTY is the dashed reference. The **grade-A window, 13:00-15:00**, is shaded
  (grade A needs 13:00; plans after 15:00 rarely run before the square-off). Hover for a readout; tap a line to
  open that stock.
- **Setups now**: the stocks with an A or B setup in or near their zone: side and option type, state, entry,
  stop and the 2R target, and on the right **what is left after the costs of the instrument you trade** (an
  estimate; amber only above the margin of error, +0.03R, and even then unproven). Options show *not priced* until the
  option watch has a quote.
- **Tiles** for every stock (rows of one list on a phone), sortable by strongest, best setup or weakest: price,
  % change, sparkline, grade, state (*in zone*, *near zone*, *extended*, *caution*...) and the room to the next
  level in R (grade A needs 2R; the plan itself exits at 2R). Tiles glide to their new place when the ranking
  changes but stay put while you touch or scroll. A tile with no price for two minutes in market hours fades and
  says how old its price is.

**The decision card** (tap any stock; on a phone it slides up from the bottom):

- Price and move, bias, **grade A/B/C** and state, rank by strength, and its weight in each index with the points
  it added or took away today.
- One sentence that says what to do, e.g. *"0.32% from 5m demand 787.80-789.40. Wait for the pullback;
  stop 787.64, target 792.92 (2R, as tested); next level 794.20 (1:2.7)."* The target is always the fixed 2R
  the backtest measured; the next structural level is shown as context.
- **Notices** when they apply: an event today (the backtest never saw event days), the option expiring today
  (gamma and the pin strike), a thin option (spread above your limit), a liquidity flag (turnover under ₹100
  crore a day, or a tick of 2 bps or more of the price: information only, the backtest did not test it), and a
  breadth note when the trade runs against most of the market (context only: breadth does not change the grade).
- **After costs**: costs in R and the expected result for options, futures and cash, with your instrument marked.
  Expected = the grade's measured edge less this plan's costs; the footnote gives the edge's standard error, the
  stop width in bps and how much one point of implied volatility moves the option. Labelled an estimate
  everywhere. The badge reads *Negative after costs*, *No clear edge after costs* (zero to +0.03R, within the
  margin of error) or, only above that, *Covers costs here (est., unproven)*.
- **Plan**: a price ladder (stop, zone, entry, now, the 2R target, the next level) and the numbers (the 2R
  target, the next level and how many R away it is, risk in % and bps, VWAP, day range, zone quality, CE or PE); **Why grade X**: which checks pass, with what each grade measured.
- **In option terms**: the nearest-to-the-money and one-out contracts priced at the plan's entry, stop and target,
  with spread, risk per lot and costs in R (see *Option overlay*). **Index impact**: what the stock reaching its
  target or stop would do to each index it is in, in points (see *Stock to index*).

**The index card** adds **What it takes**: for each heavyweight, how far it alone would have to move to shift the
index by a set number of points, and whether it is sitting at a zone that could support or cap it. Its **Option
levels** (tap *Read levels*) show the walls, max pain, the straddle and on expiry day the pin, labelled *levels,
not a plan* and *not a tested signal on indices*: an index never gets an entry, a stop or a target, in any form
(see *Flow*).

**The Events tab** (after Market) lists NSE filings and news from 21 sources (markets, economy and policy,
companies, world) as they arrive, day and night, each with the source's own time, the time the app recorded it and
the gap between them, to the second, the sectors and stocks it may move, and a live tracker: a clock since the
news and each linked stock's move since it (0.17.0); see *Events*.

**The Flow tab** (between Events and the chart on the phone; *Market | Events | Flow* above the left column on the desktop)
says where today's money is going and what it does to each index: stocks by traded value with relative volume,
delta and heavy minutes, each index's move split into its top five and the rest, the option levels around the
money, India VIX against its past year, and a risk strip. All of it is description: see *Flow* for each number,
how it was tested where it could be, and why none of it changes an alert.

**The Board and Research tabs** (*Signals | Events | Market | Flow | Board | Research* above the left column on the
desktop; on the phone they sit under Zones, with Chart and Alerts) are research instruments, not signals. The
Board lists today's plan touches and the stocks near their zones, each with the option a plan would use, its
after-costs verdict and the forward test's clock (*Enter by* one minute after the touch, *Exit by* the stop, the 2R
target, 120 minutes or 15:25). Research takes every finished plan trade apart and slices the results by grade, stop
width, time, IV, spread, expiry day, side, stock and sector, with standard errors, a random-entry control and a
count of the verdicts chance alone would give. See *Board and Research*.

**Alerts** (the right-hand column; a tab on the phone) lists alerts by tier, each with why it got that tier and
whether it went to the phone, desktop or Telegram (or was held back, and why); digests of held-back alerts
appear as their own rows. *Priority* shows critical, high and digests; *All* shows everything. Each row has *Seen*,
*Snooze 1h* and *Mute today*. A grade-A plan also carries your risk profile's verdict (its exit and limits, or why it
skips the plan) and *Every factor*: the 32 factors behind it, opened in place (*Risk profiles*). Above the list: the app's own record of how its plan alerts ended, by grade
(practice and real trades are kept apart), and the **forward test**: real grade-A trades in your instrument after
costs, counted toward its next look.

## Ways to run it

| Where | What runs where | Alerts |
|-------|-----------------|--------|
| **Android app** (`android/`) | Everything on the phone: the scanner runs in a background service, the screen is the same UI as the desktop. No PC or server. | Phone notifications, plus Telegram if enabled |
| **Telegram bot** | Inside the Android app, or headless with `obscan bot` (on a PC, a server, or the phone itself under Termux) | Telegram messages; commands like `/picks`, `/near` and `/zones SBIN` |
| **Desktop browser** | `obscan serve` on your PC, UI at `http://127.0.0.1:8000` | Browser notifications (turn on in Settings) |

All three use the same Python engine and the same settings, and they support **Upstox** and
**Zerodha Kite** for live data. The simulator works with no account at all. Every alert goes through the same
priority rules (see *Priority updates*), so by default only critical and high alerts make a sound anywhere.

## Android app

<img src="docs/phone.png" alt="obscan 0.9.0 on a phone (practice data): fitness banner, data line, index tiles, sector chips, the since-the-open chart, and the Market, Flow, Chart and Alerts tabs" width="260" align="right">

**Get the APK.** Either run the *obscan Android APK* workflow from the repository's Actions tab
(it shows up once the workflow file is on the default branch) and download the artifact, or build
locally with Android Studio or the Android SDK:

```bash
cd orderblock-scanner/android
./gradlew assembleDebug        # needs JDK 17+, Python 3.13 on PATH, Android SDK (platform 36)
# -> app/build/outputs/apk/debug/app-debug.apk
```

Install it by opening the APK on the phone (allow "install unknown apps" for your file manager).
It needs Android 7.0+ on a 64-bit phone (almost every phone since 2017). From 0.18.0 the app updates itself:
*⚙ Settings → App updates* (see *Signals ... and updates inside the app* above).

**First run.** Open *⚙ Settings*:

1. Pick **Upstox** or **Zerodha Kite**, enter the API key and secret (see *Broker setup*), tap **Save**.
2. Tap **Log in**. The broker's own login page opens inside the app. The app catches the redirect
   and exchanges the code itself. **Do this every trading morning**: Upstox tokens expire at
   03:30 and Kite tokens at 06:00.
3. Allow notifications, and allow the app to ignore battery optimisation when asked. Without that,
   Android may freeze the scanner when the screen is off.
4. On most phones sold in India that is not enough. In the phone's own settings for the app, allow
   **autostart** (Xiaomi/Redmi/POCO: *Autostart*; Oppo/Realme/OnePlus: *Allow auto launch* and *Allow background
   activity*; Vivo/iQOO: *Background power consumption*; Samsung: keep it out of *Sleeping apps*) and set battery
   to **No restrictions** / **Unrestricted**. These skins stop background apps that stock Android would keep, and
   the app cannot change them for you. Keep the Telegram bot on as a second channel until you have seen the phone
   alert through a whole session with the screen off.

While it runs you'll see an ongoing "obscan" notification with the feed status and a *Stop scanner*
button. Back closes the screen but keeps scanning; *Stop scanner* ends it until the next trading day's 08:30, when
Auto-run (0.22.0) starts it again.

**How it works.** A Kotlin shell (`android/app/src/main/java/com/obscan/app/`) runs the Python
package through [Chaquopy](https://chaquo.com/chaquopy/). The engine lives in a foreground service
with a partial wake lock. The WebView loads the bundled UI and talks to Python over a JS bridge,
not a network port. Settings live in app-private storage with backups switched off; API secrets and
access tokens are additionally encrypted with an AES key held in the Android Keystore, which never leaves it.

**Status.** Version 0.22.0. The APK builds (about 40 MB: Python 3.13 for arm64 phones and x86_64 emulators)
with no Android lint errors. The phone's Back button closes the decision card first, then returns to the
market screen, then leaves the app (the scanner keeps running). Only critical and high alerts make a sound;
the rest arrive silently. Three parts are tested: the login-redirect detection and the Keystore vault for
broker secrets (JVM unit tests), and the bundled Python engine, which runs without any web framework exactly as
packaged. The app has **not** been
run on a phone or emulator yet, so expect small fixes on first launch. It is signed with a debug key: fine
for installing yourself, not for publishing. An update installs over the old app only if it was built with
the same debug key (the same machine). Every APK from 0.4.0 on was signed with one such key, kept only on the
machine that built them; in-app updates keep working only while new releases are signed with it.

## Broker setup

**Upstox.** Create an app in the Upstox developer console. Set its redirect URL to exactly
`https://127.0.0.1/obscan-login` (or put your own in Settings; they must match). Copy the API key and secret.

**Zerodha Kite.** You need a Kite Connect app with market-data access (a paid subscription) from
developers.kite.trade. Set the redirect URL to `https://127.0.0.1/obscan-login`.

**Indices.** Type `NIFTY`, `SENSEX`, `BANKNIFTY`, `BANKEX`, `FINNIFTY` or `MIDCPNIFTY` (or their long names, like
`Nifty 50` or `NIFTY MID SELECT`). Each broker gets its own key: `NSE_INDEX|Nifty 50` / `BSE_INDEX|SENSEX` on Upstox,
`NSE:NIFTY 50` / `BSE:SENSEX` on Kite, checked against both brokers' instrument lists. The six are in the default list.
If you saved settings in an earlier version without changing the symbols, they are added for you; if you edited the
list, add them in Settings. An index has no traded volume, so it has no VWAP and its zones score without the volume
points. If you want volume, add the future as well (`NFO:NIFTY26DECFUT` on Kite).

**Symbols.** The default list is the six indices plus 47 liquid F&O stocks across banks, IT, auto, metals, energy, FMCG, pharma,
capital goods and more, so the market screen has something to rank. More symbols means more data on a
phone; trim the list in Settings if the app feels slow. Plain NSE names (`RELIANCE, SBIN, TMPV`). Upstox also accepts instrument keys such as
`NSE_INDEX|Nifty 50`; Kite accepts `NFO:NIFTY26DECFUT`. TATAMOTORS no longer trades under that name;
use TMPV. Prefer **spot** for structure: real volume, no expiry roll.

The adapters use the brokers' documented REST and WebSocket APIs directly, without their SDKs. Upstox's
protobuf frames are decoded by field number; this was checked against Google's protobuf library using
Upstox's published schema. Kite's binary packets follow the official client byte for byte. Neither has
been run against a live account yet.

## Telegram bot

1. In Telegram, talk to **@BotFather** → `/newbot` → copy the token.
2. Send `/start` to your new bot.
3. In Settings (app or desktop) paste the token, tap **Detect chat**, tick *Send alerts to Telegram*, then **Save**.
   On the command line: `obscan config set telegram.bot_token` (prompts, hidden), then `obscan telegram-detect`,
   then `obscan config set telegram.chat_id=<id> telegram.enabled=true`.

Alerts are batched every few seconds and pass the priority rules first (see *Priority updates*). Telegram has
its own level (default *high and up*), so the chat gets grade-A plan touches and stops on grade-A plans, not every
zone event; set it to *medium* to add PDH/PDL breakouts on indices and heavyweights (tested: not a signal). `/start` and `/help` begin with the fitness statement. Zone touches on an **index** are always *low* (they lost
money in the backtest). Alerts from the simulator or a replay start with **[Practice]**. The bot answers only
your chat id.

| Command | |
|---|---|
| `/picks` | the indices, breadth, then the best stock setups with grade, entry, stop and target |
| `/drivers BANKNIFTY` | what is moving an index: points by stock and sector, breadth, concentration (add `15m` for the last 15 minutes) |
| `/status` | feed state and any problem (e.g. expired login) |
| `/near` | symbols trading in or near a zone |
| `/zones SBIN` | the nearest active zones for one symbol |
| `/flip BANKNIFTY 100` | how far each heavyweight alone would have to move to shift the index 100 points, and which sit at a zone |
| `/option SBIN` | a stock's plan in option terms: contract, spread, risk per lot, costs in R, edge minus costs (on an index it answers with `/chain`) |
| `/chain NIFTY`, `/chain SBIN` | option levels: open interest and its change, walls, max pain, the straddle, the expiry-day pin (levels, not a plan) |
| `/flow`, `/flow BANKNIFTY` | where today's money is going and what moved the index (description, not a signal) |
| `/board` | today's plan touches and the stocks near their zones: class, option, after-costs verdict, enter-by and exit-by (research, not a signal) |
| `/review` | research: the banner, finished plan trades by grade against the random-entry control, the chance line, the latest trades |
| `/priority` | today's critical and high alerts |
| `/digest` | alerts held back by the cooldown or the hourly cap |
| `/level high` | which tiers reach this chat (critical, high, medium, low) |
| `/profile`, `/profile careful` | your risk profile and the three choices with their measured records; or switch (until the app restarts; Settings keeps it). A profile's day is kept across switches |
| `/factors SBIN` | every factor behind the stock's last grade-A plan: what decides it, the tested context, what is not measured |
| `/record` | how the app's plan alerts have actually done, by grade, and where the forward test stands |
| `/events` | today's expiries and events, and the next week's events (enter events in Settings) |
| `/news`, `/news SBIN` | the latest events from every source, each with the source's time, when the app got it, the gap and the sectors and stocks it may move (display only) |
| `/grades` | what grade A, B and C mean, in plain words and rupees per ₹1,000 risked |
| `/mute 30`, `/mute SBIN 60`, `/unmute` | pause everything, or one symbol |

**Telegram without the app.** `obscan bot` runs the scanner headless with Telegram as the only
interface. To keep everything on the phone without the APK, run it in Termux:
`pkg install python git`, clone this repository, `pip install -e ./orderblock-scanner`, then `obscan login upstox`
and `obscan bot`. Termux also needs the battery-optimisation exemption to stay awake.

## Desktop

```bash
cd orderblock-scanner
pip install -e .[dev]          # Python 3.11+
obscan serve                   # simulator until you log in to a broker → http://127.0.0.1:8000
obscan login upstox            # daily; or use Settings in the UI
pytest --cov                   # 314 tests, ~98% coverage
node tests/ui/smoke.cjs        # UI smoke test in a real browser, desktop and phone sizes (needs Playwright)
```

Other feeds: `obscan serve --feed replay --csv RELIANCE=reliance_1m.csv` (1-minute
`timestamp,open,high,low,close,volume[,oi]`, naive times read as IST). `obscan fetch --symbols RELIANCE,SBIN --months 6`
downloads real 1-minute NSE history from Upstox's public candle API (no login needed).

Settings live in `~/.obscan/settings.json` (file mode 600; move it with `OBSCAN_HOME`). API secrets can come from
`UPSTOX_API_SECRET` / `KITE_API_SECRET` instead, so they never touch the disk. The server binds to 127.0.0.1 and has
no login; instead it refuses requests with a foreign `Host` header and any POST that is not same-origin JSON, so
another website open in your browser can't change your settings.

## Does it work? Real backtest

**Data note (0.10.1).** From August to 4 December 2026 Upstox's 1-minute archive ends each stock's day on NSE's
closing-auction print, not on ordinary trading. Rerun without it, the held-out year's grade A moved from +0.121R to
+0.119R (*Checked against NSE's own record*); the figures below stand within their errors.

`obscan evaluate` simulates the textbook trade on every **first touch** of a zone: entry at the proximal
edge, stop just beyond the distal edge, a fixed R target, exit at 120 minutes or 15:25. It compares that
with **the same trade taken at random bars at the same time of day**.

Run on real data: 16 liquid F&O stocks, 1-minute bars, Dec 2025 - Dec 2026 (1.53 million bars, fetched with
`obscan fetch`), default settings, 5m and 15m zones:

| Target | Zone trades (n = 18,394) | Random entries (n = 183,940) | Edge |
|--------|--------------------------|------------------------------|------|
| 1R | win 52.8%, **+0.061R** ± 0.007 | win 47.6%, −0.006R ± 0.002 | **+0.066R ± 0.007** |
| 2R | win 42.4%, **+0.076R** ± 0.009 | win 38.3%, +0.001R ± 0.003 | **+0.075R ± 0.009** |

What that means:

- **There is a real but small edge.** Positive in all 13 months at both targets. About 0.07R a trade
  means that with ₹1,000 risked per trade you'd expect about ₹70, **before costs and slippage**, which are
  not modelled and can eat most of it. Fills at the exact zone edge are optimistic.
- **The score barely separates good zones from bad.** At 1R the 70-100 bucket (+0.066R) does no better than
  0-40 (+0.062R). At 2R the top bucket is a little better (+0.098R ± 0.030), but within noise. Treat the score
  as a description of the zone, not a ranking, until the weights are refit.
- **5-minute zones beat 15-minute zones** (+0.088R vs +0.040R at 2R), and **supply beat demand**
  (+0.098R vs +0.053R) in this period.
- These are trades **on the underlying**. A bought option also pays theta and IV, so the same signal
  can lose money on premium; see below.

Check it on your own symbols: `obscan evaluate --dir data --rr 2`. The control `obscan evaluate --profile random_walk`
must show no edge, and does (+0.001R ± 0.042).

### Re-measured for 0.6.0: live timing, costs, stocks it never saw

An outside review found three ways the numbers above flatter the app, and they were all fair:

1. **The fill.** Entry at the exact zone edge assumes a limit order sitting there. The app alerts at the close of
   the minute that touched the zone, so the honest entry is that close (`--entry close`).
2. **The sample.** The grade was built on the same 16 stocks it was then scored on.
3. **The error bars.** Touches on the same day move together, so standard errors are now clustered by day
   (all ± in this section and in the tools' output).

Rerun with `--entry close`, and on **102 other F&O stocks** (9.8 million one-minute bars, same 13 months, none of
the original 16):

| Test | Original 16 stocks | 102 held-out stocks |
|---|---|---|
| Every first touch, edge fill (the table above) | +0.075R ± 0.010 | |
| Every first touch, **close fill** | +0.010R ± 0.010 (no edge) | +0.016R ± 0.005 |
| **Plan touches** (the card names the touched zone; bias filter applies), close fill, 2R target: grade **A** | +0.247R ± 0.090 (n = 176) | **+0.121R ± 0.036** (n = 1,433) |
| same, grade **B** | +0.109R | +0.009R (no edge) |
| same, grade **C** | +0.024R | +0.032R |
| Grade A with the card's own first target | +0.311R | +0.092R ± 0.044 |

- **Grade A survives** on stocks it never saw, in both halves of the year (+0.111R and +0.134R), at about a third
  less than in-sample. B does not, so B no longer interrupts you (see *Priority updates*).
- **Everything else is roughly break-even at the live fill.** The plan's bias filter and entry-zone choice lift
  plain touches from +0.013R to about +0.04R; the A rules do the rest.
- **The zone score ranks nothing.** On held-out stocks the 70-100 score band is −0.010R, the worst of the four.
- **Costs decide it.** Grade A's median stop is about 24 bps of price, so each basis point of round-trip cost
  costs about 0.05R. Grade A breaks even at **2.0 bps** (1.5 with the card's target). At 5 bps every grade loses
  (A −0.18 to −0.22R). *Corrected in 0.7.0:* futures and cash do **not** get near 2 bps. Charges, brokerage
  and a one-tick spread come to about 4.1 bps a round trip in futures (₹10 lakh) and 5.5 bps in cash (₹5 lakh);
  see *Re-measured for 0.7.0* for each alert at its own stop.
- Volume: about 0.055 grade-A plan touches per stock per day, roughly 2-3 a day on a 47-stock watch list.

Reproduce: `obscan fetch` the stocks, then `obscan evaluate --dir data --entry close` and
`obscan calibrate --dir data --live [--target card] [--cost-bps 2] [--json touches.json]`.

### Re-measured for 0.8.0: two-way errors, a tick a fill, cost and volatility sensitivity

The third review asked for errors that allow for a stock's habits as well as a day's market, for the futures
fill the stock price cannot show, for how the result moves with the spread, and for the option grid to be called
what it is. Same three samples and live timing as in 0.7.0 below; every alert exits at the fixed 2R target, its
stop, or the time limit. Standard errors are now clustered **by trading day and by stock** (Cameron, Gelbach and
Miller: day plus stock minus day-and-stock, never below either one alone).

| Grade A, before costs | Alerts | Mean R | Two-way SE | By day only |
|---|---|---|---|---|
| Held-out stocks, design year (Dec 2025 - Dec 2026) | 1,433 | **+0.121R** | ± 0.040 | ± 0.036 |
| Held-out stocks, earlier year (Dec 2024 - Nov 2025) | 1,289 | +0.172R | ± 0.041 | ± 0.038 |
| Design stocks, earlier year (Dec 2024 - Nov 2025) | 135 | +0.160R | ± 0.110 | ± 0.110 |
| Held-out stocks, both years | 2,722 | +0.145R | ± 0.028 | ± 0.026 |
| **All three pooled** | **2,857** | **+0.146R** | **± 0.027** | ± 0.026 |

Grades B and C: +0.047R ± 0.021 and +0.041R ± 0.012. The pooled +0.146R is the figure the app quotes; the held-out
design year, the closest thing to the present, is +0.121R.

- **Futures pay a tick a fill.** The plan is judged on the stock's price; a future fills near that level, not at
  it. The assumption, now stated in `obscan/costs.py`: the future moves with the stock for the minutes a trade
  lasts (the basis holds), less one tick each way on top of the quoted spread (NSE's price-band ticks, checked
  against the contract list: 98 of 99 stock futures matched). That adds a median 1.4 bps a round trip (mean 2.1).
  Nothing else beyond the spread is modelled: a stop that fills several ticks through costs more, in every
  instrument.
- **After costs, at three spreads** (spread in bps of the price, paid once a round trip; every alert at its own
  stop):

  | Instrument | 1 bp | 2 bps | 3 bps |
  |---|---|---|---|
  | Futures (₹10 lakh, with the tick) | **−0.246R ± 0.037** | −0.310R ± 0.038 | −0.374R ± 0.040 |
  | Cash intraday (₹5 lakh) | **−0.204R ± 0.033** | −0.268R ± 0.035 | −0.332R ± 0.037 |

  The futures figure was −0.117R in 0.7.0; the change is the tick (and the two-way error), not new trades.
- **By stop width, futures with the tick** (all three samples): 0-15 bps −0.70R, 15-25 bps −0.24R, 25-35 bps
  −0.02R ± 0.05, 35-50 bps −0.02R ± 0.05, over 50 bps +0.02R ± 0.07. The wide stops only break even.
- **The option grid is a sensitivity analysis, not a measurement.** There are no historical intraday option quotes, so
  the volatility and the spread are assumed (ATM, nearest monthly expiry, ask in, bid out, charges in, R over the
  option risk the card shows):

  | Implied volatility | Spread 0.5% | Spread 1% | Spread 2% |
  |---|---|---|---|
  | 20% | +0.045R ± 0.034 | −0.012R ± 0.033 | −0.102R ± 0.032 |
  | 30% | −0.042R ± 0.027 | −0.113R ± 0.026 | −0.220R ± 0.025 |

  No cell is above zero beyond its error. With the volatility changing at random between entry and exit (IV 25%,
  spread 1%), the mean is −0.067R ± 0.030, −0.058R ± 0.031 and −0.024R ± 0.038 for a typical change of 0.5, 1
  and 2 points, while the spread of single results grows from 1.20 to 1.79R a trade: noise in the volatility
  does not rescue the mean. The live record will report option results by the implied volatility at the alert
  (under 15%, 15-20%, 20-25%, 25-30%, 30% and up), which is the measurement this grid stands in for.
- **Expiry day.** Of 129 grade-A alerts on a monthly expiry day, 34 trades were still open at the 15:25
  square-off, 19 of them in the money. The replay sold each at the bid before the close; a stock option held
  to the close settles by physical delivery, which no number here models. Close before the square-off.
- **The card's level against the fixed 2R** (paired, same alerts): +0.011R ± 0.024 for the card's first level.
  No difference, so from 0.8.0 the plan, the tracker and every alert use the tested 2R target; the structural
  level is shown as *next level*, for context.
- **Which forward-test outcome to expect.** The registered rules (now with the two-way error) on 2,000
  bootstrap runs per row: on stock R a true −0.30R stops for futility 96% of the time and −0.15R 47%; a true
  +0.12R succeeds 28% of the time and is otherwise inconclusive. Drawn like the option replay (IV 25%, spread
  1%, one point of volatility noise; SD 1.36R a trade):

  | True mean, options | −0.22R | −0.11R | −0.06R | −0.01R | 0 | +0.06R | +0.12R |
  |---|---|---|---|---|---|---|---|
  | Futility | 73% | 36% | 18% | 7% | 6% | 2% | 0% |
  | Success | 0% | 0% | 0% | 1% | 1% | 7% | 21% |
  | Inconclusive | 27% | 64% | 81% | 92% | 92% | 91% | 79% |

  So if the replay holds (−0.01 to −0.11R), the test most likely ends inconclusive: it is a tripwire for a
  clear loser, not a way to prove a small edge, and its most likely verdict says nothing either way. That is
  another reason the advice is *paper only*.

Reproduce: fetch and score the three samples as for 0.7.0 below, then run `python -I scripts/evidence_v08.py` on
the nine exports (fixed seeds: the volatility noise 11, the bootstrap 7, the simulated option results 13; same
output on every run).

### Re-measured for 0.7.0: another year, each alert's own costs, the option itself

*Superseded where 0.8.0 differs: errors are now clustered two ways and futures pay a tick a fill.*

The second review asked whether the held-out result survives **time** as well as other stocks, what each alert
costs **at its own stop** instead of at a flat rate, and what the **option** does rather than the stock. Three
samples, none of them the data the rules were designed on: the 102 held-out stocks in the design year
(Dec 2025 - Dec 2026), the same 102 a year earlier (Dec 2024 - Nov 2025), and the 16 design stocks a year
earlier. Live timing as above (entry at the alert bar's close, bias filter and entry-zone choice, fixed 2R
target, exit at stop, target, 120 minutes or 15:25), errors clustered by day.

| Grade | Alerts | Before costs | Futures, after costs | Cash, after costs |
|---|---|---|---|---|
| **A** | 2,857 | **+0.146R ± 0.026** | **−0.117R ± 0.029** | **−0.204R ± 0.031** |
| B | 4,551 | +0.047R ± 0.021 | | |
| C | 12,290 | +0.041R ± 0.012 | | |

- **By period, grade A:** +0.252R (Dec 2024 - May 2025), +0.045R (Jun - Nov 2025), +0.108R (Dec 2025 - May 2026),
  +0.138R (Jun - Dec 2026). Positive in all four, but one half-year had almost nothing.
- **B is not better than C**, so B and C are now both *low* priority (in 0.6.0 B sat above C).
- **Costs by stop width** (all three samples, futures): 0-15 bps stops (24% of alerts) −0.41R; 15-25 bps (31%)
  −0.14R; 25-35 bps (21%) +0.06R; 35-50 bps (15%) +0.04R; over 50 bps (10%) +0.07R. Every band's error is about
  ±0.05R, so even the wide stops are only break-even with confidence. The tier rules use this: a grade-A alert
  is *critical* only when its own stop leaves a positive estimate after your instrument's costs.
- **The option replay.** For every grade-A alert, the ATM call or put of the nearest monthly expiry is bought
  at the ask and sold at the bid along the stock's real minute-by-minute path, Black-Scholes at a fixed
  volatility, charges included, in R of the option risk the card shows:

  | Implied volatility | Spread 1% of premium | Spread 2% of premium |
  |---|---|---|
  | 20% | −0.012R ± 0.032 | −0.102R ± 0.031 |
  | 30% | −0.113R ± 0.025 | −0.220R ± 0.024 |

  Before spread and charges the option made +0.19 to +0.24R, a little more than the stock (gamma). Those
  costs take 0.33-0.75R of the option risk. And the volatility assumption swamps everything: two points of IV
  up or down turns a trade into about +1.2R or −1.3R. One point is worth 0.66R at the median (quartiles
  0.39-1.08R). The option replay holds IV fixed; a real option's IV moves, and that is not modelled.
- **The card's target vs a fixed 2R**, on the same alerts: no measurable difference (+0.011R ± 0.022 in favour
  of the card; −0.03R in the held-out year, +0.06R the year before). The card keeps its own targets; every
  figure the app quotes is at 2R.
- **The bias filter** (the card trades only with its bias): +0.012R ± 0.029 and +0.039R ± 0.030 over the touches
  it drops, −0.012R on the design stocks. Marginal; kept because it decides which zone the plan names.
- **Regimes** (reported, not used as a filter): grade A made +0.085R on calm days (NIFTY range under 0.70%),
  +0.152R on normal days and +0.187R on volatile days (over 1.04%); +0.209R on NIFTY's weekly expiry day against
  +0.129R on other days. Alerts after 15:00 made +0.11R before costs but lasted a median 6 minutes, 68% of them
  closed by the square-off, which is why they are not critical.
- **Lead-lag between indices** (one-minute returns, Dec 2025 - Dec 2026, n = 94,671): the BSE indices trail the
  NSE ones by a minute: NIFTY now vs SENSEX a minute later +0.109, BANKNIFTY vs BANKEX +0.136, against about
  ±0.003 for noise; the reverse direction is near zero. Most likely how the BSE values are disseminated, not a
  tradable lead, and a minute is shorter than acting on an alert. Not used.
- **How long a forward test takes:** the SD of a grade-A trade is 1.25R and there are 0.052 grade-A alerts per
  stock per day. To tell +0.12R from zero (80% power, two-sided 5%) takes 853 trades, about 330 trading days on
  50 stocks. See *Forward test*.

Reproduce: fetch the three samples with `obscan fetch`, score each three ways with `obscan calibrate --json`,
then run `python -I scripts/evidence_v07.py` from commit 1780b7b on the nine exports; it prints every number above
(fixed seeds, same output on every run). Stock lists, dates and the exact commands:
[docs/forward-test-protocol.md](docs/forward-test-protocol.md#reproducing-the-evidence).

### Every other alert, tested (0.9.1)

Until 0.9.1 only zone touches had been tested. Everything else the app alerts on, sweeps ("reversal watch"),
PDH/PDL breakouts, changes of character (CHoCH) and breaks of structure (BOS), went out on rules of thumb, and two
of them (index sweeps and breakouts) buzzed by default. `scripts/alert_study.py` runs the app's own scanner over
the 1-minute history, makes each alert exactly as the app does, and scores it by the next 30 minutes' move in the
alert's own direction (a bearish sweep scores when the price falls), gross, from the close of the minute it fired
on; standard errors clustered by day. Samples: the six indices and the 16 design stocks, Dec 2025 - Dec 2026; NIFTY
and the same 16 stocks, Dec 2024 - Nov 2025. For a heavyweight (5%+ of an index) the outcome is also the index's
move (`scripts/heavyweight_study.py`).

| Alert | n (design year) | Next 30 min, design year | The year before | Verdict |
|---|---|---|---|---|
| Major sweep on an index | 5,917 | −0.91 bp ± 0.54 | +0.17 ± 0.79 (NIFTY) | no reversal edge |
| PDH/PDL breakout on an index | 1,427 | +1.23 ± 1.03 | +1.60 ± 1.37 (NIFTY) | small, not significant |
| CHoCH on an index | 6,045 | +0.48 ± 0.52 | −0.13 ± 0.60 (NIFTY) | nothing |
| Major sweep on a heavyweight: its index | 8,629 | −0.40 ± 0.40 | −0.33 ± 0.32 (NIFTY) | the index did not follow |
| Breakout on a heavyweight: its index | 1,436 | +1.52 ± 1.02 | +1.22 ± 0.83 (NIFTY) | followed a little, not significant |
| Major sweep on another stock | 8,134 | **−2.00 ± 0.65** | −1.00 ± 0.60 | kept going more often than it reversed |
| Minor sweep on a stock | 49,182 | **−0.61 ± 0.26** | −0.44 ± 0.26 | the same, smaller |
| Breakout on another stock | 1,476 | +3.05 ± 1.37 | −1.00 ± 1.31 | no consistent sign |
| CHoCH / BOS on a stock | 15,077 / 18,430 | +0.03 / +0.11 | −0.38 / +0.06 | nothing |

Every row is within a few basis points of zero, and a cash round trip costs 5.5 bps (an option's spread and decay
cost more). The sweep, sold everywhere as a reversal, did not reverse: on stocks the price more often carried on
through the level (about −2 bp and −1 bp), on indices it did neither. So 0.9.1 drops the "bullish/bearish reversal
watch" wording (a sweep alert now says what happened: *5m PDL 26010.50 swept to 25990.00, closed back above it*),
stops colouring a sweep as a call, moves every sweep and CHoCH to *low* and breakouts on indices and heavyweights
to *medium*, and puts each test's numbers in the alert's reason (`evidence.ALERT_TESTS`).

### Forward test

Registered on 13 December 2026, before any live grade-A trade was recorded, and fixed in code
(`obscan/protocol.py`): every real grade-A plan alert in the instrument you trade, after real costs (with options,
the quote read moments after the alert and the bid when the plan closed; futures pay a tick a fill), looked at
after 75, 150, 225 and 300 trades and never in between. It stops for **futility** when even an optimistic bound is
below zero, for **success** only past a deliberately high bar, and otherwise ends *inconclusive* at 300. Practice
data never counts. It is the only check in this project on trades that had not happened when the rules were fixed.

**Amendment 1**, also 13 December 2026 and also before any forward trade: errors clustered by day and by stock;
every plan exits at the fixed 2R target; with options, if more than **25%** of grade-A trades have no option
result the test cannot succeed and its last look is *inconclusive* (futility still stops it), and the stock R of
**all** grade-A trades is reported alongside (intent to treat); results by session hour (13:00-14:00, 14:00-15:00,
after 15:00) and by implied volatility are reported as description, never as a test.

Bootstrapped on the grade-A trades, it stops a true −0.30R strategy 96% of the time and a −0.15R one 47% of the
time; a true +0.12R edge is confirmed only 28% of the time. With option results like the replay's it most likely
ends inconclusive (see *Re-measured for 0.8.0*). So it is a tripwire for a loser, not a way to prove a winner:
**run it on paper**. `/record`, `obscan record` and the Alerts panel show where it stands. The full protocol and
its reasoning: [docs/forward-test-protocol.md](docs/forward-test-protocol.md).

## Setup grade: what the A/B/C means

The 0-100 zone score above didn't separate good trades from bad ones. So the grade was built from the
other direction: take every first touch in the same real data (18,394 of them), record a set of simple
yes/no facts at the moment of the touch, and keep only the facts that **made a difference in both halves
of the year** (Dec 2025-Jun 2026 and Jun-Dec 2026, judged separately so a fluke in one half can't sneak in).
The result is measured as edge over random entries at the same time of day, at a 2R target, **before costs**.

| Check | Held up? | Edge when it passes vs fails (first half / second half) |
|-------|----------|-------------------------------------------------|
| Touch between **13:00 and 15:30** | yes, strongest | +0.129R / +0.118R vs +0.039R / +0.042R |
| **Room of 2R or more** to the first opposing level | yes | +0.120R / +0.114R vs +0.051R / +0.042R |
| Zone on the **fast (5m)** timeframe | yes | +0.098R / +0.082R vs +0.015R / +0.045R |
| Price on the **right side of VWAP** for the trade | weakly | +0.078R / +0.087R vs +0.045R / +0.053R (gap ≈ the error bars) |
| Higher-timeframe trend agrees | **no** | no difference, dropped |
| Market breadth agrees | **no** | no difference, dropped |
| Stock stronger/weaker than the market | **no** | no difference, dropped |
| Day's move agrees | **no** | no difference, dropped |

Mornings were the surprise: touches between 10:00 and 12:00 had about **zero** edge. The grade:

- **A**: in the 13:00-15:30 window **and** at least two of (5m zone, VWAP side, room).
- **B**: in the window, **or** at least two of those three.
- **C**: the rest. A zone that has already been tested is never better than C. (That last rule is a
  judgement call: the study only covers first touches, so retests were not measured.)

In the app, **? → Grades** says the same in plain words and rupees, and a stock's card says which checks its setup
passed and why that makes its grade (0.16.0).

| Grade | First half | Second half | Share of touches |
|-------|-----------|-------------|------------------|
| A | **+0.172R** ± 0.027 (n = 2,222) | **+0.155R** ± 0.028 (n = 2,054) | about 23% |
| B | +0.061R ± 0.019 (n = 4,437) | +0.068R ± 0.019 (n = 4,398) | about 49% |
| C | +0.023R ± 0.025 (n = 2,462) | +0.018R ± 0.024 (n = 2,821) | about 28% |

That was the study at the edge fill. At the live fill on data the rules were not designed on (see *Re-measured
for 0.8.0* above) an A is worth about **+0.15R**, a B and a C about +0.04R, all before costs. That is still small;
costs, slippage and option decay come out of it. Rerun it on your own data with
`obscan calibrate --dir data` (per-check table plus the grade table, split by half; about 50 seconds for a
year of 16 stocks on a laptop).

## Indices: shown, not graded

Most option volume in India is on index options, so the obvious question is whether the zones work on the
indices too. They don't. Same test as above (first touches, 2R target, against random entries at the same minute),
same 13 months, on each index's 1-minute data:

| Index | Zone touches | Edge over random entries |
|-------|--------------|--------------------------|
| NIFTY | 1,259 | −0.057R ± 0.036 |
| SENSEX | 1,265 | **−0.088R** ± 0.035 |
| BANKNIFTY | 1,186 | −0.041R ± 0.037 |
| BANKEX | 1,203 | **−0.089R** ± 0.037 |
| FINNIFTY | 1,189 | −0.024R ± 0.037 |
| MIDCPNIFTY | 1,288 | **−0.088R** ± 0.036 |
| **All six** | 7,390 | **−0.063R ± 0.015** (−0.046R ± 0.011 at 1R) |

- **Every index is negative**, three of them clearly; the total is about four standard errors below zero, and it is
  negative in both halves of the year (−0.049R and −0.078R).
- **The grade doesn't rescue it.** On indices, grade A did worst (−0.08R and −0.10R by half), and the
  13:00-15:30 window made no difference.
- **It isn't the missing volume.** Indices have no volume, so the same stock data was rerun with every volume set
  to zero: the stock edge stayed at +0.075R. The zones are drawn from price alone; the difference is the instrument.
  A plausible reason: a stock zone marks where real orders in *that* stock sat, while an index is an average of
  many stocks, and nobody's orders rest at an index level.

So the app shows the indices for **direction and levels**, which is what an options trader reads first, but gives
them no grade, no entry/stop/target and no zone notifications. Check it yourself:
`obscan fetch --symbols NIFTY,SENSEX,BANKNIFTY,BANKEX,FINNIFTY,MIDCPNIFTY --months 13 --out idx` (public Upstox
data, no login), then `obscan evaluate --dir idx --rr 2` and `obscan calibrate --dir idx`.

## Index drivers: what is moving each index

An index is a basket with a fixed number of shares of each member between rebalances, so its level is
I = Σ kᵢ·Pᵢ and **a member's contribution in index points is kᵢ × its price change**. That is arithmetic, not a
model: if HDFCBANK is down ₹10 and its k in BANKNIFTY is 7.6, it took 76 points off BANKNIFTY. The index card
(and `/drivers` on Telegram) shows, for today or the last 15 minutes:

- the move, and how many of those points the members explain (a check that the weights are right);
- **breadth inside the index**: members up and down, and the share of the index's *weight* that is rising.
  Thirty small stocks up and HDFCBANK down is a falling BANKNIFTY;
- **sectors** by points, so you can see whether NIFTY is falling on banks or on IT;
- the five members adding the most points and the five taking away the most. Tap one to open it;
- **concentration**: the share of the points pulling the index in its direction that come from the top three;
- which other indices it moves with (below).

**Where the weights come from.** NSE and BSE publish full constituent weights only in monthly factsheets,
so `obscan weights` estimates the share counts kᵢ from the market data itself: non-negative least squares of
each index's point changes on its candidate members' price changes, over the last 40 sessions. Three things
made the fit exact on real data:

- **15-minute steps, not 1-minute.** Over one minute, a stock's last trade and the index's last calculation are
  a few seconds apart, and that noise swamps small members.
- **The closing bars are dropped.** The index's last two bars (15:28, 15:29) carry the official close, which is an
  average of the last 30 minutes; the stocks' bars carry their last trade. Left in, they produced fake members.
- **A member must show up in both halves of the window**, fitted separately. Without this, BSE indices (fitted on
  NSE prices) picked up a few stocks that were not members.

Fitted on sessions 2026-10-15 to 2026-12-11, from 221 F&O stocks:

| Index | Members found | R² (15-min changes) | Biggest weights | By sector |
|-------|---------------|---------------------|-----------------|-----------|
| NIFTY | 50 | 0.9999 | HDFCBANK 11.1%, ICICIBANK 10.0%, RELIANCE 7.2% | private banks 28%, IT 8%, oil & gas 8% |
| SENSEX | 30 | 0.990 | HDFCBANK 13.5%, ICICIBANK 11.7%, RELIANCE 8.4% | private banks 33%, IT 10% |
| BANKNIFTY | 14 | 0.9995 | HDFCBANK 19.4%, ICICIBANK 15.4%, KOTAKBANK 10.8% | private 76%, PSU 24% |
| BANKEX | 14 | 0.989 | HDFCBANK 21.0%, ICICIBANK 18.2%, KOTAKBANK 7.3% | private 77%, PSU 23% |
| FINNIFTY | 20 | 0.9996 | HDFCBANK 19.5%, ICICIBANK 15.5%, KOTAKBANK 10.7% | banks 66%, NBFCs 23% |
| MIDCPNIFTY | 25 | 0.9992 | MCX 7.4%, FEDERALBNK 6.2%, INDHOTEL 5.7% | banks 17%, auto 12%, new-age 11% |

Every index came out with its true member count. BANKNIFTY's weights follow SEBI's caps on single-stock
derivatives indices (top member under 20%, top three under 45%): "HDFC and ICICI are half of Bank Nifty" is
out of date; it takes the top five banks to reach two thirds. Two limits: SENSEX's 30th member could be NTPC or
TORNTPOWER (the data can't tell them apart; it is 0.6% of the index either way), and BSE indices fit a little less
tightly because they are fitted on NSE prices.

**Refresh after every rebalance** (NSE: end of March and September; BSE: June and December, the next one around
21 December 2026). Stale weights show up as a falling "members explain X of Y pts" in the card's footer.
Fetch fresh data for the six indices and the F&O stocks, then:

```bash
obscan weights --dir combo            # writes obscan/index_members.py; prints R² and members per index
```

**Do the internals predict the next move? Tested; not reliably.** Before looking, the test was written down:
at 10:15, 11:15, 12:15, 13:15 and 14:15, take the bigger half of index moves since the open; compare how far broad
moves (top third of weighted breadth) and narrow moves (bottom third) continue, to the close and over the next
hour, with weights fitted only on the month before; call it real only if the gap is above 2 standard errors
in *both* halves of the year. 13 months, six indices, 2,340 checkpoints in the two terciles:

| Broad minus narrow, continuation in % of the index | Dec-Jun | Jun-Dec | All |
|---|---|---|---|
| To the close (the pre-registered test) | +0.11 ± 0.08 (1.5 SE) | +0.07 ± 0.07 (1.0 SE) | +0.10 ± 0.05 (1.9 SE) |
| Next 60 minutes | +0.07 ± 0.03 (2.4 SE) | +0.04 ± 0.03 (1.7 SE) | +0.06 ± 0.02 (2.7 SE) |
| Low vs high concentration, to the close | +0.08 ± 0.08 | +0.02 ± 0.07 | +0.05 ± 0.05 |

It failed the bar. The direction was the expected one everywhere (broad moves kept going a little, narrow
ones went nowhere, about 25 NIFTY points of difference by the close), but each half alone is within noise, and
concentration said nothing. So the app shows the drivers as **explanation, not a signal**: they tell you why
the index is where it is, and what has to change for it to turn (if BANKNIFTY is down on HDFCBANK alone, watch
HDFCBANK), but no grade or alert is built on them.

**Six indices, three bets.** Correlation of 15-minute returns over the same 13 months:

| | SENSEX | BANKNIFTY | BANKEX | FINNIFTY | MIDCPNIFTY |
|---|---|---|---|---|---|
| NIFTY | **0.99** | 0.85 | 0.84 | 0.90 | 0.77 |
| SENSEX |  | 0.85 | 0.85 | 0.90 | 0.74 |
| BANKNIFTY |  |  | **0.99** | 0.92 | 0.70 |
| BANKEX |  |  |  | 0.90 | 0.71 |
| FINNIFTY |  |  |  |  | 0.73 |

NIFTY and SENSEX are one bet, BANKNIFTY and BANKEX another, FINNIFTY sits between them (it is two-thirds banks),
and MIDCPNIFTY is the only one that is genuinely different. A NIFTY call and a SENSEX call are the same position
twice. The index card lists the two it moves with most.

**Data cost.** The members are subscribed in the lightest mode each broker has (Upstox `ltpc`, Kite `quote`):
price and previous close only, with no history download and no zone detection. With the default symbols that
is 50 extra instruments; all six baskets together are 89. Turn it off with *Index drivers* in Settings
(`index_members`); the index cards then show only what your own watch list covers.

## Flow: where today's money is going

A description of the session, not a signal: nothing on the tab changes an alert, a tier, a grade or the forward
test. A test runs the same practice feed through two scanners, one with the Flow book fed and read while alerts
are made and one without, and checks the alerts come out identical; another checks that no module on the alert
path imports the Flow modules, even indirectly. Every number says where it comes from: *live* (prices and the
exchange's traded value), *every 30 s* (option quotes), *last 5 sessions* (relative volume), *daily* or *close*
(the VIX percentile). Index impacts are marked *est., all else unchanged*. There are no buy or sell buttons.

<img src="docs/flow.png" alt="The Flow tab on a phone (practice data). Left: the sources, the India VIX line and stocks by traded value. Right: option levels for NIFTY on its expiry day: the walls, max pain, the straddle, the pin and open interest around the money" width="560">

**Stocks**, biggest traded value first (filter: all, your *core* symbols from Settings → Notifications, active,
or one sector; tap a row for the stock's card):

| Column | What it is |
|---|---|
| Value, ₹ cr | today's traded value: the exchange's average traded price × volume when the feed sends them (Kite's quote and full modes, Upstox's full feed), else typical price × volume over today's bars |
| Rel vol | today's volume so far ÷ the **median** of the last five sessions' volume by the same minute (the warm-up loads about five sessions; the median, so one results day in the baseline does not hide today); none with fewer than three. Tested: it tells you how far a stock is likely to move, not which way (below) |
| Delta, est. | (buy − sell) ÷ volume today. Live minutes split each snapshot's volume by the quote rule (at the ask = buy) or the tick rule; warm-up minutes by where the bar closed in its range. The brokers send no trade-by-trade data, so this is an estimate, not aggressor flow |
| Heavy, ₹ cr est. | buy − sell traded value in minutes that traded at least **5×** the stock's usual volume for that part of the day: the median minute of its 15-minute slot over the last five sessions, and for each of the first five minutes the same minute on those days (0.9.1: against its slot, 09:15 read as heavy on 36% of stock-days, the opening auction rather than a large trader; now 4%, as later minutes are). The feeds carry no trade sizes, so a "large trade" cannot be picked out; a heavy minute is the nearest thing the bars show |
| VWAP % away | distance from the session VWAP the card shows |

**Active** marks relative volume above 1.5 with |delta| above 0.25, the design brief's thresholds. It was then
tested (`scripts/flow_study.py`): 102 held-out stocks, checkpoints every 30 minutes from 10:00 to 14:30, the next
30 minutes' return in the delta's direction, standard errors clustered by day.

| Period | Active checkpoints | Next 30 min, delta's way | Active − not active |
|---|---|---|---|
| 1 Dec 2025 - 11 Dec 2026 | 5,188 on 252 days | +0.37 bp ± 0.73 | +0.37 bp ± 0.69 |
| 2 Dec 2024 - 28 Nov 2025 | 5,325 on 243 days | −0.02 bp ± 0.68 | −0.37 bp ± 0.63 |

No direction in either year, and a round trip in cash costs about 5.5 bps at the default ₹5 lakh position (9.2 bps
at ₹1 lakh). The flag says a stock is busy, not which way it goes next; the tab says so under the table and `/flow`
under its list.

**Relative volume does say how far** (0.9.1, `scripts/flow_study.py --size`, the same stocks and checkpoints): the
size of the next 30 minutes' move, each stock against its own usual 30-minute move, rises with relative volume in
both years.

| Rel vol | Dec 2025 - Dec 2026 | Dec 2024 - Nov 2025 |
|---|---|---|
| under 0.8 | 1.26 ± 0.02 (90,009) | 1.27 ± 0.02 (87,535) |
| 0.8 to 1.5 | 1.36 ± 0.02 | 1.37 ± 0.02 |
| 1.5 to 3 | 1.52 ± 0.02 | 1.53 ± 0.03 |
| 3 and up | **1.84 ± 0.03** (14,842) | **1.87 ± 0.04** (13,744) |

(Mean |move| over the stock's median |move|, so 1 is a median half hour.) A stock at three times its usual volume
moved about 1.5 times as far as one under 0.8 times: size, not direction, and an option on a busy stock is usually
priced for it already (not testable here: there are no historical intraday option quotes).

**Index impact** (six indices): the points today the members add up to against the index's own move, the top five
against the other members (bars and points, *est., all else unchanged*), breadth weighted by traded value, the share
of the weight rising, the top three's share of the move, and sector points over the day, the last hour and the
last 15 minutes. Breadth and concentration failed the pre-registered test as predictors of the next move (see
*Index drivers*): they explain the day so far.

**Option levels** (an index, or a watched stock) for the nearest expiry, two strikes either side of the money:
open interest with bars, its change since the app's first read today (the quote endpoints the app uses report no
previous-day figure, so the column fills from the second read; the screen says from when), implied volatility from
the mid price, the spread and gamma for a 1% move, with the call wall (most call open interest at or above the
price), the put wall, max pain over the strikes read, the at-the-money straddle (what the market charges for a move
to expiry, not a forecast) and on expiry day the pin. Quotes come from the broker's REST quote endpoint, the
option overlay's source, every 30 seconds while the tab is open. Tested on two years of NSE's end-of-day files, none of
them predicted what followed (*Option levels, tested*, below); on an index the zones did 0.06R a trade worse than
random entries, so an index gets levels to read and never a trade.

**India VIX** (NIFTY's 30-day implied volatility; Kite `NSE:INDIA VIX`, Upstox `NSE_INDEX|India VIX`, streamed
with the watchlist): today's value against the last year's closes as a percentile, *calm* below the 25th,
*normal* to the 75th, *elevated* to the 90th, *stressed* above (quartiles and the top decile: a convention, not a
tested threshold), and NIFTY's range so far against its median day. India has no three-month VIX, so there is no
term structure to read. The year of closes is bundled (`obscan/vix_history.py`, written by
`scripts/vix_history.py` from Upstox's public daily candles); the practice feed shows the last bundled close.

**Risk strip**: stale prices, gaps in the last 30 minutes, corporate-action cuts, thin option contracts, contracts at
25% implied volatility and up (the critical tier's ceiling) and the VIX state, each counted from what the app
already flags elsewhere and tappable to where it is handled (the data-health dialog, the stock's card, the VIX line).

Not built, on purpose: a regime that gates alerts (the brief's regime line is description only), and the language-
model committee (the brief's P3, shadow only, not started).

### Option levels, tested

`scripts/chain_study.py` computed the levels the way `obscan/chain.py` does (nearest expiry, ten strikes either side
of the money for the walls and max pain) from NSE's end-of-day F&O files at every close, 509 sessions from
25 Nov 2024 to 11 Dec 2026, and checked them against what followed. NSE publishes option prices and open interest
once a day, so this tests the levels a phone shows before the open, not how they change during the day.

| Test | NIFTY | BANKNIFTY |
|---|---|---|
| Next session broke the call wall / any level as far away | 21% / 21% | 30% / 29% |
| Next session broke the put wall / any level as far away | 29% / 29% | 33% / 35% |
| Expiry close's distance from max pain / the pin / the strike at the money the evening before | 0.66% / 0.66% / 0.63% (107 expiries) | 0.92% / 0.91% / 0.86% (26) |
| Max pain nearer the expiry close than that strike | 27 of 107 | 8 of 26 |
| Price moved toward max pain when max pain was off the money | 30 of 69 (43%) | 8 of 21 (38%) |
| At-the-money straddle from a close to expiry: payoff over price | 0.93 (SE 0.05), won 39% of 505 | 1.08 (SE 0.16), won 38% of 495 |
| The same, bought the evening before expiry | 0.90 (SE 0.06), won 36% | 0.82 (SE 0.13), won 31% |

A wall is compared with any level the same number of VIX-implied daily SDs from the close: the walls broke exactly
as often, so open interest at a strike did not hold the price. Max pain and the pin ended a little further from the
expiry close than the plain strike at the money, and the price moved toward max pain less than half the time.
Straddle payoffs are before brokerage, STT and the spread, with standard errors clustered by expiry. BANKNIFTY's
options have expired monthly since late 2024, so its straddles run up to a month and 26 expiries leave a wide error.

India VIX against NIFTY (`scripts/vix_study.py`, Upstox's public daily candles, 508 sessions): NIFTY's absolute
daily move was 0.87 (SE 0.03; median 0.72) of what a straddle priced at the previous close's VIX charges, that
straddle won on 34% of days, and VIX was above the next 21 sessions' realised volatility on 71% of days. By VIX band
the ratio was 0.80 under 12.2, 0.89 from 12.2 to 14.9 and 0.92 above. So buying index options started behind before
any signal or charge. That is not a case for selling them: the gap is what insurance against rare large days costs,
and two years may not contain one.

## Board and Research: research instruments, not signals

Two tabs, added in 0.10.0. Both read what the app already computes; neither changes an alert, a tier, a grade or
the forward test. The guard tests that protect Flow cover them too: a practice session run twice, once with the
Board and Research fed and read while alerts are made and once without, gives identical alerts, and nothing on the
alert path imports `board`, `review`, `control` or `tradelog`, even indirectly.

### Board: today's setups in option terms

A ranked list of the plan alerts of the day and the stocks in or near a zone, each translated into the option a
plan would use (the option watch's contract: CE for a long, PE for a short, its strike and expiry), on the forward
test's own clock, with the after-costs verdict always on show.

| Class | Rule | Interrupts? |
|---|---|---|
| **Actionable (est.)** | a critical alert still in its entry window: grade A, a 1-minute bar closed in the zone before 15:00 and at most 60 s ago, the after-costs estimate above +0.03R (one standard error of grade A's edge, never less), the contract not thin and its IV under 25%, not an expiry day | the only class that can: it is the critical tier |
| **Watch** | grade A within 0.35% of its zone, or inside it before a bar closes there; or a grade-A touch without all of the above (the row says why, in the classifier's own words) | no |
| **Context only** | grade B or C; every index | never |
| **Expired** | a touch more than 60 s old, or after 15:25. The row then shows what the protocol's trade did: still open, closed at the stop, the 2R target or on time (with the option's result at the quotes), or not followed | no |

**The clock.** A touch is seen when the 1-minute bar that touched closes, so the alert's time is that bar's close.
*Enter by* is the alert plus one minute; the row counts it down and expires the moment it passes (a test checks it
at 60 and 61 s). *Exit by* is the earlier of the alert plus 120 minutes and 15:25, or the stop, or the 2R target:
the deadline the tracker and the forward test use. On the stock options' expiry day (the month's last Tuesday, or
the contract's own flag when it is quoted) a row is capped at Watch and carries the delivery warning (L-04). In a
replay faster than real time the countdown is replaced by *replay: no countdown*.

**Each row**: symbol · CE/PE · strike · expiry; its own class label (rows are also grouped by class, and each
filter chip counts exactly the rows it lists) and the after-costs verdict (*Negative after costs*, *No clear edge
after costs* from zero to +0.03R, *Covers costs here (est., unproven)*, or *Options not priced: no quote*: the
card's three-state badge with the same rounding); the stock plan and its risk in bps; the same plan in option terms
(the premium at the plan's entry, stop and 2R target, priced at today's IV: an estimate); the option's premium (ask
and mid), IV, spread, delta, gamma per 1% and theta per lot per day; its risk at the stop in ₹ per lot (est.);
*Enter by* and *Exit by*; *Detected HH:MM (bar close). Grade A.*; the grade's checks; what the plan would do
to each index it is in; and *Not a tested signal. Paper only. See evidence screen.* Without a quote the row keeps
the stock plan and says *Option contract unavailable — no quote*: it never makes up a contract. Indices get levels
only (the nearest demand below and supply above, or *zones overlap*), labelled *Description of positioning, not
support/resistance*, never CE or PE. No row says buy or sell (a test searches every field and the text). Tap a row
for the stock's card. `GET /api/board`; `/board` in Telegram (whole rows only, as many as fit, the footer never
cut).

### Research: what the finished trades say, and how far to believe it

Every screen of the tab starts with *This tab is for research. The forward test is running. Changes to rules that
make an alert end the test. To act on what you see here, write a new registration and start a new test. See
docs/forward-test-protocol.md.*, pinned while you scroll. Under it, the forward test as the Alerts screen shows
it (grade-A trades so far, the next look, the decision): until the test ends at futility, success or its last look,
the slices are questions for the next registration, not changes to make now.

**Each trade** (the journal's alert, option entry, outcome, option result and control rows, joined per alert):
entry time at the ask with the spread; exit time at the bid with the spread and the reason (the stop, the 2R
target or the clock); stock R and option R; the checks at the alert; IV at the alert, the entry and the exit (from
the quotes, the same model); the spread paid in ₹ and in R and the charges per lot; **what the protocol expected**
(the grade's measured edge, this plan's costs, the result after costs) against **what happened** (*Best +1.40R at
13:52, then faded; worst −0.32R; out on time at 15:25 at +0.20R*: the best and worst points come from the
tracker's own bars, with a bar that touches the stop counted as a loss, as the backtest does); and the gap between
stock R and option R taken apart: the stock's move in option R (an option's 1R also carries its costs), the
spread, the charges, time decay (theta for the minutes held), the volatility change (vega × the change in IV) and
the rest (the option's curvature, the model, quote noise), which add up to the option's R.

**Factors**: grade; stop width (0-15, 15-25, 25-35, 35-50, 50+ bps); alert time (09:15-10:30, 10:30-13:00,
13:00-14:00, 14:00-15:00, after 15:00); IV at the alert (under 15, 15-20, 20-25, 25-30, 30+); the option's spread at
the entry (under 1%, 1-2%, over 2%, no quote); expiry day; side; stock; sector. For each slice: trades and days;
the mean after costs in your instrument (for options, the option's R at the quotes) with its two-way standard error
(clustered by day and by stock); the stock's R over every trade (intent to treat); the option's R and the share
priced, with a note when more than 25% had no quote (the option mean then leans toward calmer markets; the brief
said 30%, the registered amendment 1 says 25%, and the tab follows the protocol so the two can never disagree); the target
hit rate; the random-entry control and the edge over it; and a verdict. A bar draws the mean with ±1 and ±2
standard errors, all slices of a factor on one scale around zero.

**The verdict, and where it departs from the brief.** The brief asked for *consistent with zero* within 1 SE and a
positive or negative estimate beyond it. Used alone, that line calls about a third of the slices that have no real
effect positive or negative (32%); the nine factors make dozens of slices (27 in the seven fixed ones, plus one
per stock and per sector), so every forty slices judged would hold about thirteen false leads. The
tab keeps the 1-SE line and adds three guards: under 10 trades or 5 days a slice reads *too few to say*; beyond
1 SE it says whether the estimate is 1-2 SE out (where one slice in three with no effect lands) or beyond 2 SE (one
in twenty), flagging the latter under 30 trades; and a line under the slices counts the verdicts chance alone would
give (*12 slices have enough trades for a verdict. With no real effect anywhere, about 4 of them would read positive
or negative beyond 1 SE, and 0.6 beyond 2 SE, by chance alone.*).

**The control.** For each plan alert, the same trade (stock, side, the stop as the same share of the price, the 2R
target, 120 minutes, out by 15:25) entered at the close of the same minute on each earlier session the app holds
in memory (up to ten), as the backtest's random-entry baseline did. The difference is the zone's edge over that
minute, before costs. It is computed after the alert has gone out and written to the journal, so an alert never
waits for it.

**Export**: *Trades CSV* and *Slices CSV* (the share sheet on the phone, a download on the desktop;
`GET /api/review/export?what=trades|slices`), every finished trade, with cells a spreadsheet would read as a
formula quoted. `/review` in Telegram sends the banner, the grade slices, the chance line and the latest trades.

**Where it comes from.** Today's trades are kept in memory; earlier days are parsed from the journal once and
cached beside it in `journal/research/` (rebuilt when a day's file changes, deleted when the journal prunes the
day). Practice and real trades are never mixed. The tab is built in a worker thread, off the engine's loop.

## Priority updates

Every alert gets a **tier** and a one-line reason, from fixed rules rather than a blended score:

| Tier | What | Why it is there |
|---|---|---|
| **critical** | a grade-A plan touch before 15:00 whose own stop leaves an estimate above **+0.03R** after the costs of the instrument you trade (one standard error of the edge, never less than 0.03R); with options, a contract that is not thin and implied volatility under 25% | the only alert that might pay after costs (an estimate, unproven) |
| **high** | other grade-A plan touches before the square-off: the estimate after costs is above zero but within the margin of error, or not priced (an option without a quote); a thin option or 25% IV and up; from 15:00 to 15:25; a stopped grade-A plan whose touch was high or critical | something you would look at now |
| **medium** | a grade-A plan touch whose estimate after costs is zero or less (0.10.2); a PDH/PDL breakout on an index, or on a stock with 5%+ weight in an index | grade A: −0.30R a trade after futures costs over two years, the same edge before costs as the rest; breakouts: the index followed by 1-2 bp in the next 30 minutes in both years tested, not significant, far below option costs |
| **low** | grade-A touches at or after the 15:25 square-off (no trade left: all 152 in the backtest made 0R); grade-B and C plan touches (about +0.04R before costs, far below any cost), zone events on indices, every sweep, changes of character, structure breaks, minor levels | tested: no edge (see *Every other alert, tested*); kept in the list |

Until 0.9.0, index sweeps and breakouts were *high* and so buzzed at the default level. They were then tested (next
section) and neither had an edge, and on a live open they used up the hourly cap in 15 minutes (*Live session,
14 Dec 2026*). Each alert's reason now quotes its own test, e.g. *major sweep on an index: tested, no reversal edge
(next 30 min −0.9 bp, SE 0.5; NIFTY the year before +0.2 bp, SE 0.8)*. At the default level only grade-A plans reach
the phone, which on most days means few or none.

Each channel (phone, desktop, Telegram) has a router that decides, in this order: below your **level**
(default *high*; *core* symbols count one step louder, but never critical; a **time window** can set a different
level, e.g. `12:00-13:00 critical` or `15:15-15:30 off`) → **muted** symbol → **snoozed** → **duplicate** within
5 minutes (a sweep: the same extreme within 15 minutes, so the 15m chart does not repeat what the 5m chart said,
even at a different level) → **the indices together** (one buzz per kind and direction across the six indices
in 5 minutes: they move together) → **cooldown** per symbol (default 5 minutes) → **hourly cap** (default 10) and
a separate **critical cap** (default 4 an hour). Critical skips the cooldown and the general cap but not its own. Anything held back
stays in the list with its reason and goes into the **digest**, sent every 15, 30 or 60 minutes or only on
request (`/digest`). Settings → *How you trade the setups* sets the instrument, position size, risk per trade,
the thin-option spread limit and the **risk profile**; Settings → *Notifications* holds the levels, windows, caps,
digest, core and muted symbols. The badge counts only critical and high.

The risk profile (0.11.0, *Risk profiles*) comes after the level: Careful holds back any plan below critical, and any
plan once its two trades for the day are taken or the day's closed trades reach −2R; Bold holds back plans below high,
and any after six trades or −3R. Tested, the default, holds nothing back. Each profile keeps its own day: switching
away and back does not reset its limits. The reason reads, for example, *Careful skips it: Careful's 2 trades for today are taken*.

## Stock to index: what a move means for the index

Because an index is Σ kᵢ·Pᵢ (see *Index drivers*), a stock's plan converts into index points by first-order
arithmetic on the **estimated** weights, with every other member unchanged: `k × (target − entry)` and
`k × (stop − entry)`. Members move together, so the real index move is usually larger. Alerts, cards and tiles show
this, marked *est.*, for each index where the stock has at least 1% weight. The reverse, on the index card and `/flip`: for a target move of N points (default about
0.25% of the index), how far each of the eight heaviest members **alone** would have to move (one member at a
time, all else unchanged: not a joint scenario), and which of them are in or near a zone that could support or cap
that move.

Two things the review asked for were left out on purpose. **Breadth as a gate**: the pre-registered test
(see *Index drivers*) found breadth and concentration do not predict the next index move, so it is shown, not
used to block alerts. **Lead-lag** ("stock X leads the index by N minutes"): the index is computed from its
members in real time, so a member can only appear to lead through stale quotes; any lag found would be a data
artefact. Between indices there is a one-minute lag of the BSE indices behind the NSE ones (see *Re-measured for
0.7.0*), most likely from how BSE values are published; it is not used.

## Option overlay

`/option SBIN`, `/api/option/SBIN` and the card's *In option terms* section turn the plan into option terms with
live quotes (Upstox or Kite; simulated quotes in practice mode, clearly marked). Everything here is an
**estimate**: the backtest measured the stock, not the option. For the nearest-to-the-money and one-out contract
on the nearest expiry: implied volatility from the mid price (Black-Scholes, 6.5% rate), premium at the plan's
entry, stop and target, **spread** in rupees and as a share of the premium, exchange **charges** (FY2025-26 rates:
brokerage ₹20 an order, STT 0.1% on the sell side, exchange 0.03503%, GST 18%, stamp 0.003%; STT has been 0.15%
since 1 April 2026, see 0.21.1), **risk per lot**,
**costs in R**, delta, time decay per day, **what one point of IV is worth in R**, lots for your *risk per trade*,
and the grade's measured edge less the costs. Indices get no plan here either (0.9.0, audit F-76): `/option NIFTY`,
`/api/option/NIFTY` and the index card answer with the index's option levels (see *Flow*), never an entry, a stop
or a target.

- **Thin options** (no two-sided quote, or a spread above your limit, default 2% of the premium) are
  flagged on the card and the alert; when you trade options, a grade-A alert on one is *high*, never critical.
- **Expiry day**: when the contract expires today the card warns about gamma (small stock moves swing the premium
  hard) and names the strike with the most open interest as a possible pin.
- **The option watch** keeps a quote on the plans in or near their zone (at most 8, every 30 seconds), so an
  alert's tier and the card use a real quote; after an alert it records what the option would have cost and,
  when the plan closes, what selling it would have fetched (the forward test's result for options).

## Journal and your own record

Every alert (tier, reason, each channel's decision; for a plan its levels, the grade's checks, the stop in bps,
the cost estimate per instrument and the priced option), every option entry and exit, every outcome, every digest
and every settings change (key names, never values) is written to `~/.obscan/journal/YYYY-MM-DD.jsonl` (file mode
600, kept 365 days). Each row carries the layout version (`v`, now 2) and the app version; each session row the
configuration hash and the index-weights version, so a result can be traced to the exact rules that produced it.
Each plan alert is followed live with the backtest's rules: stop first, then the fixed 2R target (the exit the
backtest measured), else closed at the lesser of 120 minutes and 15:25. `obscan record [--cost-bps 2]`, `/record`, `GET /api/record`
and the Alerts panel show win rate, average R and a day-clustered error by grade, with a warning until there are
30 trades, the option results, and the forward test (for options, with how many grade-A trades had no option
quote, the stock R of all grade-A trades beside it, and results by session hour and by implied volatility at the
alert). Practice rows are marked and kept apart from real ones.

## Health, data age and practice mode

- **Practice mode**: on the simulator or a CSV replay, every alert says **[Practice]**, the top bar says
  PRACTICE DATA, the record is labelled practice, and nothing counts toward the forward test.
- **Data health** (the chip in the top bar, `GET /api/health`): feed and its last error, the exchange clock against
  this device (the rules run on the exchange's timestamps, so a large offset means a delayed feed or a wrong device
  clock, not a misplaced 13:00 or 15:00), stale symbols, gaps in the last
  hour, corporate-action jumps cut from the warm-up history, the warm-up cache, the option watch, open plans,
  channels, journal schema, configuration hash and index-weights version.
- **Hardening in 0.7.0**: broker REST calls retry with backoff and honour *Retry-After*; finished days of warm-up
  history are cached on disk (kept three days), so a restart asks the broker only for today; a stock whose history
  jumps 20% or more overnight (a split or bonus) is cut at the jump so no zone straddles it; the Android app keeps
  broker secrets in the Keystore.
- **In 0.8.0**: a cut-short or garbled cache file is fetched again instead of stopping the warm-up (the cache holds
  public market data only and is not encrypted; gzip's checksum catches the damage); splits, bonuses and
  demergers you enter in the calendar cut the warm-up on their ex-date whatever the size of the move; overnight
  gaps of 8% or more that were not cut are listed for you to check; each stock carries a liquidity flag
  (information only); the phone shows the data line, which starts with the exchange clock, at all times.
- **Calendar**: option expiries are known (holiday shifts aside); results and policy days you enter in Settings
  show on the cards and alerts of the stocks they name (or all of them).
- **Not done**: missing bars after a reconnect are not backfilled (the gap is shown instead); there is no F&O ban
  list (no reliable free source); there is no market-regime switch (regimes are reported, not used, because a
  filter chosen from these numbers would be untested).

## How detection works

All logic is **causal**: a detector only reads bars that have already closed. `tests/test_causality.py`
checks this: a run on any prefix of the data reproduces the full run's events exactly, the card built at time t
from all the data equals the card built from only the bars before t, and the live calibration's graded touches
on earlier days don't change when later days are added.

1. **Bars.** Ticks become 1-minute bars, and those become 5m/15m bars anchored to 09:15. Higher-timeframe
   bars are only used once closed. Buy/sell volume per tick comes from the quote rule (trade at ask = buy),
   falling back to the tick rule. Bars without ticks fall back to a close-location estimate.
2. **Swings.** Fractal pivots (3 left / 2 right). A swing is known only once its right-hand bars close.
3. **Structure.** A close beyond the latest swing is a **BOS** (with trend) or **CHoCH** (against trend).
4. **Order block.** On a break, find the pullback extreme. The OB is the last opposite candle at or
   before it. The proximal edge is that candle's high/low (or body); the distal edge is the leg's extreme.
   A zone is kept only if the impulse leg shows **displacement** (a body ≥ 0.8 × ATR).
5. **Score (0-100).** Displacement 20, fair value gap 15, relative volume 15, buy/sell delta 10, preceding
   liquidity sweep 15, higher-timeframe trend 15, freshness 10. Weights live in `ScannerConfig`.
6. **Lifecycle** (on 1-minute closes): `fresh → tested` (wick in) `→ partial` (through midpoint)
   `→ broken` (a *close* beyond the distal edge). Freshness points decay as the zone is used.
7. **Liquidity.** Swing levels within 0.1 ATR merge into EQH/EQL. PDH/PDL and the 15-minute opening
   range are added each day. A **sweep** pierces a level and closes back within 3 bars; holding beyond it
   is a **breakout**.

## Options caveats

- Zones are drawn on the **underlying**. A correct reaction that takes 90 minutes can still lose money on a
  bought option through theta and IV crush. Prefer zones that react fast, or structures that don't bleed.
- The zone panel shows the distance from price to the invalidation level. Multiply by your option's delta
  to estimate the premium at risk before entering.
- Option **prices and costs** are shown (see *Option overlay*), and option **open interest** as levels: walls,
  max pain and the change since the app's first read (see *Flow*): tested on two years of end-of-day data, they did
  not predict (*Option levels, tested*). The "long build-up /
  short covering" tags order-block.com shows are **not**: they need futures open-interest history on both brokers.
- Grades come from trades on the underlying, before costs. Replayed as ATM options at an assumed volatility and
  spread, grade A came out between +0.05R and −0.22R a trade (−0.01 to −0.11R at a 1% spread), never above zero
  beyond the margin of error, and one point of implied volatility is worth about 0.66R: the option's result
  depends more on IV than on the setup. A grade-A setup is expected to lose on the option unless the stop is
  wide, the spread tight and IV does not fall.
- On expiry day a quarter of grade-A trades were still open at the square-off, more than half of those in the money. A stock
  option held to the close settles by physical delivery: close it before then. The forward test never holds one:
  every plan closes at 15:25 at the latest, by the clock when the stock sends no bar in its last minutes (0.9.0,
  audit F-80), and the option leg is sold at the bid read then. The replay's 15:25 exits use the modelled bid.
- Index options: the app gives indices no trade plan (see *Indices*), and the index drivers explain a move
  rather than forecast the next one (see *Index drivers*). Their weekly expiries also make time decay
  much faster near expiry, which no grade here accounts for.

## Credits

The market screen's "since the open" chart, sector chips and live-tile layout borrow ideas from
[Market Lab](https://github.com/heysanjeevv/market-lab) (MIT), and `obscan/sectors.py` adapts its sector
grouping. Market Lab's *Swing Lab* (23 strategies x 7 exits on five years of daily data) is **not** included:
it is a laptop tool for delivery swing trades, not intraday options, and choosing the best of 161 backtests
on the same data mostly finds luck. It could come back as a separate tab with walk-forward testing.

## Layout

```
obscan/
  bars.py structure.py orderblocks.py liquidity.py zones.py scoring.py engine.py   detection (causal)
  evaluate.py        edge test vs random entries; edge or close fill, costs, errors clustered by day (and stock)
  calibrate.py       which checks separate winning touches, by half; grade table; --live plan touches
  session.py         day open/high/low, VWAP, path from the open
  insights.py        per-stock setup: bias, entry zone, stop, targets, checks, grade, plain-English action
  pulse.py sectors.py  market snapshot: ranked tiles, indices, breadth, sectors, picks, since-open paths
  indices.py         the six option indices: one name, each broker's key
  drivers.py         index drivers: points by stock and sector, weighted breadth, concentration, correlations
  flow.py            the Flow tab: traded value, relative volume, delta, heavy minutes, index flow, risk strip
  board.py           the Board tab: classes, the entry window and exit deadline, verdicts, the expiry cap; /board text
  review.py          the Research tab: per-trade audit, factor slices, two-way errors, verdicts, chance count, CSV
  control.py         the random-entry control: the same trade at the same minute on earlier sessions
  tradelog.py        plan trades joined from the journal: today in memory, earlier days cached in journal/research
  chain.py           option levels: open interest and its change, walls, max pain, straddle, pin; /chain text
  volatility.py vix_history.py  India VIX against a bundled year of closes; NIFTY's range against its median
  index_weights.py   `obscan weights`: fits each index's share counts (NNLS, pure Python)
  index_members.py   the fitted baskets (generated)
  priority.py        alert tiers and per-channel routing: level, profile, windows, mute, snooze, dedupe, cooldown, caps
  profiles.py        risk profiles (Careful, Tested, Bold): which plans each takes, its exit, daily limits, its own record
  factors.py         every factor behind a grade-A plan: what decides it, tested context, not measured; the day so far
  evidence.py        every measured number the app quotes, with its source; the fitness statement
  costs.py           round-trip costs for futures and cash, costs in R, what is left of the edge
  protocol.py        the registered forward test: looks, stopping bounds, what counts
  calendar.py        expiries and user-entered events, per symbol
  quality.py         warm-up cuts (calendar or jump), large overnight gaps, turnover and tick liquidity
  linkage.py         plan -> index points, and the reverse "what it takes" map
  options.py         option overlay: contracts, quotes, Black-Scholes IV, charges, costs in R, liquidity, pin
  optwatch.py        keeps quotes on near plans; records each plan alert's option entry and exit
  journal.py         daily JSONL journal, live plan tracking, `obscan record`
  runtime.py         feed -> engine loop, alert fan-out, staleness (no web framework)
  controller.py      owns the runtime, restarts on settings change, API routes shared by desktop and phone
  settings.py live.py  saved settings, token expiry, broker login
  telegram.py        bot: batched alerts + commands (long polling, no webhook)
  mobile.py          entry points called from the Android app
  server.py          FastAPI + WebSocket for the desktop
  net.py             stdlib HTTP client
  feeds/             simulator, CSV replay, upstox(+_rest), kite, socket runner, protowire, cache (warm-up history)
  web/               vanilla JS UI: app.js (shell, alerts, evidence, health), market.js (tiles, chips, picks),
                     since.js (since-open chart), card.js (decision card), flow.js (Flow tab, option levels), chart.js,
                     board.js (Board tab), review.js (Research tab),
                     settings.js, fx.js (tweens, FLIP), transport.js (HTTP/WebSocket or Android bridge)
scripts/             evidence_v08.py (every measured number), flow_study.py (the active flag), vix_history.py
                     live_day.py (replay a session), nse_check.py (the app's data against NSE's record),
                     factor_study.py (why the grade-A alerts lost money: 0.10.2),
                     profile_study.py (risk profiles, exits and fifteen factors on two years: 0.11.0)
tests/               pytest suite; tests/ui/smoke.cjs: browser smoke test (desktop and phone)
docs/                forward-test protocol, audit pack, screenshots
android/             Kotlin shell: foreground service, WebView, broker login screen, Keystore vault
```
