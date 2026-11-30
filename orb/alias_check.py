"""Verify whether historical exchange symbols recover missing constituent tape."""

import hashlib
import json
from pathlib import Path

import numpy as np

from .panel import Membership, fetch_day
from .replay import load_day
from .storage import digest, sessions, write_json

CATALOG = Path("configs/historical_aliases.json")
ROOT = Path("data/alias_probe")


def main() -> None:
    day = "2016-02-02"
    roster = Membership().names(day)
    pairs = [
        r
        for r in json.loads(CATALOG.read_text())
        if day < r["before"] and r["snapshot_symbol"] in roster
    ]
    symbols = {r[k] for r in pairs for k in ("snapshot_symbol", "historical_symbol")}
    bounds = sessions(day, day).iloc[0]
    key = hashlib.sha256(",".join(sorted(symbols)).encode()).hexdigest()
    fetch_day((day, bounds.open, bounds.close, symbols, key), ROOT)
    folder = ROOT / day[:4] / day
    names, cube, quality = load_day(folder, bounds.open, bounds.close)
    count = dict(zip(names, np.isfinite(cube[:, :, 4]).sum(axis=1), strict=True))
    rows = [
        {
            "published_snapshot_ticker": r["snapshot_symbol"],
            "historical_ticker": r["historical_symbol"],
            "snapshot_ticker_bars": int(count[r["snapshot_symbol"]]),
            "historical_ticker_bars": int(count[r["historical_symbol"]]),
        }
        for r in pairs
    ]
    write_json(
        Path("evidence/alias_check.json"),
        {
            "day": day,
            "announcements_sha256": digest(CATALOG),
            "manifest_sha256": quality["manifest"],
            "rows": rows,
        },
    )


if __name__ == "__main__":
    main()
