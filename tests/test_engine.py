import numpy as np
import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from orb.engine import Entry, UnpricedPosition, fill_exits, find_entry, simulate, size
from orb.strategy import Strategy, candidates, opening


def tape():
    return np.array([[10.0, 11.0, 9.0, 10.5, 5000.0]] * 10)


def test_range_excludes_signal_minute_and_missing_is_not_imputed():
    bars = tape()[None]
    before = opening(bars, 5)
    bars[:, 5:, 1] = 700
    assert before[1].tolist() == opening(bars, 5)[1].tolist() == [11.0]
    bars[:, 1, :] = np.nan
    assert np.isnan(opening(bars, 5)[4][0])


def test_ranking_and_exact_thresholds():
    syms = np.array(["A", "B", "C", "D", "E"])
    features = pd.DataFrame(
        {"atr": [1, 1, 0.5, 1, 1], "adv": [1e6] * 5, "action": [False] * 5}
    )
    op = np.array([6, 6, 6, 5, 6])
    sig = (op, op + 1, op - 1, op + 0.5, np.array([10, 20, 30, 40, 5]))
    idx, _, rv = candidates(
        Strategy(), "2024-01-02", syms, features, sig, np.array([10] * 5), set()
    )
    assert syms[idx].tolist() == ["B", "A"]
    assert rv[0] == 1


def test_gap_partial_stop_and_same_bar_ordering():
    cfg = Strategy(window=2)
    b = tape()
    assert find_entry(b, 1, 11, cfg) is None
    b[3, :4] = [12, 13, 11, 12]
    e = find_entry(b, 1, 11, cfg)
    assert e == Entry(3, 12, 3, 11)
    exits, ambiguous = fill_exits(b, e, 100, 1, 0.5, cfg)
    assert ambiguous and exits[0].price == 11.5
    stress = cfg.vary(delay=1, participation=0.01)
    b[4, :4] = [12, 14, 11.8, 12]
    e = find_entry(b, 1, 11, stress)
    assert e is not None and e.minute == 4
    b[5, :4] = [8, 9, 7, 8]
    exits, _ = fill_exits(b, e, 65, 1, 0.5, stress)
    assert [(x.minute, x.qty, x.price) for x in exits] == [(5, 50, 8), (6, 15, 10)]


def test_missing_close_preserves_residual():
    b = tape()
    b[-1] = np.nan
    e = Entry(5, 10, 5, 10)
    with pytest.raises(UnpricedPosition):
        fill_exits(b, e, 2, 1, 5, Strategy())
    assert fill_exits(b, e, 2, 1, 5, Strategy(), allow_carry=True)[0] == []


def test_simultaneous_orders_respect_position_limit_and_accounting():
    b = np.stack([tape(), tape()])
    b[:, 5, 1] = 12
    cfg = Strategy(positions=1, stop="range")
    args = (
        cfg,
        np.array(["A", "B"]),
        b,
        np.array([1, 0]),
        np.ones(2),
        np.array([11.0, 11.0]),
        np.array([9.0, 9.0]),
        np.array([1, 1]),
        25000.0,
    )
    (t,) = simulate(*args)
    assert t.symbol == "B"
    assert t.net == pytest.approx(
        (t.exits[0].price - t.entry.price) * t.qty - 2 * 0.0035 * t.qty
    )
    assert t == simulate(*args)[0]


@given(st.floats(1, 1e7), st.floats(1, 1000), st.floats(0.01, 100))
def test_risk_and_leverage_limits(capital, price, risk_distance):
    cfg = Strategy()
    qty = size(capital, capital * cfg.leverage, price, risk_distance, cfg)
    assert qty * risk_distance <= capital * cfg.risk + 1e-8
    assert qty * price <= capital * cfg.leverage + 1e-8
