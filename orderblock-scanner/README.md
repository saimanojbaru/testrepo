# obscan: live order blocks & liquidity for NSE F&O underlyings

A personal scanner in the spirit of order-block.com. It watches a list of F&O stocks, finds
**order blocks** (supply/demand zones), **liquidity pools** (swing highs/lows, equal highs/lows,
previous-day and opening-range levels) and **liquidity sweeps**. Every zone gets a 0-100 score with
the reasons shown, and you get an alert when price taps a fresh zone.

![obscan UI on simulated data](docs/screenshot.png)

> The screenshot shows **simulated** data. Nothing here is investment advice.

## Ways to run it

| Where | What runs where | Alerts |
|-------|-----------------|--------|
| **Android app** (`android/`) | Everything on the phone: the scanner runs in a background service, the screen is the same UI as the desktop. No PC or server. | Phone notifications, plus Telegram if enabled |
| **Telegram bot** | Inside the Android app, or headless with `obscan bot` (on a PC, a server, or the phone itself under Termux) | Telegram messages; commands like `/near` and `/zones SBIN` |
| **Desktop browser** | `obscan serve` on your PC, UI at `http://127.0.0.1:8000` | Browser notifications |

All three use the same Python engine and the same settings, and they support **Upstox** and
**Zerodha Kite** for live data. The simulator works with no account at all.

## Android app

<img src="docs/phone.png" alt="obscan on a phone (simulated data)" width="280" align="right">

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

**Status.** The APK builds (about 40 MB: Python 3.13 for arm64 phones and x86_64 emulators) with no
Android lint errors. Two parts are tested: the login-redirect detection (JVM unit tests), and the
bundled Python engine, which runs without any web framework exactly as packaged. The app has **not** been
run on a phone or emulator yet, so expect small fixes on first launch. It is signed with a debug key: fine
for installing yourself, not for publishing. An update installs over the old app only if it was built with
the same debug key (the same machine).

## Broker setup

**Upstox.** Create an app in the Upstox developer console. Set its redirect URL to exactly
`https://127.0.0.1/obscan-login` (or put your own in Settings; they must match). Copy the API key and secret.

**Zerodha Kite.** You need a Kite Connect app with market-data access (a paid subscription) from
developers.kite.trade. Set the redirect URL to `https://127.0.0.1/obscan-login`.

**Symbols.** Plain NSE names (`RELIANCE, SBIN, TMPV`). Upstox also accepts instrument keys such as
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

Alerts are batched every few seconds. You get zone events at or above your score, sweeps of major
levels, and PDH/PDL breakouts; minor BOS/CHoCH events are left out. The bot answers only your chat id.

| Command | |
|---|---|
| `/status` | feed state and any problem (e.g. expired login) |
| `/near` | symbols trading in or near a zone |
| `/zones SBIN` | the nearest active zones for one symbol |
| `/score 70` | only alert on zones scoring 70+ |
| `/mute 30`, `/unmute` | pause alerts |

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
pytest --cov                   # 111 tests, ~98% coverage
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

## How detection works

All logic is **causal**: a detector only reads bars that have already closed. `tests/test_causality.py`
checks this: a run on any prefix of the data reproduces the full run's events exactly.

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
- Option chain / OI confluence is **not** implemented yet.

## Layout

```
obscan/
  bars.py structure.py orderblocks.py liquidity.py zones.py scoring.py engine.py   detection (causal)
  evaluate.py        edge test vs random entries
  runtime.py         feed -> engine loop, alert fan-out (no web framework)
  controller.py      owns the runtime, restarts on settings change, API routes shared by desktop and phone
  settings.py live.py  saved settings, token expiry, broker login
  telegram.py        bot: batched alerts + commands (long polling, no webhook)
  mobile.py          entry points called from the Android app
  server.py          FastAPI + WebSocket for the desktop
  net.py             stdlib HTTP client
  feeds/             simulator, CSV replay, upstox(+_rest), kite, socket runner, protowire
  web/               vanilla JS UI (+ transport.js: HTTP/WebSocket or Android bridge)
android/             Kotlin shell: foreground service, WebView, broker login screen
```
