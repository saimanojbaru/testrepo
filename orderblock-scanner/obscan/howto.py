"""Each trading idea in plain words (0.23.0): what to buy or sell, when to get in, when to get out, the stop rule and
the size, for the Trading ideas tab, its alerts and Telegram. Words only: the paper trades follow ``obscan.strategies``
and ``obscan.shadow``, which nothing here changes, and the app places no order."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .shadow import (
    CONDOR_RISK,
    HOLD_MIN,
    LONG_AWAY,
    LOT,
    PAPER_CAPITAL,
    PREMIUM,
    SHORT_AWAY,
    TRADE_AWAY,
    WIDTH,
    strike_of,
)

PRE_OPEN = "in the pre-open: order between 09:00 and 09:07, filled at the auction price at about 09:08"
EXIT = "at the 15:14 close (the last price before 15:15)"
NO_STOP = "No stop-loss: none was tested."


def rule_how(key: str, value: str, top_n: int) -> str:
    """The rule's trade for any stock, ``value`` being the size a trade in words (₹2,00,000)."""
    size = f"Size {value} a trade, at most {top_n} a day."
    if key == "results_short":
        return f"Sell short {PRE_OPEN}: an intraday short, or sell the stock future. Buy back {EXIT}. {NO_STOP} {size}"
    return f"Buy {PRE_OPEN}. Sell {EXIT}. {NO_STOP} {size}"


def row_how(row: Mapping[str, Any], value: str, trade_value: float) -> str:
    """Today's idea for one stock, as far as it has gone: to enter, entered, closed, dropped or missed."""
    sym, short, state = row["symbol"], row["side"] == "Sell", row["state"]
    price = row.get("entry") or row.get("ref")
    shares = f", about {int(trade_value // price):,} shares at ₹{price:,.2f}" if price else ""
    out_word = "Buy it back" if short else "Sell it"
    if state == "closed" and row.get("entry") and row.get("exit"):
        return (f"{'Sold short' if short else 'Bought'} {sym} at ₹{row['entry']:,.2f} at {row['entry_time']}; "
                f"{'bought back' if short else 'sold'} at ₹{row['exit']:,.2f} at {row['exit_time']}.")
    if state == "open" and row.get("entry"):
        return (f"{'Sold short' if short else 'Bought'} {sym} at ₹{row['entry']:,.2f} at {row['entry_time']}. "
                f"{out_word} {EXIT}. {NO_STOP} Size {value}{shares}.")
    if state == "dropped":
        return f"Not traded: {row.get('note') or 'the auction price no longer kept the rule'}."
    if state == "missed":
        return f"Missed: {row.get('note') or 'the auction price was not seen'}."
    if not row.get("early"):
        return (f"{'Sell' if short else 'Buy'} {sym}: seen at {row['seen']}, after the pre-open stopped taking "
                "orders, so it cannot be entered at the auction price as tested. Paper traded apart.")
    how = f"{'Sell' if short else 'Buy'} {sym} {PRE_OPEN}"
    if short:
        how += " (an intraday short, or sell the stock future)"
    return f"{how}. {out_word} {EXIT}. {NO_STOP} Size {value}{shares}."


def shadow_how(e: Mapping[str, Any], spot: float | None) -> str:
    """A shadow experiment's next trade in plain words, with the exact strikes it would take at NIFTY ``spot``."""
    if e.get("pending"):
        return "Rules pending from the research thread: nothing is traded."
    k = strike_of(spot) if spot else None
    if e["key"] == "wing_ratio":
        text = (f"On {e['expiry']}, NIFTY's expiry day, every 5 minutes from 12:01 to 14:51: when the put is "
                f"unusually dear against the call, buy the call {TRADE_AWAY} points in the money; when unusually "
                f"cheap, buy the put {TRADE_AWAY} points in the money. Current weekly. Size Rs {PREMIUM:,.0f} of "
                f"premium, in whole lots of {LOT}. Sell {HOLD_MIN} minutes after the fill, by 15:14 at the latest. "
                f"{NO_STOP}")
        return text if k is None else (f"{text} With NIFTY at {spot:,.0f} now: the {k - TRADE_AWAY:.0f} call or the "
                                       f"{k + TRADE_AWAY:.0f} put.")
    text = (f"At {e['window']}, the session before the {e['expiry']} expiry: sell the call {SHORT_AWAY} points above "
            f"and the put {SHORT_AWAY} points below the money, and buy the call and the put {LONG_AWAY} points out as "
            f"cover. Current weekly. Size: whole lots of {LOT} keeping ({WIDTH:g} minus the credit) x quantity at or "
            f"under {CONDOR_RISK:.0%} of the Rs {PAPER_CAPITAL / 1e5:g} lakh paper capital, about 4 lots. On the "
            "expiry day close all four the minute after NIFTY closes further from the strike than the 15:19 "
            "straddle's price, else at 15:20. No other stop.")
    return text if k is None else (f"{text} With NIFTY at {spot:,.0f} now: sell the {k + SHORT_AWAY:.0f} call and the "
                                   f"{k - SHORT_AWAY:.0f} put, buy the {k + LONG_AWAY:.0f} call and the "
                                   f"{k - LONG_AWAY:.0f} put.")
