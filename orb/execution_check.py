"""Measure the quote immediately preceding sampled historical breakout prints."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from .alpaca import collect
from .breadth import frames
from .panel import client
from .storage import digest, sessions, write_json

FROM, THROUGH = "2016-01-04", "2017-12-29"
SEED = "4729284"
N_PER_SIDE = 30


def quote_check(job: tuple) -> dict:
    row, market_open, ledger = job
    minute = market_open + pd.Timedelta(minutes=int(row.trigger_min))
    start = (minute - pd.Timedelta(seconds=15)).isoformat()
    end = (minute + pd.Timedelta(seconds=59, microseconds=999999)).isoformat()
    inputs = {
        k: collect(client(), k, "sip", [row.symbol], start, end)
        for k in ("quotes", "trades")
    }
    q, t = frames(inputs["quotes"]), frames(inputs["trades"])
    info = {
        "date": row.date,
        "symbol": row.symbol,
        "side": int(row.side),
        "trigger": row.trigger,
        "model_entry": row.entry,
        "trigger_minute_start": minute.isoformat(),
        "position_shares": int(row.qty),
        "ledger": ledger,
        "manifests": {str(m): digest(m) for paths in inputs.values() for m in paths},
    }
    if q.empty or t.empty:
        return info | {"status": "no_quote_or_prints"}
    t["t"] = pd.to_datetime(t.t, utc=True, format="ISO8601")
    q["t"] = pd.to_datetime(q.t, utc=True, format="ISO8601")
    crosses = (t.p > row.trigger) if row.side > 0 else (t.p < row.trigger)
    prints = t.loc[(t.t >= minute) & crosses & (t.s >= 100)].sort_values(
        "t", kind="stable"
    )
    if prints.empty:
        return info | {"status": "no_round_lot_breakthrough"}
    trade = prints.iloc[0]
    before = q.loc[
        (q.t < trade.t) & (q.bp > 0) & (q.ap >= q.bp) & (q.bs > 0) & (q["as"] > 0)
    ]
    if before.empty:
        return info | {"status": "no_preceding_positive_quote"}
    quote = before.sort_values("t", kind="stable").iloc[-1]
    age = (trade.t - quote.t).total_seconds()
    edge = quote.ap if row.side > 0 else quote.bp
    return info | {
        "status": "matched",
        "breakthrough": trade.t.isoformat(),
        "print": float(trade.p),
        "quote": quote.t.isoformat(),
        "quote_age_seconds": float(age),
        "bid": float(quote.bp),
        "ask": float(quote.ap),
        "displayed_lots_on_side": int(quote["as"] if row.side > 0 else quote.bs),
        "spread_bp": float(20000 * (quote.ap - quote.bp) / (quote.ap + quote.bp)),
        "signed_quote_minus_fill_bp": float(
            row.side * (edge - row.entry) / row.entry * 10000
        ),
    }


def main() -> None:
    root = Path("data/study")
    dates = sessions(FROM, THROUGH)
    shards = []
    ledgers = {}
    for d in dates.index:
        day = d.date().isoformat()
        folder = root / day
        state = json.loads((folder / "complete.json").read_text())
        file = folder / "trades.parquet"
        sha = digest(file)
        if sha != state["outputs"][file.name]:
            raise ValueError("Corrupt replay ledger")
        ledgers[day] = sha
        import pyarrow.parquet as pq

        if pq.ParquetFile(file).metadata.num_columns:
            shards.append(str(file))
    with duckdb.connect(config={"threads": 2}) as db:
        eligible = (
            db.read_parquet(shards, union_by_name=True)
            .filter("model = 'academic'")
            .df()
        )
    labels = (SEED + "|" + eligible.date + "|" + eligible.symbol).map(
        lambda x: hashlib.sha256(x.encode()).hexdigest()
    )
    picked = (
        eligible.assign(key=labels).sort_values("key").groupby("side").head(N_PER_SIDE)
    )
    jobs = [
        (r, dates.loc[r.date, "open"], ledgers[r.date]) for r in picked.itertuples()
    ]
    with ThreadPoolExecutor(4) as pool:
        samples = list(pool.map(quote_check, jobs))
    matched = pd.DataFrame([s for s in samples if s["status"] == "matched"])
    clean = matched.loc[matched.quote_age_seconds <= 1]
    metrics = {}
    if len(clean):
        quote_cost = clean.signed_quote_minus_fill_bp
        metrics = {
            "fresh_n": len(clean),
            "median_spread_bp": float(clean.spread_bp.median()),
            "signed_quote_cost_bps_10_50_90": np.quantile(
                quote_cost, [0.1, 0.5, 0.9]
            ).tolist(),
            "worse_than_simulated": int((quote_cost > 0).sum()),
            "above_5bp": int((quote_cost > 5).sum()),
        }
    write_json(
        Path("evidence/execution_check.json"),
        {
            "from": FROM,
            "through": THROUGH,
            "code_sha256": digest(Path(__file__)),
            "seed": SEED,
            "sample": samples,
            "status": pd.Series([r["status"] for r in samples])
            .value_counts()
            .to_dict(),
            "metrics": metrics,
        },
    )


if __name__ == "__main__":
    main()
