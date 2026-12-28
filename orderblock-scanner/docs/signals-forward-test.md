# Signals forward test

**Registered 28 December 2026** (obscan 0.19.0), before the first counted session: **Tuesday 29 December 2026**.
**Amended the same day** (amendment 1, obscan 0.19.1; see the end), also before any counted session: both rules exit
at the 15:14 close instead of the 15:00-15:30 VWAP. No trade was ever counted under the first registration.
The rules were chosen on 28 December 2026 from the research chat's proposal of 24 December 2026 (another Claude
session, which tested them on NSE minute data from 2022 to 2026 after its own costs). This app has not rerun those
backtests. It applies the rules live, as written below, and counts the results here.

Every number below is a constant in [`obscan/strategies.py`](../obscan/strategies.py). Each paper trade carries a
**settings fingerprint** of the numbers it was made under. Changing any of them after seeing live results would turn
the test into a search. So a change makes a new fingerprint: trades made under it are listed apart and never counted
here, and adopting it means a new registration with a new date, not an edit to this one.

This test is separate from the zone setups' forward test ([`forward-test-protocol.md`](forward-test-protocol.md)).
Nothing here changes a zone alert, its grade, its plan or that test.

## The two rules

Both are paper trades on the live feed: the app shows each idea and alerts it, and places no order.

**Common to both**

