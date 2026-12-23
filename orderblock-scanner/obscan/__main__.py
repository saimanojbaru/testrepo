"""Command line: ``obscan serve | login | config | bot | evaluate | calibrate | fetch | weights``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

from .config import ScannerConfig
from .feeds.simulator import DEFAULT_SYMBOLS


def _parse_csv_args(items: list[str]) -> dict[str, str]:
    files = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"--csv expects SYMBOL=path.csv, got {item!r}")
        symbol, path = item.split("=", 1)
        if not Path(path).is_file():
            raise SystemExit(f"CSV not found: {path}")
        files[symbol.strip().upper()] = path
    return files


def _timeframes(text: str) -> tuple[int, ...]:
    try:
        return tuple(sorted({int(x) for x in text.split(",") if x.strip()}))
    except ValueError as exc:
        raise SystemExit(f"--tf expects comma-separated minutes like 5,15: {exc}") from exc


def _feed_factory(args: argparse.Namespace):
    """A fixed feed for ``--feed sim|replay``; None means "follow the saved settings"."""
    if args.feed == "sim":
        from .feeds.simulator import SimulatedFeed

        if args.symbols:
            symbols = args.symbols.split(",")
            return lambda: SimulatedFeed(symbols=symbols, seed=args.seed, speed=args.speed)
        return lambda: SimulatedFeed.market(seed=args.seed, speed=args.speed)
    if args.feed == "replay":
        from .feeds.replay import ReplayFeed

        files = _parse_csv_args(args.csv or [])
        if not files:
            raise SystemExit("--feed replay needs at least one --csv SYMBOL=path.csv")
        return lambda: ReplayFeed(files, speed=args.speed, warmup_days=args.warmup_days)
    return None


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .server import create_app
    from .settings import SettingsStore

    factory = _feed_factory(args)
    cfg = ScannerConfig(timeframes=_timeframes(args.tf)) if args.tf else None
    # News: the saved feed reads it as Settings say; practice feeds show made-up samples, never the network.
    news = args.news or ("settings" if args.feed == "saved" else "sample")
    app = create_app(factory, cfg, alert_score=args.alert_score, store=SettingsStore(), news_mode=news)
    print(f"obscan: open http://{args.host}:{args.port}  (feed={args.feed})")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


def _load_bars(args: argparse.Namespace) -> tuple[list, list[str], str]:
    if args.csv or args.dir:
        from .feeds.replay import load_csv, load_dir

        files = load_dir(args.dir) if args.dir else _parse_csv_args(args.csv)
        bars = [b for symbol, path in files.items() for b in load_csv(path, symbol)]
        symbols = list(files)
        source = f"{len(files)} CSV file(s)"
    else:
        from .feeds.simulator import SimulatedFeed

        symbols = (args.symbols.split(",") if args.symbols else list(DEFAULT_SYMBOLS))
        bars = SimulatedFeed(symbols=symbols, seed=args.seed, warmup_days=0, profile=args.profile).bars(args.days)
        source = f"SIMULATED {args.profile} data, {args.days} days (not real prices)"
    return bars, symbols, source


def cmd_evaluate(args: argparse.Namespace) -> None:
    from .evaluate import EvalConfig, evaluate

    bars, symbols, source = _load_bars(args)
    cfg = EvalConfig(rr=args.rr, min_score=args.min_score, max_hold_min=args.max_hold,
                     entry=args.entry, cost_bps=args.cost_bps)
    report = evaluate(bars, symbols, ScannerConfig(timeframes=_timeframes(args.tf)), cfg)
    print(f"Source: {source}; {len(bars)} one-minute bars; target {args.rr}R\n")
    print(report.text())
    if args.json:
        Path(args.json).write_text(json.dumps(report.as_dict(), indent=2))
        print(f"\nTrades written to {args.json}")


def cmd_calibrate(args: argparse.Namespace) -> None:
    from .calibrate import collect, report
    from .evaluate import EvalConfig

    bars, symbols, source = _load_bars(args)
    cfg = EvalConfig(rr=args.rr, entry=args.entry, cost_bps=args.cost_bps)
    touches = collect(bars, symbols, ScannerConfig(timeframes=_timeframes(args.tf)), cfg,
                      live=args.live, target=args.target)
    mode = "live timing (entry at the touching bar's close, plan from the card)" if args.live else "study timing"
    target = "the card's first target" if args.target == "card" else f"{args.rr}R"
    print(f"Source: {source}; {len(bars)} one-minute bars; {mode}; target {target}; costs {args.cost_bps} bps\n")
    print(report(touches))
    if args.json:
        Path(args.json).write_text(json.dumps([asdict(t) for t in touches]))
        print(f"\nTouches written to {args.json}")


def cmd_fetch(args: argparse.Namespace) -> None:
    import time as _time
    from datetime import date, timedelta

    from .feeds.replay import save_csv
    from .feeds.upstox_rest import fetch_history, resolve_instruments
    from .net import UrllibHttp

    http = UrllibHttp()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    end = date.fromisoformat(args.to) if args.to else date.today()
    start = date.fromisoformat(args.since) if args.since else end - timedelta(days=30 * args.months)
    keys = resolve_instruments(http, symbols)
    for symbol, key in keys.items():
        bars = fetch_history(http, symbol, key, start, end)
        path = Path(args.out) / f"{symbol}.csv"
        save_csv(bars, path)
        print(f"{symbol:<12} {len(bars):>7} bars -> {path}")
        _time.sleep(0.3)  # stay well inside Upstox rate limits


def cmd_weights(args: argparse.Namespace) -> None:
    from .feeds.replay import load_csv, load_dir
    from .index_weights import estimate, render
    from .indices import INDEX_SYMBOLS, canonical_index

    files = load_dir(args.dir)
    indices = [s for s in files if canonical_index(s)]
    if not indices:
        raise SystemExit(f"no index files in {args.dir}: fetch them first, e.g. obscan fetch --symbols NIFTY,...")
    candidates = [s for s in files if not canonical_index(s)]
    bars = [b for symbol, path in files.items() for b in load_csv(path, canonical_index(symbol) or symbol)]
    fits = []
    for index in sorted({canonical_index(s) for s in indices}, key=INDEX_SYMBOLS.index):
        fit = estimate(index, bars, candidates, last_days=args.days)
        fits.append(fit)
        top = ", ".join(f"{s} {w * 100:.1f}%" for s, w in sorted(fit.shares.items(), key=lambda x: -x[1])[:5])
        print(f"{index:<11} R2 {fit.r2:.4f}  {len(fit.k)} members, weights sum {sum(fit.shares.values()):.3f}: {top}")
    Path(args.out).write_text(render(fits))
    print(f"\nWrote {args.out}")


SECRET_KEYS = {"upstox.api_secret", "kite.api_secret", "telegram.bot_token"}


def _ask(prompt: str, secret: bool = False) -> str:
    import getpass

    value = getpass.getpass(prompt) if secret else input(prompt)
    return value.strip()


def cmd_login(args: argparse.Namespace) -> None:
    from .live import complete_login, login_url
    from .settings import SettingsStore, with_env

    store = SettingsStore()
    settings = store.load()
    auth = with_env(settings).auth(args.broker)
    changes = {}
    if not auth.api_key:
        changes["api_key"] = _ask(f"{args.broker} API key: ")
    if not auth.api_secret:
        changes["api_secret"] = _ask(f"{args.broker} API secret (hidden): ", secret=True)
    if args.broker == "upstox" and args.redirect:
        changes["redirect_uri"] = args.redirect
    if changes:
        settings = settings.with_auth(args.broker, **changes)
        store.save(settings)
    print(f"1. Open this and log in:\n   {login_url(settings, args.broker)}")
    if args.broker == "upstox":
        print(f"   (the app's redirect URL must be exactly {settings.upstox.redirect_uri})")
    redirect = _ask("2. Paste the address the browser ends on (it may show an error page; that is fine):\n   ")
    settings = complete_login(settings, args.broker, redirect)
    store.save(settings)
    print(f"Logged in to {args.broker}; token saved to {store.path} (valid until the overnight reset).")


def _coerce(key: str, value: str):
    if key.endswith(("enabled",)):
        return value.lower() in ("1", "true", "yes", "on")
    if key.endswith(("score", "warmup_days")):
        return int(value)
    return value


def cmd_config(args: argparse.Namespace) -> None:
    import time as _time

    from .settings import SettingsStore, apply_update, public_view

    store = SettingsStore()
    settings = store.load()
    if args.action == "set":
        update: dict = {}
        for item in args.items:
            key, has_value, value = item.partition("=")
            if not has_value:
                if key not in SECRET_KEYS:
                    raise SystemExit(f"use key=value (got {item!r})")
                value = _ask(f"{key} (hidden): ", secret=True)
            section, _, field_name = key.partition(".")
            if field_name:
                update.setdefault(section, {})[field_name] = _coerce(key, value)
            else:
                update[key] = _coerce(key, value)
        try:
            settings = apply_update(settings, update)
        except (ValueError, TypeError) as exc:
            raise SystemExit(f"invalid setting: {exc}") from exc
        store.save(settings)
    print(json.dumps(public_view(settings, _time.time()), indent=2))
    print(f"(stored in {store.path})")


def cmd_record(args: argparse.Namespace) -> None:
    from .costs import instrument_cost_bps
    from .journal import Journal, option_record, option_record_text, record, record_text
    from .protocol import forward_status
    from .settings import SettingsStore, default_path

    folder = Path(args.journal) if args.journal else default_path().parent / "journal"
    journal = Journal(folder)
    outcomes, options = journal.rows("outcome"), journal.rows("option_outcome")
    real = [r for r in outcomes if not r.get("practice")]
    real_options = [r for r in options if not r.get("practice")]
    print(f"Journal: {folder} ({len(journal.days())} day(s), {len(outcomes)} finished plan alert(s))")
    if len(real) < len(outcomes):
        print(f"{len(outcomes) - len(real)} practice result(s) (simulated prices) left out")
    if args.cost_bps:
        print(f"Costs: {args.cost_bps} bps round trip taken off every trade")
    print(record_text(record(real, args.cost_bps)))
    print(option_record_text(option_record(real_options), len(options) - len(real_options)))
    notify = SettingsStore().load().notify
    print(f"Instrument in settings: {notify.instrument}")
    cost = instrument_cost_bps(notify.instrument, notify.trade_value)
    print(forward_status(options, outcomes, notify.instrument, cost).text)


def cmd_bot(_args: argparse.Namespace) -> None:
    import asyncio

    from .controller import Controller
    from .settings import SettingsStore

    store = SettingsStore()
    tg = store.load().telegram
    if not (tg.enabled and tg.bot_token and tg.chat_id):
        raise SystemExit("Telegram is not set up: obscan config set telegram.bot_token telegram.chat_id=ID "
                         "telegram.enabled=true  (find the id with `obscan telegram-detect`)")

    async def run() -> None:
        controller = Controller(store=store, news_mode="settings")  # /news reads the sources Settings ticks
        await controller.start()
        print(f"obscan bot running ({controller.runtime.feed.name}: {controller.runtime.status}). Ctrl-C to stop.")
        if controller.runtime.error:
            print(f"Problem: {controller.runtime.error}")
        try:
            await asyncio.Event().wait()
        finally:
            await controller.stop()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("stopped")


def cmd_telegram_detect(_args: argparse.Namespace) -> None:
    from .settings import SettingsStore
    from .telegram import TelegramClient, detect_chats

    token = SettingsStore().load().telegram.bot_token
    if not token:
        raise SystemExit("set the bot token first: obscan config set telegram.bot_token")
    chats = detect_chats(TelegramClient(token))
    if not chats:
        print("No messages yet: send /start to your bot from Telegram, then run this again.")
    for chat in chats:
        print(f"{chat['chat_id']}  {chat['name']}   -> obscan config set telegram.chat_id={chat['chat_id']}")


def _trade_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--entry", choices=("edge", "close"), default="edge",
                   help="edge: fill at the zone edge on the touching bar; close: fill at that bar's close "
                        "(what an alert lets you do)")
    p.add_argument("--cost-bps", type=float, default=0.0,
                   help="round-trip costs in basis points of the entry price, taken off every trade")


def _data_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--csv", action="append", help="SYMBOL=path.csv of 1-minute bars (repeatable)")
    p.add_argument("--dir", help="folder of SYMBOL.csv files, e.g. from `obscan fetch`")
    p.add_argument("--symbols", help="simulated symbols, comma-separated")
    p.add_argument("--days", type=int, default=20)
    p.add_argument("--profile", choices=("market", "random_walk"), default="market")
    p.add_argument("--seed", type=int, default=3)
    p.add_argument("--rr", type=float, default=2.0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="obscan", description="Live order-block & liquidity scanner")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the live scanner UI")
    serve.add_argument("--feed", choices=("saved", "sim", "replay"), default="saved",
                       help="saved = the feed chosen in settings (simulator until you log in to a broker)")
    serve.add_argument("--symbols", help="simulator symbols, comma-separated")
    serve.add_argument("--csv", action="append", help="SYMBOL=path.csv (replay feed, repeatable)")
    serve.add_argument("--speed", type=float, default=60.0, help="sim/replay speed: 60 = 1 minute per second")
    serve.add_argument("--warmup-days", type=int, default=3)
    serve.add_argument("--seed", type=int, default=7)
    serve.add_argument("--tf", help="timeframes in minutes, e.g. 5,15 (default: from settings)")
    serve.add_argument("--alert-score", type=int, help="default: from settings")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--news", choices=("settings", "live", "sample", "off"),
                       help="the News tab: settings (saved feed default), live, sample (practice default) or off")
    serve.set_defaults(func=cmd_serve)

    ev = sub.add_parser("evaluate", help="measure zone first-touch results against random entries")
    _data_args(ev)
    ev.add_argument("--min-score", type=int, default=0)
    ev.add_argument("--max-hold", type=int, default=120, help="minutes")
    ev.add_argument("--tf", default="5,15")
    ev.add_argument("--json", help="write every simulated trade to this file")
    _trade_args(ev)
    ev.set_defaults(func=cmd_evaluate)

    cal = sub.add_parser("calibrate", help="which setup-card checks separate winning zone touches")
    _data_args(cal)
    cal.add_argument("--tf", default="5,15")
    _trade_args(cal)
    cal.add_argument("--live", action="store_true",
                     help="score only touches the card would have shown, entering at the bar close")
    cal.add_argument("--target", choices=("fixed", "card"), default="fixed",
                     help="fixed: --rr times risk; card: the card's first target")
    cal.add_argument("--json", help="write every scored touch (grade, checks, R, stop distance) to this file")
    cal.set_defaults(func=cmd_calibrate)

    fetch = sub.add_parser("fetch", help="download real 1-minute NSE history from Upstox (no login needed)")
    fetch.add_argument("--symbols", required=True, help="comma-separated NSE symbols, e.g. RELIANCE,SBIN")
    fetch.add_argument("--months", type=int, default=6)
    fetch.add_argument("--since", help="start date YYYY-MM-DD (overrides --months)")
    fetch.add_argument("--to", help="end date YYYY-MM-DD (default today)")
    fetch.add_argument("--out", default="data")
    fetch.set_defaults(func=cmd_fetch)

    weights = sub.add_parser("weights", help="fit index members and weights from fetched 1-minute data")
    weights.add_argument("--dir", required=True, help="folder with index CSVs (NIFTY.csv, ...) and candidate members")
    weights.add_argument("--days", type=int, default=40, help="sessions to fit on; keep them after the last rebalance")
    weights.add_argument("--out", default="obscan/index_members.py")
    weights.set_defaults(func=cmd_weights)

    login = sub.add_parser("login", help="daily broker login; saves the access token")
    login.add_argument("broker", choices=("upstox", "kite"))
    login.add_argument("--redirect", help="Upstox redirect URL registered for your app")
    login.set_defaults(func=cmd_login)

    config = sub.add_parser("config", help="show or change saved settings")
    config.add_argument("action", choices=("show", "set"))
    config.add_argument("items", nargs="*", help="key=value, e.g. feed=upstox symbols=RELIANCE,SBIN "
                        "telegram.chat_id=123 telegram.enabled=true; a secret key alone prompts for it")
    config.set_defaults(func=cmd_config)

    rec = sub.add_parser("record", help="how the app's plan alerts have done live, from its journal")
    rec.add_argument("--journal", help="journal folder (default: the journal next to settings.json)")
    rec.add_argument("--cost-bps", type=float, default=0.0, help="round-trip costs to take off, in bps")
    rec.set_defaults(func=cmd_record)

    bot = sub.add_parser("bot", help="run headless with Telegram alerts (no web UI)")
    bot.set_defaults(func=cmd_bot)

    detect = sub.add_parser("telegram-detect", help="list chats that messaged your bot (to find your chat id)")
    detect.set_defaults(func=cmd_telegram_detect)
    return parser


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
