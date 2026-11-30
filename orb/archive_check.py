"""Compare pinned public-archive data with authenticated raw SIP barring provider drift."""

import hashlib
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .independent import ARCHIVE, SHA256
from .panel import ROOT, fetch_day
from .storage import digest, sessions, write_json

DAYS = [
    "2016-02-02",
    "2016-06-24",
    "2017-01-03",
    "2017-12-29",
    "2021-03-15",
    "2023-11-24",
    "2024-04-01",
    "2025-04-09",
    "2026-07-07",
]
NAMES = [
    "AAPL",
    "AMD",
    "D",
    "GS",
    "KO",
    "MSFT",
    "NVDA",
    "OXY",
    "SPY",
    "TSLA",
    "WMT",
    "XOM",
]
COLUMNS = ["open", "high", "low", "close", "volume"]


def main() -> None:
    if digest(ARCHIVE) != SHA256:
        raise ValueError("Archive hash mismatch")
    rows: list[dict[str, Any]] = []
    inputs = {}
    with duckdb.connect(config={"threads": 2, "memory_limit": "512MB"}) as db:
        for day in DAYS:
            start, end = sessions(day, day).iloc[0]
            path = ROOT / day[:4] / day / "manifest.json"
            if not path.exists() or not json.loads(path.read_text())["complete"]:
                sample_root = Path("data/archive_validation")
                key = hashlib.sha256(",".join(NAMES).encode()).hexdigest()
                fetch_day((day, start, end, set(NAMES), key), sample_root)
                path = sample_root / day[:4] / day / "manifest.json"
            receipt = json.loads(path.read_text())
            if not receipt["complete"] or receipt["query"]["feed"] != "sip":
                raise ValueError(f"Incomplete SIP sample on {day}")
            inputs[day] = {"manifest": path.as_posix(), "sha256": digest(path)}
            pieces = []
            for part in receipt["pages"]:
                p = path.parent / part["file"]
                if digest(p) != part["sha256"]:
                    raise ValueError(f"Cache changed on {day}")
                pieces.append(
                    pq.read_table(
                        p,
                        columns=["symbol", "t", "o", "h", "l", "c", "v"],
                        filters=[("symbol", "in", NAMES)],
                    ).to_pandas()
                )
            native = pd.concat(pieces, ignore_index=True)
            native = native.rename(
                columns=dict(zip(["o", "h", "l", "c", "v"], COLUMNS, strict=True))
            )
            native["timestamp"] = pd.to_datetime(native.t, utc=True)
            public = db.execute(
                """
                SELECT ticker AS symbol,timestamp,open,high,low,close,volume
                FROM read_parquet(?) WHERE ticker IN (SELECT unnest(?)) AND timestamp>=? AND timestamp<?
                ORDER BY ticker,timestamp
            """,
                [str(ARCHIVE), NAMES, start.to_pydatetime(), end.to_pydatetime()],
            ).df()
            public["timestamp"] = pd.to_datetime(public.timestamp, utc=True)
            for symbol in NAMES:
                a = native[native.symbol == symbol].set_index("timestamp")[COLUMNS]
                b = public[public.symbol == symbol].set_index("timestamp")[COLUMNS]
                paired = a.join(
                    b,
                    how="inner",
                    lsuffix="_sip",
                    rsuffix="_public",
                    validate="one_to_one",
                )
                x, y = (
                    paired[[k + suffix for k in COLUMNS]].to_numpy(float)
                    for suffix in ("_sip", "_public")
                )
                same = np.isclose(x, y, rtol=0, atol=1e-8)
                rows.append(
                    {
                        "date": day,
                        "symbol": symbol,
                        "sip": len(a),
                        "public": len(b),
                        "paired": len(paired),
                        "ohlcv_match": int(same.all(axis=1).sum()),
                        "volume_match": int(same[:, -1].sum()),
                        "opening_paired": int(
                            (paired.index < start + pd.Timedelta(minutes=5)).sum()
                        ),
                        "median_public_to_sip_close": float(
                            np.median(y[:, 3] / x[:, 3])
                        )
                        if len(paired)
                        else None,
                    }
                )
    write_json(
        Path("evidence/archive_comparison.json"),
        {
            "archive_sha256": SHA256,
            "sessions": inputs,
            "code_sha256": digest(Path(__file__)),
            "sample_sha256": hashlib.sha256(
                json.dumps([DAYS, NAMES]).encode()
            ).hexdigest(),
            "total": {
                key: sum(x[key] for x in rows)
                for key in (
                    "sip",
                    "public",
                    "paired",
                    "ohlcv_match",
                    "volume_match",
                    "opening_paired",
                )
            },
            "rows": rows,
        },
    )


if __name__ == "__main__":
    main()
