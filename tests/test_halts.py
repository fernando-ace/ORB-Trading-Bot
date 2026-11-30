import numpy as np
import pandas as pd

from orb.engine import Entry, fill_exits
from orb.halts import Halt, execution_mask, read_nyse
from orb.strategy import Strategy


def test_halt_blocks_boundary_bars_and_stop_fills_at_first_eligible_gap():
    minutes = pd.date_range("2026-11-30T14:30:00Z", periods=9, freq="min")
    notices = [
        Halt(
            "A",
            minutes[6] + pd.Timedelta(seconds=30),
            minutes[7] + pd.Timedelta(seconds=30),
            "Pause",
        )
    ]
    names = np.array(["A", "B"])
    mask = execution_mask(names, minutes, notices)
    assert np.flatnonzero(mask[0]).tolist() == [6, 7]
    assert not mask[1].any()
    bars = np.tile([10.0, 10.2, 9.9, 10.0, 500.0], (len(minutes), 1))
    bars[6:, :4] = [8.0, 8.1, 7.9, 8.0]
    bars[mask[0]] = np.nan
    exits, ambiguous = fill_exits(bars, Entry(5, 10.0, 5, 10.0), 1, 1, 0.5, Strategy())
    assert not ambiguous
    assert [(e.minute, e.price) for e in exits] == [(8, 8.0)]


def test_subsequent_halt_references_propagate_the_explicit_resume():
    csv = (
        b"Halt Date,Halt Time,Symbol,Reason,Resume Date,NYSE Resume Time\n"
        b"2026-11-30,10:05:00,A,LULD,2026-11-30,10:10:15\n"
        b"2026-11-30,10:00:04,A,News,See Subsequent Halt,See Subsequent Halt\n"
        b"2026-11-30,10:00:00,B,News,,\n"
    )
    halts = read_nyse(csv)
    a = [row for row in halts if row.symbol == "A"]
    assert a[0].end == a[1].end == pd.Timestamp("2026-11-30T15:10:15Z")
    assert next(row for row in halts if row.symbol == "B").end is None
