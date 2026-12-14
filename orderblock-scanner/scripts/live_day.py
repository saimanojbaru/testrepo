"""Run obscan on today's real NSE session, as if the app had been running since 09:15 (README, "Live session").

Data: Upstox's public candle endpoints (no login), fetched with the app's own REST code
(``obscan.feeds.upstox_rest``), the same calls ``UpstoxFeed.history()`` makes. Past sessions are
cached; today's minutes are fetched fresh on every run.

Warm-up: the previous sessions go through the scanner, the price book and the Flow book exactly
as ``Runtime.run()`` does (no alerts). Today: every closed minute goes through ``Runtime.process``,
so alerts, plans, tiers, the tracker and the Flow tab behave as they would live. Two differences
from a phone on a broker feed: minutes arrive as exchange candles (buy/sell split by close
location, not the quote rule), and there are no option quotes (no login).

Usage: python -I scripts/live_day.py OUT_DIR [--fetch] [--report=NAME.json]
Set OBSCAN_ROOT to another checkout (an older version) to run it on the same minutes. The report holds every
alert with its tier and the phone router's decision at the default settings, the tracker's results, the Flow
and pulse messages and the data-health summary.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# OBSCAN_ROOT points at another checkout (an older version) to compare on the same minutes.
sys.path.insert(0, os.environ.get("OBSCAN_ROOT", str(Path(__file__).resolve().parents[1])))

from obscan.bars import bar_from_ohlcv  # noqa: E402
from obscan.config import ScannerConfig  # noqa: E402
from obscan.feeds.upstox import HISTORY_PAD_DAYS  # noqa: E402
from obscan.feeds.upstox_rest import fetch_history, fetch_intraday, resolve_instruments  # noqa: E402
from obscan.indices import VIX  # noqa: E402
from obscan.live import index_extras  # noqa: E402
from obscan.models import Bar  # noqa: E402
from obscan.net import UrllibHttp  # noqa: E402
from obscan.priority import NotifyPrefs, Router  # noqa: E402
from obscan.quality import daily_turnover_cr, suspect_gaps, trim_jumps  # noqa: E402
from obscan.runtime import IdleFeed, Runtime  # noqa: E402
from obscan.settings import DEFAULT_LIVE_SYMBOLS, Settings  # noqa: E402
from obscan.timeutil import ist_day  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
PAUSE = 0.15  # seconds between requests to the public endpoint


def rows(bars: list[Bar]) -> list[list]:
    return [[b.start, b.open, b.high, b.low, b.close, b.volume, b.oi] for b in bars]


def bars_of(symbol: str, raw: list[list]) -> list[Bar]:
    return [bar_from_ohlcv(symbol, int(r[0]), 1, r[1], r[2], r[3], r[4], r[5], r[6]) for r in raw]


def fetch(out: Path, symbols: list[str], extras: list[str], warmup_days: int) -> dict:
    http = UrllibHttp()
    keys = resolve_instruments(http, symbols, optional=extras)
    today = datetime.now(IST).date()
    start = today - timedelta(days=warmup_days + HISTORY_PAD_DAYS)
    yesterday = today - timedelta(days=1)
    cache = out / f"past_{start}_{yesterday}.json"
    past = json.loads(cache.read_text()) if cache.exists() else {}
    now = time.time()
    data = {"keys": keys, "missing": [s for s in [*symbols, *extras] if s not in keys], "past": {}, "today": {},
            "errors": {}, "fetched_at": now}
    for symbol, key in keys.items():
        try:
            if symbol not in past:
                past[symbol] = rows(fetch_history(http, symbol, key, start, yesterday))
                time.sleep(PAUSE)
            intraday = fetch_intraday(http, symbol, key)
            data["today"][symbol] = rows([b for b in intraday if b.start + 60 <= now])
            time.sleep(PAUSE)
        except Exception as exc:  # report and go on: one bad symbol must not stop the day
            data["errors"][symbol] = f"{type(exc).__name__}: {exc}"
    cache.write_text(json.dumps(past))
    data["past"] = past
    (out / "today.json").write_text(json.dumps(data["today"]))
    (out / "meta.json").write_text(json.dumps({k: data[k] for k in ("keys", "missing", "errors", "fetched_at")}))
    return data


def load(out: Path) -> dict:
    meta = json.loads((out / "meta.json").read_text())
    past_file = sorted(out.glob("past_*.json"))[-1]
    return {**meta, "past": json.loads(past_file.read_text()), "today": json.loads((out / "today.json").read_text())}


def run(data: dict, symbols: list[str]) -> tuple[Runtime, list[dict]]:
    settings = Settings()
    alerts: list[dict] = []
    # The phone's router at the default settings, as controller._prefs builds it from a fresh Settings().
    n = settings.notify
    phone = Router(NotifyPrefs(n.level, frozenset(n.core), frozenset(n.muted), n.cooldown_min, n.max_per_hour,
                               n.critical_per_hour, (), n.digest_min))
    rt = Runtime(IdleFeed(symbols), ScannerConfig(timeframes=settings.timeframes), settings.alert_score,
                 sinks=[alerts.append], routers={"phone": phone})
    main = set(symbols)
    # Warm-up as Runtime.run(): the feed's history() returns the watched symbols' past sessions only.
    history = sorted((b for s, raw in data["past"].items() if s in main for b in bars_of(s, raw)),
                     key=lambda b: (b.start, b.symbol))
    day = ist_day(int(time.time()))
    history, rt.jumps = trim_jumps(history, {})
    rt.large_gaps = suspect_gaps(history)
    rt.turnover = daily_turnover_cr(history, today=day)
    for bar in history:
        rt.scanner.handle(bar)
        rt.prices.on_bar(bar)
        rt.flow.on_bar(bar)
    # Index members and VIX stream as light ticks live; here their previous session sets the prior close.
    for s, raw in data["past"].items():
        if s not in main:
            last_day = [b for b in bars_of(s, raw)]
            if last_day:
                final = max(ist_day(b.start) for b in last_day)
                for b in last_day:
                    if ist_day(b.start) == final:
                        rt.prices.on_bar(b)
    rt.status = "live"
    today = sorted((b for s, raw in data["today"].items() for b in bars_of(s, raw)), key=lambda b: (b.start, b.symbol))
    for bar in today:
        rt.process(bar)
    return rt, alerts


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    symbols = list(DEFAULT_LIVE_SYMBOLS)
    extras = [*index_extras(symbols), VIX.symbol]
    data = fetch(out, symbols, extras, Settings().warmup_days) if "--fetch" in sys.argv else load(out)
    name = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--report=")), "report.json")
    rt, alerts = run(data, symbols)
    report = {
        "run_at": datetime.now(IST).isoformat(timespec="seconds"),
        "missing": data["missing"], "errors": data["errors"],
        "bars_today": {s: len(v) for s, v in data["today"].items()},
        "last_minute": max((r[0] for v in data["today"].values() for r in v), default=None),
        "alerts": alerts,
        "results": list(rt.tracker.results),
        "pending": rt.tracker.pending(),
        "flow": rt.flow_message(),
        "pulse": rt.pulse_message(),
        "health": rt.health(),
        "jumps": rt.jumps, "large_gaps": rt.large_gaps,
    }
    (out / name).write_text(json.dumps(report, default=str, indent=1))
    sent = [a for a in alerts if (a.get("route") or {}).get("phone", {}).get("send")]
    print(f"alerts {len(alerts)}, phone buzzes {len(sent)}, results {len(report['results'])}, "
          f"pending {report['pending']}, missing {data['missing']}, errors {len(data['errors'])}")


if __name__ == "__main__":
    main()
