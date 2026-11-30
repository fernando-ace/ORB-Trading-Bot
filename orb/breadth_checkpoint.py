"""Settle a completed study prefix using the canonical wider-universe path cache."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .alias_check import CATALOG
from .alias_replay import replacements
from .breadth import ROOT, eligibility, plan, prepare_paths, rosters
from .broad_replay import settle
from .panel import Membership
from .storage import digest, sessions, write_json

FIRST = "2016-01-04"


def run(through: str, workers: int) -> None:
    grid = sessions(FIRST, through)
    if grid.empty or through >= "2024-01-01":
        raise ValueError("Choose a completed study-period cutoff")
    root = ROOT / "checkpoints" / through
    feature_receipt = ROOT / "features.json"
    metadata = json.loads(feature_receipt.read_text())
    write_json(root / "features.json", metadata)
    if digest(root / "features.json") != digest(feature_receipt):
        raise ValueError("Canonical reference receipt mismatch")
    signals = plan(eligibility(), grid, root, opening_root=ROOT)
    prepare_paths(signals, grid, workers, ROOT)
    out = Path(f"evidence/breadth_through_{through}.json")
    settle(root, FIRST, through, out, path_root=ROOT)
    result = json.loads(out.read_text())

    members = Membership()
    catalog = json.loads(CATALOG.read_text())
    cohorts = rosters()
    unique_universe_sizes = [
        len(cohorts[month]) for month in set(grid.index.strftime("%Y-%m"))
    ]
    roster = {}
    for stamp in grid.index:
        day = stamp.date().isoformat()
        selected = members.names(day)
        corrected = replacements(catalog, selected, day)
        roster[day] = (selected - corrected.keys()) | set(corrected.values())
    shares = {}
    for label, rows in signals.groupby("model"):
        off_index = sum(r.symbol not in roster[r.date] for r in rows.itertuples())
        shares[label] = {
            "slots": len(rows),
            "off_index_verified_aliases": off_index,
            "off_index_share": off_index / len(rows),
        }
    daily = pd.read_parquet(root / "results" / "daily.parquet")
    result["checkpoint"] = {
        "cutoff": through,
        "universe_size_min": min(unique_universe_sizes),
        "universe_size_max": max(unique_universe_sizes),
        "directory_receipt_sha256": digest(Path("evidence/breadth_directories.json")),
        "historical_alias_sha256": digest(CATALOG),
        "benchmark_total_return": float(
            np.prod(1 + daily.loc[daily.model == "academic", "spy"]) - 1
        ),
        "slots": shares,
        "annual_returns": {
            label: {
                year: float(np.prod(1 + segment["return"]) - 1)
                for year, segment in rows.groupby(rows.date.str[:4])
            }
            for label, rows in daily.groupby("model")
        },
    }
    write_json(out, result)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--through", required=True)
    p.add_argument("--workers", type=int, default=5)
    args = p.parse_args()
    run(args.through, args.workers)


if __name__ == "__main__":
    main()
