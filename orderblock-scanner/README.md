# obscan: live order blocks & liquidity for NSE F&O underlyings

A personal scanner in the spirit of order-block.com. It watches the F&O stocks and the six option
indices (NIFTY, SENSEX, BANKNIFTY, BANKEX, FINNIFTY, MIDCPNIFTY), finds
**order blocks** (supply/demand zones), **liquidity pools** (swing highs/lows, equal highs/lows,
previous-day and opening-range levels) and **liquidity sweeps**, and turns each stock into **one plan**:
which way, where to enter, where the stop and targets are, and a **grade** whose meaning was measured
on a year of real NSE data.

![obscan UI on practice data](docs/screenshot.png)

> The screenshots show **practice (simulated)** data. Nothing here is investment advice.

> **Read this first.** On 102 stocks the grade was never tuned on, a grade-A plan taken the way the app
> alerts you (entry at the close of the minute that touched the zone) made **+0.12R ± 0.04 per trade on the
> underlying, before costs**. That edge is gone at about **2 basis points** of round-trip cost. On these
> stops, a liquid stock option's spread and charges cost **0.14-0.43R** per trade. So on paper **no grade pays
> for itself in options**. The app now prints that sum next to every option it suggests, records every
> alert and its outcome, and marks practice data. It has not been run live yet. `obscan record` (or the
> record strip in the Priority tab) is how you find out what it does on your own screen.

## What you see

**The market screen** answers "where is the action?" in one glance, live:

- **Indices** first: NIFTY, SENSEX, BANKNIFTY, BANKEX, FINNIFTY and MIDCPNIFTY with price, day change, structure
  direction and a sparkline. Tap one for its context card: direction, the nearest support and resistance zones,
  day range and the last sweep or break. Indices get **no grade and no trade plan** (see *Indices* below for why).
  Each index tile has a thin bar showing how much of the index's weight is rising right now.
- **What is moving each index**: the index card shows the move split into points by stock and by sector,
  breadth inside the index weighted by size, and how concentrated the move is (see *Index drivers*).
- **Breadth** in the header: how many stocks are up vs down since yesterday's close.
- **Sector chips**, strongest first, each with its up/down split. Tap one to filter everything below.
- **Since the open**: every stock's move from 09:15 as a line, with NIFTY as a dashed reference line so you can
  see who is beating the market; the three strongest and weakest are named, and a dot strip on the right shows
  today's spread. The 13:00-15:30 band is marked because it is where
  zone trades did best in the backtest (see *Setup grade*). Tap a line to open that stock.
- **Setups now**: the stocks with an A or B setup that are in or near their zone, with entry, stop and target.
  Only A held up on stocks the grade was not built on; B is listed for context.
- **Tiles** for every stock, sortable by strongest, best setup or weakest: price, % change, sparkline,
  grade, and state (*in zone*, *near zone*, *extended*, *caution*...). Tiles glide to their new place when the
  ranking changes, but stay put while you are touching or scrolling, so a tap always lands on the stock you meant.
  Only a grade-A tile glows. A tile that has had no price for two minutes during market hours fades and says
  how old its price is; the header counts them.

**The decision card** (tap any stock; on a phone it slides up from the bottom):

- Bias (bullish/bearish), **grade A/B/C**, state, and rank by strength.
- One sentence that says what to do, e.g. *"0.32% from 5m demand 787.80-789.40. Wait for the pullback;
  stop 787.64, target 794.20 (1:2.7)."*
- A price **ladder** (stop, zone, entry, now, T1, T2), the numbers (risk as % of price, R:R, VWAP, day range,
  zone quality, CE or PE), and a **checklist** showing which of the grade's checks pass.
- *Open chart with plan* draws entry, stop and targets on the candlestick chart.
- If the stock is in an index, its weight there and how many points it added or took away today, e.g.
  *"Weight in BANKNIFTY 19.4% · NIFTY 11.1% · −38.2 pts to BANKNIFTY today"*.
- **Index impact of the plan**: what the stock reaching its target or stop would do to each index it is in, in
  points, e.g. *"NIFTY +6.1 pts at target, −2.3 at stop"* (see *Stock to index*).
