"""Command line: ``obscan serve | evaluate | kite-login``."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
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
    if args.feed == "sim":
        from .feeds.simulator import SimulatedFeed

        symbols = args.symbols.split(",") if args.symbols else None
        return lambda: SimulatedFeed(symbols=symbols, seed=args.seed, speed=args.speed)
    if args.feed == "replay":
        from .feeds.replay import ReplayFeed

        files = _parse_csv_args(args.csv or [])
        if not files:
            raise SystemExit("--feed replay needs at least one --csv SYMBOL=path.csv")
        return lambda: ReplayFeed(files, speed=args.speed, warmup_days=args.warmup_days)
    from .feeds.kite import KiteFeed

    instruments = [s.strip() for s in (args.symbols or os.environ.get("KITE_SYMBOLS", "")).split(",") if s.strip()]
    api_key, token = os.environ.get("KITE_API_KEY", ""), os.environ.get("KITE_ACCESS_TOKEN", "")
    return lambda: KiteFeed(api_key, token, instruments, warmup_days=args.warmup_days)


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .server import create_app

    cfg = ScannerConfig(timeframes=_timeframes(args.tf))
    app = create_app(_feed_factory(args), cfg, alert_score=args.alert_score)
    print(f"obscan: open http://{args.host}:{args.port}  (feed={args.feed})")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


def cmd_evaluate(args: argparse.Namespace) -> None:
    from .evaluate import EvalConfig, evaluate

    if args.csv:
        from .feeds.replay import load_csv

        files = _parse_csv_args(args.csv)
        bars = [b for symbol, path in files.items() for b in load_csv(path, symbol)]
        symbols = list(files)
        source = f"{len(files)} CSV file(s)"
    else:
        from .feeds.simulator import SimulatedFeed

        symbols = (args.symbols.split(",") if args.symbols else list(DEFAULT_SYMBOLS))
        bars = SimulatedFeed(symbols=symbols, seed=args.seed, warmup_days=0, profile=args.profile).bars(args.days)
        source = f"SIMULATED {args.profile} data, {args.days} days (not real prices)"
    cfg = EvalConfig(rr=args.rr, min_score=args.min_score, max_hold_min=args.max_hold)
    report = evaluate(bars, symbols, ScannerConfig(timeframes=_timeframes(args.tf)), cfg)
    print(f"Source: {source}; {len(bars)} one-minute bars; target {args.rr}R\n")
    print(report.text())
    if args.json:
        Path(args.json).write_text(json.dumps(report.as_dict(), indent=2))
        print(f"\nTrades written to {args.json}")


def cmd_kite_login(_args: argparse.Namespace) -> None:
    from .feeds.kite import login_flow

    api_key, secret = os.environ.get("KITE_API_KEY"), os.environ.get("KITE_API_SECRET")
    if not api_key or not secret:
        raise SystemExit("Set KITE_API_KEY and KITE_API_SECRET first.")
    token = login_flow(api_key, secret)
    print("\nAccess token generated (valid until ~6 AM tomorrow). Set it for this shell:")
    print(f"  export KITE_ACCESS_TOKEN={token}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="obscan", description="Live order-block & liquidity scanner")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the live scanner UI")
    serve.add_argument("--feed", choices=("sim", "replay", "kite"), default="sim")
    serve.add_argument("--symbols", help="comma-separated; for kite use NSE:RELIANCE,NSE:SBIN")
    serve.add_argument("--csv", action="append", help="SYMBOL=path.csv (replay feed, repeatable)")
    serve.add_argument("--speed", type=float, default=60.0, help="sim/replay speed: 60 = 1 minute per second")
    serve.add_argument("--warmup-days", type=int, default=3)
    serve.add_argument("--seed", type=int, default=7)
    serve.add_argument("--tf", default="5,15", help="timeframes in minutes, e.g. 5,15 or 1,5,15")
    serve.add_argument("--alert-score", type=int, default=60)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(func=cmd_serve)

    ev = sub.add_parser("evaluate", help="measure zone first-touch results against random entries")
    ev.add_argument("--csv", action="append", help="SYMBOL=path.csv of 1-minute bars (repeatable)")
    ev.add_argument("--symbols", help="simulated symbols, comma-separated")
    ev.add_argument("--days", type=int, default=20)
    ev.add_argument("--profile", choices=("market", "random_walk"), default="market")
    ev.add_argument("--seed", type=int, default=3)
    ev.add_argument("--rr", type=float, default=2.0)
    ev.add_argument("--min-score", type=int, default=0)
    ev.add_argument("--max-hold", type=int, default=120, help="minutes")
    ev.add_argument("--tf", default="5,15")
    ev.add_argument("--json", help="write every simulated trade to this file")
    ev.set_defaults(func=cmd_evaluate)

    login = sub.add_parser("kite-login", help="generate today's Kite access token")
    login.set_defaults(func=cmd_kite_login)
    return parser


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
