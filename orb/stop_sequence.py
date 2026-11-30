"""Identify whether the historical trade sequence supports a simulated same-minute stop."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow.parquet as pq

from .alpaca import collect
from .breadth import frames
from .execution_check import FROM, THROUGH
from .panel import client
from .storage import digest, sessions, write_json

SAMPLE = 40
SEED = "4729284-ambiguous-stop"


def chronology(
    trades: pd.DataFrame, side: int, entry: float, stop: float, lots: int
) -> dict:
    t = trades.loc[trades.s >= lots].copy()
    t["t"] = pd.to_datetime(t.t, utc=True, format="ISO8601")
    t = t.sort_values("t", kind="stable")
    target = t.p > entry if side > 0 else t.p < entry
    protective = t.p <= stop if side > 0 else t.p >= stop
    if not target.any():
        return {"status": "no_entry_crossing"}
    trigger = t.loc[target, "t"].iloc[0]
    during = protective & t.t.eq(trigger)
    after = protective & t.t.gt(trigger)
    if during.any():
        return {"status": "equal_timestamp", "entry": trigger.isoformat()}
    if not after.any():
        return {
            "status": "no_later_stop",
            "entry": trigger.isoformat(),
            "earlier_stop_print": bool((protective & t.t.lt(trigger)).any()),
        }
    traded = t.loc[after].iloc[0]
    return {
        "status": "later_stop",
        "entry": trigger.isoformat(),
        "stop": traded.t.isoformat(),
        "stop_price": float(traded.p),
        "seconds": (traded.t - trigger).total_seconds(),
    }


def inspect(job: tuple) -> dict:
    row, opening, evidence = job
    begin = opening + pd.Timedelta(minutes=int(row.trigger_min))
    end = begin + pd.Timedelta(seconds=59, microseconds=999999)
    files = collect(
        client(), "trades", "sip", [row.symbol], begin.isoformat(), end.isoformat()
    )
    trades = frames(files)
    states = {}
    for lot in (1, 100):
        states[str(lot)] = (
            {"status": "no_trades"}
            if trades.empty
            else chronology(trades, int(row.side), row.trigger, row.stop, lot)
        )
    return {
        "date": row.date,
        "symbol": row.symbol,
        "side": int(row.side),
        "trigger": row.trigger,
        "stop": row.stop,
        "minute_utc": begin.isoformat(),
        "ledgers": evidence,
        "manifests": {str(p): digest(p) for p in files},
        "sequence": states,
    }


def main() -> None:
    grid = sessions(FROM, THROUGH)
    files = {}
    for d in grid.index:
        date = d.date().isoformat()
        root = Path("data/study") / date
        t = root / "trades.parquet"
        if (
            digest(t)
            != json.loads((root / "complete.json").read_text())["outputs"][t.name]
        ):
            raise ValueError(f"Corrupted trade ledger {date}")
        if pq.ParquetFile(t).metadata.num_columns:
            files[date] = str(t)
    with duckdb.connect(config={"threads": 2}) as db:
        cohort = (
            db.read_parquet(list(files.values()), union_by_name=True)
            .filter("model = 'academic' AND ambiguous")
            .df()
        )
    keys = (SEED + "|" + cohort.date + "|" + cohort.symbol).map(
        lambda s: hashlib.sha256(s.encode()).hexdigest()
    )
    sample = cohort.assign(key=keys).sort_values("key").groupby("side").head(SAMPLE)
    jobs = [
        (r, grid.loc[r.date, "open"], digest(Path(files[r.date])))
        for r in sample.itertuples()
    ]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(inspect, jobs))
    counts = {
        str(lot): pd.Series([r["sequence"][str(lot)]["status"] for r in rows])
        .value_counts()
        .to_dict()
        for lot in (1, 100)
    }
    write_json(
        Path("evidence/stop_sequence.json"),
        {
            "cohort": len(cohort),
            "seed": SEED,
            "code_sha256": digest(Path(__file__)),
            "counts": counts,
            "sample": rows,
        },
    )


if __name__ == "__main__":
    main()
