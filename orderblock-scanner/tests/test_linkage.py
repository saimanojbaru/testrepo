from types import SimpleNamespace

import pytest

from obscan.drivers import PriceBook, basket
from obscan.linkage import _nice, flip_map, flip_text, impact_text, plan_impact
from obscan.models import Direction


def k_of(index, symbol):
    return next(m.k for m in basket(index).members if m.symbol == symbol)


def test_plan_impact_is_k_times_the_price_change():
    rows = plan_impact("HDFCBANK", 870.0, 865.0, 880.0)
    nifty = next(r for r in rows if r["index"] == "NIFTY")
    k = k_of("NIFTY", "HDFCBANK")
    assert nifty["at_target"] == pytest.approx(round(k * 10, 2)) and nifty["at_stop"] == pytest.approx(round(-k * 5, 2))
    assert rows == sorted(rows, key=lambda r: -r["share"])  # heaviest index first
    assert plan_impact("IDEA", 10, 9, 12) == []
    assert all(r["share"] >= 0.01 for r in plan_impact("TATASTEEL", 150, 149, 152))
    assert plan_impact("HDFCBANK", 870.0, 865.0, None)[0]["at_target"] is None
    text = impact_text(rows)
    assert text.startswith(f"{rows[0]['index']} +") and "at stop" in text and text.count(";") == 1
    assert "? pts at target" in impact_text(plan_impact("HDFCBANK", 870.0, 865.0, None))


def test_flip_map_reverse_question():
    b = basket("NIFTY")
    book = PriceBook()
    book.last["NIFTY"] = b.level
    for m in b.members:
        book.last[m.symbol] = b.price_at_fit(m)
    zone = SimpleNamespace(direction=Direction.BULL, tf=5, bottom=860.0, top=865.0)
    setups = {"HDFCBANK": SimpleNamespace(zone=zone, state="approaching", grade="A"),
              "RELIANCE": SimpleNamespace(zone=zone, state="extended", grade="B")}
    fm = flip_map("NIFTY", book, setups)
    assert fm["points"] == 50.0  # 0.25% of ~25,900 is ~65, rounded to a readable 50
    assert len(fm["members"]) == 8
    shares = [m["share"] for m in fm["members"]]
    assert shares == sorted(shares, reverse=True)
    hdfc = next(m for m in fm["members"] if m["symbol"] == "HDFCBANK")
    cap = k_of("NIFTY", "HDFCBANK") * book.last["HDFCBANK"]
    assert hdfc["pct"] == pytest.approx(round(50 / cap * 100, 2))
    assert hdfc["zone"]["role"] == "support"
    assert all("zone" not in m for m in fm["members"] if m["symbol"] == "RELIANCE")  # extended: not near
    text = flip_text(fm)
    assert text.startswith("To move NIFTY by 50 pts") and "can support it" in text
    assert flip_map("NIFTY", book, {}, points=100)["points"] == 100
    assert flip_map("NIFTY", PriceBook(), {}) is None and flip_map("NOPE", book, {}) is None


@pytest.mark.parametrize("x, nice", [(65, 50), (130, 100), (260, 200), (9, 5), (0.4, 1.0), (-3, 1.0), (1, 1)])
def test_nice_numbers(x, nice):
    assert _nice(x) == nice
