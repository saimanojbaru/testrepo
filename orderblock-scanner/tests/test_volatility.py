"""The Flow tab's volatility line: India VIX against a year of closes, and NIFTY's range so far."""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest

from obscan import vix_history
from obscan.drivers import PriceBook
from obscan.indices import VIX
from obscan.models import Tick
from obscan.volatility import NIFTY_MEDIAN_RANGE, percentile, state_of, volatility
from tests.helpers import ts

ROOT = Path(__file__).resolve().parents[1]


def test_percentile_counts_ties_half():
    closes = (10.0, 20.0, 20.0, 30.0)
    assert percentile(5.0, closes) == 0 and percentile(35.0, closes) == 100
    assert percentile(10.0, closes) == pytest.approx(12.5) and percentile(20.0, closes) == pytest.approx(50.0)


@pytest.mark.parametrize(("pct", "state"), [(0, "calm"), (24.9, "calm"), (25, "normal"), (74.9, "normal"),
                                            (75, "elevated"), (89.9, "elevated"), (90, "stressed"), (100, "stressed")])
def test_states_are_quartiles_and_the_top_decile(pct, state):
    assert state_of(pct) == state


def test_without_a_live_price_the_line_shows_the_last_bundled_close():
    vol = volatility(PriceBook())
    assert not vol["live"] and vol["as_of"] == vix_history.LAST and vol["chg_pct"] is None
    assert vol["vix"] == pytest.approx(vix_history.VIX_CLOSES[-1]) and vol["sessions"] == len(vix_history.VIX_CLOSES)
    assert vol["nifty_range"] is None and vol["nifty_median_range"] == pytest.approx(NIFTY_MEDIAN_RANGE, abs=0.01)


def test_a_live_vix_tick_is_ranked_against_the_year():
    prices = PriceBook()
    prices.on_tick(Tick(VIX.symbol, ts(0, 10, 0), 21.0, prev_close=20.0))
    vol = volatility(prices, (26200.0, 25900.0, 26000.0))
    assert vol["live"] and vol["as_of"] is None and vol["vix"] == 21.0 and vol["chg_pct"] == pytest.approx(5.0)
    assert vol["pct"] == round(percentile(21.0)) and vol["state"] == state_of(percentile(21.0))
    assert vol["nifty_range"] == pytest.approx(1.15)
    assert volatility(prices, (25900.0, 26200.0, 26000.0))["nifty_range"] is None  # no high yet: no range


def test_bundled_history_is_a_year_of_plausible_sessions():
    closes, ranges = vix_history.VIX_CLOSES, vix_history.NIFTY_RANGES
    assert len(closes) >= 240 and len(ranges) >= 240
    assert all(5 < v < 90 for v in closes) and all(0 < r < 10 for r in ranges)
    first, last = date.fromisoformat(vix_history.FIRST), date.fromisoformat(vix_history.LAST)
    assert 330 <= (last - first).days <= 400


def load_script():
    spec = importlib.util.spec_from_file_location("vix_history_script", ROOT / "scripts" / "vix_history.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_generator_writes_the_module_it_reads_back():
    script = load_script()
    closes, ranges = list(vix_history.VIX_CLOSES), list(vix_history.NIFTY_RANGES)
    text = script.render(closes, ranges, vix_history.FIRST, vix_history.LAST)
    assert text == (ROOT / "obscan" / "vix_history.py").read_text(encoding="utf-8")  # regenerating changes nothing
    assert max(len(line) for line in text.splitlines()) <= 120
    candles = [("d0", 0.0, 0.0, 0.0, 100.0), ("d1", 0.0, 103.0, 99.0, 101.0), ("d2", 0.0, 102.0, 100.0, 101.0)]
    assert script.ranges(candles) == [4.0, pytest.approx(1.98, abs=0.001)]  # % of the previous close