- **In options**: the nearest-to-the-money and one-out contracts, priced at the plan's entry, stop and target,
  with spread, risk per lot, costs in R and the grade's measured edge minus those costs (see *Option overlay*).

**The index card** adds **What it takes**: for each heavyweight, how far it alone would have to move to shift the
index by a set number of points, and whether it is sitting at a zone that could support or cap it.

**Priority** (the side panel; a tab on the phone) is the alert feed, sorted by what matters:
critical and high first, each with why it got that tier and whether it was sent to the phone, desktop or
Telegram (or held back, and why). *All* shows everything. Each row has *Seen*, *Snooze 1h* and *Mute today*.
A strip at the top shows the app's own record: how its plan alerts actually ended, by grade.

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

<img src="docs/phone.png" alt="obscan on a phone: market screen, and the BANKNIFTY card showing what is moving it (practice data)" width="440" align="right">

**Get the APK.** Either run the *obscan Android APK* workflow from the repository's Actions tab
(it shows up once the workflow file is on the default branch) and download the artifact, or build
locally with Android Studio or the Android SDK:

```bash
cd orderblock-scanner/android
./gradlew assembleDebug        # needs JDK 17+, Python 3.13 on PATH, Android SDK (platform 36)
# -> app/build/outputs/apk/debug/app-debug.apk
```

Install it by opening the APK on the phone (allow "install unknown apps" for your file manager).
It needs Android 7.0+ on a 64-bit phone (almost every phone since 2017).

**First run.** Open *⚙ Settings*:

1. Pick **Upstox** or **Zerodha Kite**, enter the API key and secret (see *Broker setup*), tap **Save**.
2. Tap **Log in**. The broker's own login page opens inside the app. The app catches the redirect
   and exchanges the code itself. **Do this every trading morning**: Upstox tokens expire at
   03:30 and Kite tokens at 06:00.
3. Allow notifications, and allow the app to ignore battery optimisation when asked. Without that,
   Android may freeze the scanner when the screen is off.

While it runs you'll see an ongoing "obscan" notification with the feed status and a *Stop scanner*
button. Back closes the screen but keeps scanning; *Stop scanner* ends it.

