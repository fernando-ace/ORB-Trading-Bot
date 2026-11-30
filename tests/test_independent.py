import numpy as np
import pandas as pd
import pytest

from orb.independent import indicators, ledger, rank, replay


def test_direction_gap_and_conservative_same_bar_resolution():
    m = np.array([4, 5, 6, 7])
    bars = np.array(
        [
            [99, 101, 98, 100, 500],
            [99.9, 100.1, 98.9, 100, 500],
            [101, 102, 100, 101, 500],
            [95, 99, 94, 97, 500],
        ]
    )
    p = replay(m, bars, 1, 100, 1, 390, False)
    assert p and p.entry_minute == 5 and p.stop == 99 and p.exit == 99 and p.ambiguous
    s = replay(m, bars, 1, 100, 1, 390, True)
    assert s and s.entry_minute == 6 and s.entry == pytest.approx(101 * 1.0005)
    gap = replay(
        m,
        np.array(
            [
                [2, 2, 2, 2, 10],
                [105, 108, 104.5, 106, 10],
                [98, 105, 97, 100, 10],
                [99, 100, 98, 99, 10],
            ]
        ),
        1,
        100,
        1,
        390,
        False,
    )
    assert gap and gap.entry == 105 and gap.exit == 98 and not gap.ambiguous
    short = replay(
        m,
        np.array(
            [
                [2, 2, 2, 2, 10],
                [95, 95.5, 91, 92, 10],
                [108, 110, 95, 105, 10],
                [100, 103, 99, 100, 10],
            ]
        ),
        -1,
        100,
        1,
        390,
        False,
    )
    assert short and short.entry == 95 and short.exit == 108


def test_touch_does_not_trigger_and_missing_close_is_flagged():
    bars = np.array([[100, 105, 99, 104, 100], [100, 104, 99, 104, 100]])
    assert replay(np.array([4, 5]), bars, 1, 104, 20, 390, False) is None
    result = replay(np.array([4, 5]), bars, 1, 103, 20, 390, False)
    assert result and result.reason == "stale_mark"


def history():
    s = pd.DataFrame(
        {
            "ordinal": np.arange(17),
            "n": 390,
            "distinct_n": 390,
            "bad": 0,
            "minutes": 390,
            "last_minute": 389,
            "opening_n": 5,
            "opening_good": 5,
            "first": 11.0,
            "fifth": 12.0,
            "opening_volume": 1000.0,
            "last": 11.0,
            "day_volume": 1e6,
            "day_low": 10.5,
            "day_high": 13.0,
        }
    )
    return s


def test_history_includes_gaps_and_never_uses_later_same_day_bars():
    h = history()
    h.loc[14, "day_low"] = 8
    h.loc[15, ["opening_volume", "n", "bad", "last", "day_high"]] = [
        2500,
        10,
        1,
        9999,
        10000,
    ]
    f = indicators(h)
    assert f.loc[15, "atr"] == pytest.approx((2.5 * 13 + 5) / 14)
    assert f.loc[15, "adv"] == 1_000_000 and f.loc[15, "rvol"] == 2.5
    assert (
        f.loc[15, "eligible"]
        and not f.loc[14, "eligible"]
        and not f.loc[16, "eligible"]
    )
    assert not indicators(h.drop(index=5)).loc[15, "eligible"]


def test_ranking_excludes_future_members_and_breaks_ties():
    h = pd.DataFrame(
        {"ordinal": 0, "ticker": ["Z", "A", "B"], "rvol": [2, 2, 3], "eligible": True}
    )
    m = pd.DataFrame({"ordinal": [0, 0, 1], "ticker": ["A", "Z", "B"]})
    result = rank(h, m)
    assert result.ticker.tolist() == ["A", "Z"] and result.slots.tolist() == [2, 2]


def test_simultaneous_sleeves_and_commissions():
    base = {
        "ordinal": 0,
        "slots": 2,
        "side": 1,
        "rvol": 2,
        "trigger": 100,
        "atr": 10,
        "trigger_minute": 10,
        "entry_minute": 10,
        "exit_minute": 389,
        "entry": 100,
        "exit": 101,
        "stop": 99,
        "reason": "close",
        "ambiguous": False,
        "gap_minutes": 0,
        "model": "academic",
        "cap": None,
    }
    paths = pd.DataFrame([base | {"ticker": s} for s in ["A", "B"]])
    cal = pd.DataFrame(
        {"ordinal": [0, 1], "date": pd.date_range("2023-02-01", periods=2)}
    )
    d, t = ledger(cal, paths, "academic")
    assert list(t.qty) == [125, 125]
    assert d.closing_equity.iloc[1] == pytest.approx(25_000 + 250 * (1 - 0.007))
