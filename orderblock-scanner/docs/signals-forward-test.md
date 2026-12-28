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

## The shadow bucket

Two NIFTY options paper experiments sit in a bucket of their own, [`obscan/shadow.py`](../obscan/shadow.py):

| Experiment | When |
|---|---|
| Expiry-day wing ratio | on NIFTY's expiry day, 13:00-14:50 |
| Expiry-eve iron fly | at 15:20 on the session before NIFTY's expiry |

NIFTY's expiry is the Tuesday. When that Tuesday is a fixed-date holiday, it moves to the session before. Festival
holidays are not known to the app.

Their exact rules are to come from the research thread. Until they are written into `shadow.py`, the experiments
trade nothing, and the tab shows their next window and "rules pending".

Once they have rules, their paper trades go to their own file (`strategies/shadow.jsonl`, never `trades.jsonl`). Each
trade carries the bucket `"shadow"` and a fingerprint of the experiment's rules, and the bucket has its own tally.
They are **never counted with the registered test**. The registered tally reads only rows whose rule is one of its
two, so a shadow row could not enter it even by mistake.
