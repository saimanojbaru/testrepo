# obscan: live order blocks & liquidity for NSE F&O underlyings

A personal, self-hosted scanner in the spirit of order-block.com. It watches a list of F&O
stocks, detects **order blocks** (supply/demand zones), **liquidity pools** (swing highs/lows,
equal highs/lows, previous-day and opening-range levels) and **liquidity sweeps**. It scores every
zone 0-100 and tells you *why* each zone got its score. It also alerts you when price taps a fresh zone.

![obscan UI on simulated data](docs/screenshot.png)

> The screenshot shows **simulated** data. Nothing here is investment advice.

## Quick start

```bash
cd orderblock-scanner
pip install -e .[dev]          # Python 3.11+
obscan serve                   # simulated market at 60x speed → http://127.0.0.1:8000
pytest --cov                   # 74 tests, ~97% coverage
```

## Data feeds

| Feed | Command | Notes |
|------|---------|-------|
| Simulator | `obscan serve --feed sim --speed 120` | Synthetic regime-switching market. Use it to learn the UI. |
| CSV replay | `obscan serve --feed replay --csv RELIANCE=reliance_1m.csv --csv SBIN=sbin_1m.csv` | 1-minute bars: `timestamp,open,high,low,close,volume[,oi]`. Naive times are read as IST. |
| Zerodha Kite (live) | see below | Needs a Kite Connect app **with market data**. |

### Live with Kite Connect

```bash
pip install -e .[kite]
export KITE_API_KEY=... KITE_API_SECRET=...
obscan kite-login                       # once per day; prints `export KITE_ACCESS_TOKEN=...`
export KITE_ACCESS_TOKEN=...
obscan serve --feed kite --symbols NSE:RELIANCE,NSE:HDFCBANK,NSE:SBIN,NSE:ICICIBANK
```

Use **spot** symbols (`NSE:`) for structure: they have real volume and no expiry roll. Trade the
options however you like. The adapter (`obscan/feeds/kite.py`) is tested against fakes, not against
a live account, so expect to adjust it on day one. Other brokers (Upstox, Dhan, Fyers, Angel One)
need about 100 lines each: implement `history()` and `stream()` from `obscan/feeds/base.py`.

## How detection works

All logic is **causal**: a detector only reads bars that have already closed. `tests/test_causality.py`
proves it by checking that a run on any prefix of the data reproduces the full run's events exactly.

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

Every threshold is a field on `obscan.config.ScannerConfig`.

## The most important command: `obscan evaluate`

```bash
obscan evaluate --csv RELIANCE=reliance_1m.csv --csv SBIN=sbin_1m.csv --rr 2
obscan evaluate --profile random_walk     # control group: must show no edge
```

For every **first touch** of a zone it simulates the textbook trade on the underlying: entry at the
proximal edge, stop just beyond the distal edge, target at 2R, and exit at 120 minutes or 15:25.
It compares the result with the **same trade from random bars at the same time of day**, and reports
results by score bucket and direction.

Results on synthetic data (8 symbols × 20 days):

| Data | Zone trades | Random entries | Verdict |
|------|-------------|----------------|---------|
| Random walk (control) | +0.025R ±0.040 | +0.024R ±0.013 | no edge, as it must be |
| Momentum-heavy synthetic market | −0.177R ±0.043 | +0.122R ±0.015 | fading into zones **loses** |

The second row is synthetic and says nothing about NSE. It does show that a zone can look textbook on
the chart and still be a losing trade. Run this on 2-3 months of your own 1-minute history before you
trust any score. If high-score zones don't beat the baseline on your stocks, the score is decoration.

## Options caveats

- Zones are drawn on the **underlying**. A correct reaction that takes 90 minutes can still lose money on a
  bought option through theta and IV crush. Prefer zones that react fast, or structures that don't bleed.
- The zone panel shows the distance from price to the invalidation level. Multiply by your option's delta
  to estimate the premium at risk before entering.
- Option chain / OI confluence is **not** implemented yet. It is the next layer worth adding.

## Layout

```
obscan/
  bars.py         ticks → 1m → N-minute bars (causal), buy/sell split
  structure.py    swings, BOS/CHoCH
  orderblocks.py  zone construction from a structure break
  liquidity.py    BSL/SSL pools, EQH/EQL, sweeps vs breakouts
  zones.py        zone lifecycle + rescoring
  scoring.py      explainable 0-100 score
  engine.py       per-symbol / per-timeframe streaming engine
  evaluate.py     edge test vs random entries
  server.py       FastAPI + WebSocket (localhost only, no auth)
  feeds/          simulator, CSV replay, Kite
  web/            vanilla JS + TradingView Lightweight Charts (Apache-2.0, vendored)
```

Keep the server on `127.0.0.1`. It has no authentication.