**How it works.** A Kotlin shell (`android/app/src/main/java/com/obscan/app/`) runs the Python
package through [Chaquopy](https://chaquo.com/chaquopy/). The engine lives in a foreground service
with a partial wake lock. The WebView loads the bundled UI and talks to Python over a JS bridge,
not a network port. Settings and broker tokens are stored in app-private storage with backups
switched off.

**Status.** Version 0.6.0. The APK builds (about 40 MB: Python 3.13 for arm64 phones and x86_64 emulators)
with no Android lint errors. The phone's Back button closes the decision card first, then returns to the
market screen, then leaves the app (the scanner keeps running). Only critical and high alerts make a sound;
the rest arrive silently. Two parts are tested: the login-redirect detection (JVM unit tests), and the
bundled Python engine, which runs without any web framework exactly as packaged. The app has **not** been
run on a phone or emulator yet, so expect small fixes on first launch. It is signed with a debug key: fine
for installing yourself, not for publishing. An update installs over the old app only if it was built with
the same debug key (the same machine).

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
its own level (default *high and up*), so the chat gets grade-A plan touches, stops on grade-A plans and major
index sweeps and breakouts, not every zone event. Zone touches on an **index** are always *low* (they lost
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
| `/option SBIN`, `/option NIFTY PE` | the plan in option terms: contract, spread, risk per lot, costs in R, edge minus costs |
| `/priority` | today's critical and high alerts |
| `/digest` | alerts held back by the cooldown or the hourly cap |
| `/level high` | which tiers reach this chat (critical, high, medium, low) |
| `/record` | how the app's plan alerts have actually done, by grade |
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
pytest --cov                   # 229 tests, ~98% coverage
```

Other feeds: `obscan serve --feed replay --csv RELIANCE=reliance_1m.csv` (1-minute
`timestamp,open,high,low,close,volume[,oi]`, naive times read as IST). `obscan fetch --symbols RELIANCE,SBIN --months 6`
downloads real 1-minute NSE history from Upstox's public candle API (no login needed).

Settings live in `~/.obscan/settings.json` (file mode 600; move it with `OBSCAN_HOME`). API secrets can come from
`UPSTOX_API_SECRET` / `KITE_API_SECRET` instead, so they never touch the disk. The server binds to 127.0.0.1 and has
no login; instead it refuses requests with a foreign `Host` header and any POST that is not same-origin JSON, so
another website open in your browser can't change your settings.

## Does it work? Real backtest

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
  (A −0.18 to −0.22R). Futures or cash can get near 2 bps; a stock option rarely does (see *Option overlay*).
- Volume: about 0.055 grade-A plan touches per stock per day, roughly 2-3 a day on a 47-stock watch list.

Reproduce: `obscan fetch` the stocks, then `obscan evaluate --dir data --entry close` and
`obscan calibrate --dir data --live [--target card] [--cost-bps 2] [--json touches.json]`.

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

| Grade | First half | Second half | Share of touches |
|-------|-----------|-------------|------------------|
| A | **+0.172R** ± 0.027 (n = 2,222) | **+0.155R** ± 0.028 (n = 2,054) | about 23% |
| B | +0.061R ± 0.019 (n = 4,437) | +0.068R ± 0.019 (n = 4,398) | about 49% |
| C | +0.023R ± 0.025 (n = 2,462) | +0.018R ± 0.024 (n = 2,821) | about 28% |

That was the study at the edge fill. At the live fill on 102 held-out stocks (see *Re-measured* above) an A is
worth about **+0.12R**, a B nothing and a C +0.03R, all before costs. That is still small;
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

## Priority updates

Every alert gets a **tier** and a one-line reason, from fixed rules rather than a blended score:

| Tier | What | Why it is there |
|---|---|---|
| **critical** | a grade-A plan touch: price reached the zone the card names | the only alert with a measured edge (+0.12R held out) |
| **high** | the zone behind a grade-A plan broke (the stop went); a major sweep or PDH/PDL breakout on an index | something you would act on now |
| **medium** | a grade-B plan touch; a major sweep or breakout on a stock with 5%+ weight in an index; an index CHoCH | worth a look, no tested edge |
| **low** | everything else: grade C, zone events on indices, structure breaks, minor levels | context; kept in the list |

Each channel (phone, desktop, Telegram) has a router that decides, in this order: below your **level**
(default *high*; *core* symbols count one step louder, but never critical) → **muted** symbol → **snoozed** →
**duplicate** within 5 minutes → **cooldown** per symbol (default 5 minutes) → **hourly cap** (default 10).
Critical skips the cooldown and the cap. Anything held back stays in the Priority list with its reason and
appears in `/digest`. Settings → Notifications holds the levels, core and muted symbols, cooldown, cap and the
desktop-notification switch. The badge counts only critical and high.

## Stock to index: what a move means for the index

Because an index is Σ kᵢ·Pᵢ (see *Index drivers*), a stock's plan converts exactly into index points:
`k × (target − entry)` and `k × (stop − entry)`. Alerts, cards and tiles show this for each index where the stock
has at least 1% weight. The reverse, on the index card and `/flip`: for a target move of N points (default about
0.25% of the index), how far each of the eight heaviest members alone would have to move, and which of them are
in or near a zone that could support or cap that move.

Two things the review asked for were left out on purpose. **Breadth as a gate**: the pre-registered test
(see *Index drivers*) found breadth and concentration do not predict the next index move, so it is shown, not
used to block alerts. **Lead-lag** ("stock X leads the index by N minutes"): the index is computed from its
members in real time, so a member can only appear to lead through stale quotes; any lag found would be a data
artefact.

## Option overlay

`/option SBIN`, `/api/option/SBIN` and the card's *In options* section turn the plan into option terms with live
quotes (Upstox or Kite; simulated quotes in practice mode, clearly marked). For the nearest-to-the-money and one-out
contract on the nearest expiry (flagged when it expires today): implied volatility from the mid price (Black-Scholes, 6.5% rate),
premium at the plan's entry, stop and target, **spread**, exchange **charges** (brokerage ₹20 an order, STT
0.1% on the sell side, exchange 0.0355%, GST 18%, stamp 0.003%), **risk per lot**, **costs in R**, reward/risk
after costs, delta, time decay per day, lots for your *risk per trade*, and **the grade's measured edge minus the
costs**. Indices have no plan, so for an index the overlay uses the nearest support or resistance zone as the
stop (or 0.3%) and the next one as the target, and says these are levels, not a tested signal.

Example: RELIANCE ATM call with a 0.28% stop. Costs are 0.14R at a ₹0.20 spread, 0.23R at ₹0.50 and 0.43R at
₹1.50. Grade A's edge is 0.12R. The card prints that subtraction every time.

## Journal and your own record

Every alert (with its tier, plan and where it was sent), every outcome and every settings change (the key
names, never the values) is written to `~/.obscan/journal/YYYY-MM-DD.jsonl` (file mode 600, kept 365 days).
Each plan alert is followed live: stop first, then target (2R unless the plan has one), else closed at the
lesser of 120 minutes and 15:25 at the last price. `obscan record [--cost-bps 2]`, `/record`, `GET /api/record` and the
record strip show win rate, average R and a day-clustered error by grade, with a warning until there are 30 trades.
After a few weeks of live use this is the number to trust over any backtest here.

## Health, data age and practice mode

- **Practice mode**: on the simulator or a CSV replay, every alert says **[Practice]** and the header says so.
- **Data age**: each tile knows when its last price arrived; older than two minutes in market hours, it is
  marked stale. `GET /api/health` lists the feed, its last error, stale symbols, open plans, the journal folder
  and each channel's level.
- **Not done**: broker tokens on Android are in app-private storage with backups off, but not yet wrapped in the
  Android Keystore. Missing bars after a reconnect are not backfilled (injecting late bars into a live aggregator
  can reorder events); the stale marker shows the gap instead. There is no earnings/RBI calendar and no F&O ban
  list (no reliable free source), and no market-regime switch (it would be an untested rule).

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
- Option **prices and costs** are now shown (see *Option overlay*). OI confluence is **not**: that includes the
  "long build-up / short covering" tags order-block.com shows, which need futures open-interest subscriptions on
  both brokers.
- Grades come from trades on the underlying, before costs. Grade A breaks even at about 2 bps; typical option
  costs on these stops are 0.14-0.43R, more than grade A's +0.12R. A grade-A setup is expected to lose on the
  option unless the spread is very tight and the move fast.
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
  evaluate.py        edge test vs random entries; edge or close fill, costs, day-clustered errors
  calibrate.py       which checks separate winning touches, by half; grade table; --live plan touches
  session.py         day open/high/low, VWAP, path from the open
  insights.py        per-stock setup: bias, entry zone, stop, targets, checks, grade, plain-English action
  pulse.py sectors.py  market snapshot: ranked tiles, indices, breadth, sectors, picks, since-open paths
  indices.py         the six option indices: one name, each broker's key
  drivers.py         index drivers: points by stock and sector, weighted breadth, concentration, correlations
  index_weights.py   `obscan weights`: fits each index's share counts (NNLS, pure Python)
  index_members.py   the fitted baskets (generated)
  priority.py        alert tiers and per-channel routing: level, mute, snooze, dedupe, cooldown, hourly cap
  linkage.py         plan -> index points, and the reverse "what it takes" map
  options.py         option overlay: contracts, quotes, Black-Scholes IV, charges, costs in R
  journal.py         daily JSONL journal, live plan tracking, `obscan record`
  runtime.py         feed -> engine loop, alert fan-out, staleness (no web framework)
  controller.py      owns the runtime, restarts on settings change, API routes shared by desktop and phone
  settings.py live.py  saved settings, token expiry, broker login
  telegram.py        bot: batched alerts + commands (long polling, no webhook)
  mobile.py          entry points called from the Android app
  server.py          FastAPI + WebSocket for the desktop
  net.py             stdlib HTTP client
  feeds/             simulator, CSV replay, upstox(+_rest), kite, socket runner, protowire
  web/               vanilla JS UI: market.js (tiles, chips, picks), since.js (since-open chart),
                     card.js (decision card), chart.js, fx.js (tweens, FLIP), transport.js (HTTP/WebSocket or Android bridge)
android/             Kotlin shell: foreground service, WebView, broker login screen
```
