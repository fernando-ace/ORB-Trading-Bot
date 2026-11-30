import json

import numpy as np
import pandas as pd
import pytest

from orb.directories import common
from orb.engine import fill_exits, find_entry
from orb.replay import close_carry, load_day
from orb.statistics import drawdown, paired_tests, resamples
from orb.storage import digest, sessions, write_json
from orb.strategy import Strategy, reference


def test_reference_uses_scheduled_prior_sessions_and_skips_action(tmp_path):
    days = sessions("2020-01-02", "2020-01-13").index
    bars = pd.DataFrame(
        {
            "t": days,
            "symbol": "A",
            "o": 10.0,
            "h": 11.0,
            "l": 9.0,
            "c": 10.0,
            "v": 100.0,
            "n": 5,
        }
    )
    bars.loc[2, ["o", "h", "l", "c", "v"]] = [100.0, 102.0, 98.0, 100.0, 1000.0]
    bars.to_parquet(tmp_path / "daily.parquet")
    pd.DataFrame(
        [
            {
                "action_type": "cash_mergers",
                "acquiree_symbol": "A",
                "effective_date": "2020-01-10",
                "process_date": "2020-01-13",
            }
        ]
    ).to_parquet(tmp_path / "actions.parquet")
    f = reference("2020-01-02", "2020-01-13", 2, tmp_path).xs("A", level="symbol")
    assert f.adv.iloc[2] == 100 and f.adv.iloc[3] == 550
    assert f.atr.iloc[3] == pytest.approx((2 + 92) / 2)
    assert f.action.loc["2020-01-10"]
    bars.loc[1, "v"] = 0
    bars.to_parquet(tmp_path / "daily.parquet")
    assert np.isnan(reference("2020-01-02", "2020-01-13", 2, tmp_path).iloc[3].adv)


def test_arrival_open_and_shared_volume():
    b = np.array([[10.0, 11.0, 9.0, 10.5, 1000.0]] * 10)
    b[5, 1] = 12
    b[6, :4] = [9.0, 9.5, 8.0, 9.0]
    cfg = Strategy(delay=1, participation=0.01)
    e = find_entry(b, 1, 11, cfg)
    assert e and e.minute == 6 and e.price == 9.0
    fills, _ = fill_exits(b, e, 10, 1, 0.5, cfg)
    assert fills[0].minute == 7 and fills[0].price == 10.0
    assert sum(x.qty for x in fills) == 10


def test_carried_long_liquidates_at_next_observed_open():
    record = {
        "entry": 10.0,
        "net": 0.0,
        "fees": 0.0,
        "spread_slip": 0.0,
        "side": 1,
        "symbol": "A",
        "turnover": 50.0,
        "borrow": 0.0,
        "exit_fills": "[]",
    }
    pos = {"remaining": 5, "mark": 11.0, "last_date": "2020-01-03", "record": record}
    cfg = Strategy(commission=0)
    cube = np.array([[[8.0, 9.0, 7.0, 8.0, 1000.0]]])
    delta, finished, pending = close_carry(
        [pos], "2020-01-06", np.array(["A"]), cube, cfg, pd.Series({"A": 8.0})
    )
    assert not pending
    assert delta == -15 and finished[0]["net"] == -10
    assert json.loads(finished[0]["exit_fills"])[0][-1] == "resumed_liquidation"


def test_qc_detects_duplicate_malformed_and_corrupt_pages(tmp_path):
    s = pd.Timestamp("2020-01-02 14:30", tz="UTC")
    p = tmp_path / "000.parquet"
    frame = pd.DataFrame(
        [{"symbol": "A", "t": s, "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.0, "v": 10.0}]
    )

    def write(frame):
        frame.to_parquet(p, index=False)
        write_json(
            tmp_path / "manifest.json",
            {
                "complete": True,
                "query": {"feed": "sip", "adjustment": "raw", "symbols": "A"},
                "pages": [{"file": p.name, "rows": len(frame), "sha256": digest(p)}],
            },
        )

    write(pd.concat([frame, frame]))
    with pytest.raises(ValueError, match="Duplicate"):
        load_day(tmp_path, s, s + pd.Timedelta(minutes=5))
    write(frame.assign(h=7))
    with pytest.raises(ValueError, match="Invalid minute"):
        load_day(tmp_path, s, s + pd.Timedelta(minutes=5))
    write(frame)
    p.write_bytes(b"lost")
    with pytest.raises(ValueError, match="digest"):
        load_day(tmp_path, s, s + pd.Timedelta(minutes=5))


def test_bootstrap_includes_initial_drawdown_and_paired_null():
    r = np.array([-0.1, 0.0, 0.2])
    dd, n = drawdown(r)
    assert dd[0] == pytest.approx(-0.1) and n == 2
    p = resamples(r, simulations=20, block=1)
    assert all(
        np.array_equal(a, b) for a, b in zip(p, resamples(r, 20, 1), strict=True)
    )
    assert paired_tests(pd.DataFrame({"academic": r, "copy": r}))["copy"]["holm_p"] == 1


def test_resampled_insolvency_does_not_restart_capital():
    _, terminal, depth = resamples(np.array([-1.1, -1.1, 2.0]), simulations=80, block=3)
    assert np.all(terminal < -1)
    assert np.all(depth < -1)


def test_security_classification():
    assert common("ABC", "Example Common Stock") == "ABC"
    assert common("ABC/W", "Example Warrants for Common Stock") is None
    assert common("ABC", "Example Preference Shares") is None
