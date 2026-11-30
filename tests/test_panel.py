from pathlib import Path

import pandas as pd
import pytest

from orb.panel import Membership
from orb.storage import sessions


def test_membership_changes_and_no_future_names(tmp_path: Path):
    source = tmp_path / "dates.csv"
    source.write_text('date,tickers\n2019-01-02,"A,B"\n2020-02-03,"B,C"\n')
    m = Membership(source)
    assert m.names("2020-01-31") == {"A", "B"}
    assert m.names("2020-02-03") == {"B", "C"}
    with pytest.raises(ValueError):
        m.names("1999-01-01")


def test_dst_holiday_early_close():
    grid = sessions("2024-03-08", "2024-11-29")
    assert grid.loc["2024-03-08", "open"].hour == 14
    assert grid.loc["2024-03-11", "open"].hour == 13
    assert pd.Timestamp("2024-11-28") not in grid.index
    assert grid.loc["2024-11-29", "close"].hour == 18