| | |
|---|---|
| Stocks | NSE F&O stocks (the app's F&O list): no ETF, no BE-series stock |
| Liquid | price at least ₹50 at 15:29 the session before, and at least ₹50 crore traded that session when the app saw it |
| Gap | the auction (opening) price against the **last traded price at 15:29 the session before**, not the official close |
| Bad print | a gap of more than 20% is ignored |
| Overnight filings | NSE filings from 15:30 the session before to 09:07 |
| Entry | the pre-open auction price (an order placed 09:00-09:07) |
| Exit | the 15:14 close: the last traded price before 15:15 (amendment 1) |
| Size and costs | ₹2,00,000 a trade; the broker's intraday charges plus 3 bps slippage a side, never less than 17 bps a round trip (17.0 bps for cash and futures at this size) |
| Day's cap | 5 trades a rule a day |

**Results-day short (S2_G), the main signal, "works (backtest)"**

* The stock filed *Financial Result Updates* or *Integrated Filing- Financial* with NSE overnight (see above).
* Its auction price is less than 2% from its 15:29 price, either way.
* **Weak-open filter:** the day NIFTY opens below **−0.09%** from its own 15:29 price, the rule sits out. The research
  offered "halve the size or skip". **Skip is registered**, so every counted trade weighs the same.
* NIFTY's gap is read from its own price, or from its members' when at least 60% of its weight is priced.
* Sell at the auction price, buy back at the 15:14 close. The day's 5 most traded (rupees the session before).
* Research: +74 bps a trade after costs in training and +68 in the test period (455 test trades) with the filter,
  against +42 and +56 without it.

**Auction gap fade (S1b), buy side only, "paper-trade"**

* The auction price is 2% to 8% **below** the 15:29 price (3% to 8% for a NIFTY 50 member).
* The market opens down too: the median gap of the liquid stocks, from at least 20 of them, is below zero.
* No NSE filing from the company overnight (a fund's NAV aside).
* Buy at the auction price, sell at the 15:14 close. The day's 5 largest gaps.
* Gap-ups are not sold. In the research's test the short side made about 0, and ETFs' stale opening prices had made
  36% of the earlier result. On stocks only: +40 bps a trade in training, +20 in the test period.

The order-win fade is removed: it lost money in 2026.

## What counts

A finished paper trade is **counted** when all of these hold:

1. It was made on or after 29 December 2026.
2. Its settings fingerprint is the registered one for its rule (below).
3. Every check could be made:
   * the night's NSE filings were read without a gap from 15:30 to 09:07;
   * the gap was read from the 15:29 price (the app ran through 15:29-15:30 the session before);
   * for the results short, NIFTY's opening gap was known and also read from its 15:29 price.
4. It has an exit price: the app was running at 15:14.

A trade that misses check 3 is shown as *registered settings, not counted*. One that misses check 4 is *missed*.
Neither enters the mean.

A trade made **under changed settings** (another fingerprint) is listed apart, with its own count and mean, and
never counted. So is a trade **from before the test** (before 29 December 2026, or made by 0.18, which kept no
fingerprint).

**The outcome** is each rule's mean result a trade after costs, in bps, with its standard error and the number of
trades. The tab shows it beside the trades entered in time (ideas seen by 09:07) and the research's figures.

**Not yet registered:** a stopping rule or a verdict threshold. Until one is registered here, before it is used, the
tally is read as a running estimate only. A few trades say little: one trade can swing by more than the whole edge.

## The settings fingerprint

It is the first 12 hex digits of the SHA-256 of the rule's parameters (`rule_params` in `strategies.py`), whether the
F&O list is priced (Settings, Signals), and the round-trip cost the trade paid, rounded to 0.1 bps. The registered
setup is the F&O list priced and 17.0 bps.

| Rule | Registered fingerprint |
|---|---|
| Results-day short | `8531f2d9a3bd` |
| Auction gap fade | `8fe07fd89a4a` |

The first registration's prints (`6e757d8e6fe7` and `1929c2496acb`, exit at the VWAP) never counted a trade.

`tests/test_strategies.py` pins these values, so a code change that would move them fails the tests first.

Things that change the fingerprint include:
* switching off *Price every F&O stock* in Settings;
* a change in the brokers' charges large enough to lift the cost above 17 bps;
* any change to a rule's numbers or words in `rule_params`.

A day the app could not run as registered still shows its ideas: they are listed apart.

## What a counted session needs from the phone

* The app running from before 15:29 until after 15:30 the session before, so it keeps the 15:29 prices. Installing
  or restarting the app from 15:25 to 15:31 loses them.
* *NSE filings* ticked in Settings, Events (news), and the app running all night so the filings are read without a
  gap.
* The feed logged in to **Upstox** before 09:00. Upstox sends the auction's price while orders are taken. Kite sends
  it only at about 09:08, too late to enter as tested.
* The app running at 15:14 for the exits, and on through 15:30 for the next session's 15:29 prices.

*Settings → Auto-run* (0.22.0, on the phone) covers most of this.

* It starts the app at 08:30 on trading days and keeps it running overnight.
* From 08:30 to 09:07 a notification asks for the broker login, which no app can make for you.
* Its *Stop after 15:45* switch saves battery, but it stops the night's filings reads. The next morning's ideas are
  then shown but not counted.

Auto-run is a phone setting, outside the settings fingerprint: it changes no rule.

## The weak-open filter in practice

NIFTY's open is known only at about 09:08, after the pre-open stops taking orders at 09:07. Before that, the app
reads NIFTY's indicative gap:

* While that gap is below −0.09%, results-short ideas are shown but **not alerted**.
* The rule is then decided on the actual open, as tested.
* When the 09:06 reading and the open disagree, the trade (or the skipped idea) carries a note saying so.

## The exit and a broker's MIS square-off

Brokers square off intraday (MIS) positions late in the session. The times they published, as found on 28 December
2026: Zerodha 15:25 for cash and 15:26 for F&O; Upstox 15:25 for F&O (from September 2026) and, in an older notice,
15:15 for cash. Both rules exit at the 15:14 close, ahead of all of these, so an intraday position can follow the
rule. Brokers change these times: check yours. One that starts before 15:15 would square off before the rule's exit.

## Amendment 1 (obscan 0.19.1, 28 December 2026)

Made before the first counted session, so no counted trade saw either version.

* **Exit**: from the 15:00-15:30 VWAP to the **15:14 close**, the last traded price before 15:15, for both rules.
* **Why**: brokers square off intraday (MIS) positions inside the VWAP window (from 15:15 to 15:26, above). The research
  chat reran its tests with the 15:14 close and found under 2 bps a trade of difference. This app has not rerun it.
* **Fingerprints**: the exit is part of each rule's parameters, so both prints changed (table above).

## The shadow bucket (0.20.0)

Two NIFTY options paper experiments sit in a bucket of their own, [`obscan/shadow.py`](../obscan/shadow.py). Their
rules came from the research thread on 28 Dec 2026 and are written into that file word for word, with every number
the engine uses. Paper only: nothing places an order or sends an alert.

| Experiment | Research name | When | Rules fingerprint |
|---|---|---|---|
| Expiry-day wing ratio | SHADOW_WING_RATIO | NIFTY's expiry day, at the close of the 1-minute bar starting on each 5-minute mark, the 12:00 bar to the 14:50 bar (12:01:00 to 14:51:00) | `1aab2422a3c2` |
| Expiry-eve iron condor | SHADOW_EVE_CONDOR | 15:20 on the session before NIFTY's expiry, only when the expiry is the next calendar day | `505fdd780f03` |

The fingerprint covers the rules' text, every number (strikes, thresholds, hours, sizes, slippage, brokerage) and the
window. Each finished row carries the fingerprint it was made under, and each tally reads only rows under the
current one.

**Changed in 0.21.1.** The research thread checked the rules as built on 28 Dec 2026 and asked for three changes:

* the wing ratio decides at the close of the 1-minute bar starting on each 5-minute mark (12:01:00 ... 14:51:00),
  not at 12:05 ... 14:55;
* option STT is 0.15% of the sell premium from 1 April 2026, not 0.1%;
* the two looks are labelled: t+60s is the backtest-equivalent fill, t+0 a faster one.

Both fingerprints changed; they were `afc27aa0acb1` (wing ratio) and `39395a1f5042` (condor). Rows made under the old
ones are counted apart, as under older rules. A condor opened before 0.21.1 and still open when it starts closes
under the new fingerprint: its entry rules are the same, and its costs are counted at the new STT.

NIFTY's expiry is the Tuesday. When that Tuesday is a fixed-date holiday, it moves to the session before. Republic
Day 2027 is one: expiry is Monday 25 Jan, and its eve, Friday 22 Jan, is not the calendar day before, so the condor
sits that week out. Festival holidays are not known to the app. On such a week the contract list decides: an
experiment trades only when the current weekly contract really expires on the day its rule needs, else it records a
skipped day with the reason.

### SHADOW_EVE_CONDOR

* **Day**: the last session before a NIFTY weekly expiry, only when the expiry is the next calendar day. The rules
  arrived on Monday 28 December 2026, itself an eve: it trades that day if 0.20.0 is running at 15:20, and a miss
  that day is not recorded. Otherwise the first is Monday 4 January 2027, for Tuesday 5 January.
* **Decision** at the 15:19 bar's close (15:20:00): K = round(NIFTY/50) x 50, from the feed's last NIFTY price in the
  15:19 minute. P = CE(K) + PE(K), from last trades no more than 3 minutes old (the broker's last-trade time).
* **Entry** at 15:20, current weekly: sell the CE K+100 and the PE K-100, buy the CE K+500 and the PE K-500, at the
  quotes asked at 15:20:00. The credit is the two sold legs less the two bought, at last prices.
* **Size**: (400 - credit) x quantity = 10% of a paper capital of Rs 10 lakh (the research recommends 5% for real
  money), in whole lots of 65 at or under it, at least one. The exact lots are kept beside the whole ones.
* **Skipped**, with the reason, when NIFTY has no price in the 15:19 minute, the straddle's last trade is missing or
  stale, a leg has no quote, the credit is not between 0 and 400, or the listed weekly does not expire the next
  calendar day.
* **Exit** on the expiry day: each 1-minute NIFTY close, the 09:15 bar to the 15:18 bar, is compared with K +- P. The
  first close outside closes all four legs the next minute (the quotes asked at its start); else all four close at
  15:20. Minutes the feed did not price are listed as gaps and are not checked. The backtest's exits are about 60 s
  after those moments: the t+60s look is its exit, and t+0 (15:20:00 for the close) is a minute early.
* One trade is the four legs, entry to exit.

### SHADOW_WING_RATIO

* **Day**: a NIFTY weekly expiry day. The first is Tuesday 29 December 2026.
* **Check** at the close of the 1-minute bar starting on each 5-minute mark, the 12:00 bar to the 14:50 bar (so at
  12:01:00, 12:06:00 ... 14:51:00), as in the backtest's 1-minute candles: K = round(NIFTY/50) x 50, from the feed's
  last NIFTY price in that minute; wing = ln(PE(K-200) / CE(K+200)), current weekly, from last trades no more than 3
  minutes old. 0.20.0 and 0.21.0 checked at the close of 5-minute bars (12:05 ... 14:55), four minutes late.
* **z** = (wing - mean) / sd, by the hour the bar starts in:

  | Bars starting | Mean | Sd |
  |---|---|---|
  | 11:15-12:14 | -0.0089 | 0.5446 |
  | 12:15-13:14 | +0.0098 | 0.5687 |
  | 13:15-14:14 | +0.0194 | 0.5578 |
  | 14:15-15:14 | -0.0056 | 0.4913 |

* **Signal**: z >= +1.576 buys the CE K-100; z <= -1.703 buys the PE K+100. The t+0 fill is the quotes asked at the
  bar's close (12:01:00 for the 12:00 bar). The t+60s look, a minute later, is where the backtest fills: at the close
  of the next 1-minute candle.
* **Exit** 45 minutes after the fill, 15:14 at the latest. The exit's t+60s look is the backtest's exit, 45 minutes
  after its fill. The 15:14 cap is a deliberate change: the backtest capped at 15:20. No stop. One position at a
  time: a signal while one is open is logged as held.
* **Size**: Rs 25,000 of premium, in whole lots at or under it from the fill's last price, at least one.

### Fills, prices and costs (both)

* Each leg's last price, bid, ask and last-trade time are kept at the fill (t+0) and a minute after (t+60s), going in
  and coming out.
  * **t+60s is the backtest-equivalent fill.** The backtest fills at the close of the next 1-minute candle, about a
    minute after the decision.
  * **t+0 is a faster fill**: the quote asked at the decision itself.

  Exits are looked at the same two ways.
* The result is given at t+0 and at t+60s, each two ways: at last prices, and at the quotes (the ask for a buy, the
  bid for a sell).
* Costs: Rs 20 an order; STT of 0.15% of the sell premium (from 1 April 2026, Finance Act 2026; it was 0.1%); the
  exchange fee, SEBI fee, GST and stamp duty (`RATES_FROM_APR_2026` in [`obscan/costs.py`](../obscan/costs.py)); and
  slippage of 0.5% of the premium on each fill of each leg. The slippage is taken from the result at last prices
  only: the result at the quotes already pays the spread. So far only the shadow bucket prices with the 2026 rates.
  The zone alerts' option overlay, the journal and the news tracker keep the earlier table until the owner decides
  (README, 0.21.1).
* The tab's tally shows the result at the backtest-equivalent fill (t+60s) first, then at the faster fill (t+0).
  Each is after costs at last prices, with the result at the quotes beside it. A trade whose t+60s look was missed
  (the app was not running a minute after a fill) has no backtest-equivalent result. It is left out of that line,
  not guessed. Every component (gross, charges, slippage) is kept in the row.

### Where the prices come from

NIFTY's 1-minute closes come from the live feed. The option prices come from the broker's full-quote request
(Upstox's market quote, Kite's quote), asked at each decision, fill, exit and second look, off the event loop so a
slow answer cannot hold up the feed. They are **not streamed**: adding the option contracts to the stream would
change the live feed the registered test runs on, the day before its first counted session. Streaming them is a
possible follow-up. Each moment needs one request; Kite allows about one a second.

### What it cannot see

* The app must be running. A decision the app did not see is recorded as missed (the condor's eve) or logged as
  missed (each wing bar). An exit not priced by 15:30 that day is recorded as missed, without a result.
* An exit the app was down for is taken when it returns, if before 15:30, and the delay is noted.
* The quotes are the broker's last price and best bid and ask. An order of several lots could fill worse.

### The files

* `strategies/shadow.jsonl`: finished trades, skipped days and missed days, each with the bucket `"shadow"`, the
  experiment and its rules fingerprint.
* `strategies/shadow_open.json`: open paper positions and the decisions already made, so a restart neither loses a
  position nor enters twice.
* `strategies/shadow_log.jsonl`: every check (each wing bar with its z, each condor entry, skip and close).

They are **never counted with the registered test**. The registered tally reads only rows whose rule is one of its
two, in `trades.jsonl`, so a shadow row could not enter it even by mistake. Nothing in the shadow bucket changes the
registered rules, their fingerprints, the 15:29 capture or the live feed's watch list.

## Plain names (28 December 2026, obscan 0.23.0; display only)

The app now shows these ideas under plain names on its **Trading ideas** tab (the Signals tab until 0.23.0). A name
is not part of any fingerprint, so nothing registered above changes: the rules, the numbers, the fingerprints, the
counts and the files are as written.

| Name on screen | Name above | Fingerprint |
|---|---|---|
| Results-day short | Results-day short (S2_G) | `8531f2d9a3bd` |
| Gap-down rebound buy | Auction gap fade (S1b), buy side only | `8fe07fd89a4a` |
| Expiry-day option skew buy | Expiry-day wing ratio (SHADOW_WING_RATIO) | `1aab2422a3c2` |
| Expiry-eve range trade (condor) | Expiry-eve iron condor (SHADOW_EVE_CONDOR) | `505fdd780f03` |

Each idea on the tab also carries a confidence grade (High, Medium or Experimental) by a fixed rule, from the
research thread's reported figures and the day's setup. The grade is display only. The tally above stays a running
estimate until a stopping rule and a verdict threshold are registered here, and the grade does not change that.

## Streamed option prices (28 December 2026, obscan 0.24.0; from Tuesday 29 December)

From 0.24.0 the NIFTY option prices that the shadow bucket's fills and the option-chain recorder use can come from a
live option stream between 09:15 and 15:10, on a connection of its own. Every other moment, and whenever the stream
is not live (nothing for 5 seconds, or more than 3 seconds behind the broker's clock), each price is asked for in a
request, as before. Each kept quote now records where it came from (`src`: `stream` or `request`), and the
recorder's file has a `source` column. *Stream NIFTY option prices* in Settings turns it off.

Nothing registered changes:

* **The registered ideas** (Results-day short, Gap-down rebound buy) read the stock feed, whose connection, watch
  list and code are unchanged. The stream never prices them, and it closes for the day if the stock feed drops while
  it runs.
* **The shadow rules' text** still holds: each fill is "the quote asked at the decision or exit moment". The
  condor's 15:20 decision and fills, and any exit after 15:10, are always requests.
* **Plans, option watch, costs and zone alerts** never use the stream.
* **The fingerprints are unchanged**: `8531f2d9a3bd`, `8fe07fd89a4a`, `1aab2422a3c2` and `505fdd780f03`.

## The research's full figures in the evidence panel (28 December 2026, obscan 0.24.1)

The Trading ideas evidence panel now shows the figures the research thread read from its research files on
28 December 2026:

* each period with its dates, trades and win rate;
* the six checks;
* the notes;
* what was tested.

It is display only, and nothing registered changes:

* the four fingerprints;
* the rules;
* what counts;
* the start of counting (29 December 2026).

The gap-down rebound buy's new figures are for a wider, realistic version: EQ-series stocks from a broad liquid set,
not only F&O stocks. The rule's own claim above (+40 and +20 bps on stocks) stays as registered.

## The confidence rule: checks that cannot apply, and two failed checks (approved 28 December 2026, obscan 0.24.2)

The confidence grade's rule changes in two ways:

* a check that cannot apply (the research's n/a, as *another market* for the two ideas on single stocks) is left
  out;
* two or more failed checks make an idea Experimental.

The grade is display only, and nothing registered changes:

* the four fingerprints;
* the rules;
* what counts;
* the start of counting (29 December 2026).

The Gap-down rebound buy now shows Experimental, and the registered forward test still counts it exactly as
registered.
