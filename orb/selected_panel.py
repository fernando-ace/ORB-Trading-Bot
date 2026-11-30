"""Acquire the frozen constituent candidate using opening history and selected paths."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from .breadth import END, open_batch, plan, prepare_paths
from .broad_replay import settle
from .panel import Membership
from .storage import digest, sessions, write_json
from .strategy import reference


def run(start: str, end: str, root: Path, report: Path, workers: int) -> None:
    refs = Path("evidence/reference.json")
    for item in json.loads(refs.read_text()).values():
        if digest(Path(item["file"])) != item["sha256"]:
            raise ValueError("Reference files have changed")
    members = Membership()
    grid = sessions("2016-01-04", end)
    desired = grid.loc[start:]
    warm = grid.iloc[max(0, len(grid) - len(desired) - 14) :]
    additions = Path("configs/membership_changes.json")
    inputs = {
        "reference_sha256": digest(refs),
        "membership_sha256": members.sha,
        "extensions_sha256": digest(additions),
        "start": start,
        "end": end,
    }
    path = root / "features.json"
    if path.exists() and json.loads(path.read_text()) != inputs:
        raise ValueError("Selected panel cache was built for different inputs")
    write_json(path, inputs)
    selected_dates = {day: members.names(str(day.date())) for day in warm.index}
    jobs = [(str(day.date()), row, selected_dates[day]) for day, row in warm.iterrows()]
    with ThreadPoolExecutor(workers) as pool:
        for count, day in enumerate(pool.map(lambda j: open_batch(j, root), jobs), 1):
            if count % 100 == 0:
                print(f"Constituent opening windows through {day}", flush=True)
    print("Constituent opening acquisition complete", flush=True)
    feat = reference("2015-12-01", end, 14).reset_index()
    feat = feat.loc[(feat.adv >= 1e6) & (feat.atr > 0.5) & ~feat.action]
    eligible = pd.concat(
        [
            v[v.symbol.isin(selected_dates[date])]
            for date, v in feat[feat.date.isin(warm.index)].groupby("date")
        ]
    )
    signals = plan(eligible, warm, root, start)
    prepare_paths(signals, desired, workers, root)
    settle(root, start, end, report)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2024-01-02")
    p.add_argument("--end", default=END)
    p.add_argument("--root", type=Path, default=Path("data/selected_holdout"))
    p.add_argument(
        "--evidence", type=Path, default=Path("evidence/selected_holdout.json")
    )
    p.add_argument("--workers", type=int, default=6)
    args = p.parse_args()
    run(args.start, args.end, args.root, args.evidence, args.workers)


if __name__ == "__main__":
    main()
