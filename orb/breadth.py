"""Two-stage market-wide cohort acquisition for the frozen five-minute rule."""

import argparse
import hashlib
import json
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from .alpaca import collect
from .directories import ROOT
from .panel import client, fetch_day
from .replay import design
from .storage import digest, sessions, write_json
from .strategy import candidates, reference

END = "2026-11-27"


def rosters() -> dict[str, set[str]]:
    path = ROOT / "rosters.json"
    if (
        digest(path)
        != json.loads(Path("evidence/breadth_directories.json").read_text())[
            "roster_sha256"
        ]
    ):
        raise ValueError("Directory digest mismatch")
    j = json.loads(path.read_text())
    return {
        month: set.union(*(set(j["sources"][url]["names"]) for url in urls.values()))
        for month, urls in j["months"].items()
    }


def frames(manifests: list[Path]) -> pd.DataFrame:
    found = [
        pd.read_parquet(m.parent / p["name"])
        for m in manifests
        for p in json.loads(m.read_text())["pages"]
        if p["rows"]
    ]
    return pd.concat(found, ignore_index=True) if found else pd.DataFrame()


def ref_batch(job: tuple) -> str:
    names, start, end = job
    key = hashlib.sha256(json.dumps(job).encode()).hexdigest()[:24]
    folder = ROOT / "features" / key
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder / "receipt.json"
    output = folder / "eligible.parquet"
    if receipt.exists():
        j = json.loads(receipt.read_text())
        if digest(output) != j["features_sha256"]:
            raise ValueError("Broad reference features damaged")
        return key
    raw = {}
    for kind in ("daily", "actions"):
        paths = collect(client(), kind, "sip", names, start, end, root=ROOT / "api")
        df = frames(paths)
        if df.empty:
            df = pd.DataFrame(
                columns=(
                    ["action_type", "symbol", "process_date"]
                    if kind == "actions"
                    else ["symbol", "t", "o", "h", "l", "c", "v", "n"]
                )
            )
        file = folder / f"{kind}.parquet"
        df.to_parquet(file, index=False)
        raw[kind] = {
            "sha256": digest(file),
            "requests": {str(p): digest(p) for p in paths},
        }
    if pd.read_parquet(folder / "daily.parquet", columns=["t"]).empty:
        eligible = pd.DataFrame(columns=["date", "symbol", "adv", "atr", "action"])
    else:
        indicators = reference(start, end, 14, folder).reset_index()
        eligible = indicators.loc[
            (indicators.adv >= 1e6) & (indicators.atr > 0.5) & ~indicators.action,
            ["date", "symbol", "adv", "atr", "action"],
        ]
    eligible.to_parquet(output, index=False)
    write_json(
        receipt,
        {
            "start": start,
            "end": end,
            "symbols": names,
            "raw": raw,
            "features_sha256": digest(output),
        },
    )
    return key


def prepare_refs(workers: int) -> None:
    monthly = rosters()
    ages: dict[str, list[str]] = {}
    for month, syms in monthly.items():
        for s in syms:
            ages.setdefault(s, []).append(month)
    names = sorted(ages, key=lambda s: (ages[s][0], ages[s][-1], s))
    jobs = []
    for i in range(0, len(names), 50):
        batch = names[i : i + 50]
        first = min(ages[s][0] for s in batch)
        last = max(ages[s][-1] for s in batch)
        start = (pd.Timestamp(first) - pd.Timedelta(days=45)).date().isoformat()
        end = min(END, (pd.Timestamp(last) + pd.offsets.MonthEnd()).date().isoformat())
        jobs.append((batch, start, end))
    with ThreadPoolExecutor(workers) as pool:
        keys = []
        for k, key in enumerate(pool.map(ref_batch, jobs), 1):
            keys.append(key)
            if k % 20 == 0:
                print(f"Reference batches {k}/{len(jobs)}", flush=True)
    write_json(
        ROOT / "features.json",
        {k: digest(ROOT / "features" / k / "receipt.json") for k in keys},
    )


def eligibility() -> pd.DataFrame:
    monthly = rosters()
    fs = json.loads((ROOT / "features.json").read_text())
    pieces = []
    for k, sha in fs.items():
        folder = ROOT / "features" / k
        if (
            digest(folder / "receipt.json") != sha
            or digest(folder / "eligible.parquet")
            != json.loads((folder / "receipt.json").read_text())["features_sha256"]
        ):
            raise ValueError("Invalid broad feature input")
        df = pd.read_parquet(folder / "eligible.parquet")
        for month, g in df.groupby(pd.to_datetime(df.date).dt.strftime("%Y-%m")):
            if month in monthly:
                pieces.append(g[g.symbol.isin(monthly[month])])
    return pd.concat(pieces, ignore_index=True).sort_values(["date", "symbol"])


def open_batch(job: tuple, root: Path = ROOT) -> str:
    day, bounds, names = job
    folder = root / "open" / day
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "opening.parquet"
    receipt = folder / "receipt.json"
    symbols = sorted(names)
    if receipt.exists():
        j = json.loads(receipt.read_text())
        if j["symbols"] != symbols or j["sha256"] != digest(path):
            raise ValueError("Opening sample changed")
        return day
    start = bounds.open
    inputs = (
        collect(
            client(),
            "minute",
            "sip",
            symbols,
            start.isoformat(),
            (start + pd.Timedelta(minutes=5, seconds=-1)).isoformat(),
            root=root / "api",
            batch_size=650,
        )
        if symbols
        else []
    )
    bars = frames(inputs)
    if bars.empty:
        table = pd.DataFrame(columns=["symbol", "o", "h", "l", "c", "v"])
    else:
        bars["minute"] = (
            pd.to_datetime(bars.t, utc=True) - start
        ).dt.total_seconds() / 60
        if (
            bars.duplicated(["symbol", "minute"]).any()
            or not bars.minute.isin(range(5)).all()
        ):
            raise ValueError("Invalid opening timestamps")
        valid = (
            np.isfinite(bars[["o", "h", "l", "c", "v"]]).all(axis=1)
            & (bars.v > 0)
            & (bars.l > 0)
            & (bars.h >= bars[["o", "c"]].max(axis=1))
            & (bars.l <= bars[["o", "c"]].min(axis=1))
        )
        grouped = bars[valid].sort_values("minute").groupby("symbol")
        table = grouped.agg(
            o=("o", "first"),
            h=("h", "max"),
            l=("l", "min"),
            c=("c", "last"),
            v=("v", "sum"),
        )
        table = table.loc[grouped.size() == 5].reset_index()
    table.to_parquet(path, index=False)
    write_json(
        receipt,
        {
            "symbols": symbols,
            "sha256": digest(path),
            "requests": {str(p): digest(p) for p in inputs},
        },
    )
    return day


def prepare_open(workers: int) -> None:
    eligible = eligibility()
    daily = eligible.groupby("date").symbol.agg(set).to_dict()
    grid = sessions("2016-01-04", END)
    # Acquire history needed by any eventual candidate. The forward union changes
    # which bytes we cache, never the eligibility mask in plan().
    jobs = [
        (
            str(d.date()),
            bounds,
            set().union(*(daily.get(x, set()) for x in grid.index[i : i + 15])),
        )
        for i, (d, bounds) in enumerate(grid.iterrows())
    ]
    with ThreadPoolExecutor(workers) as pool:
        for i, day in enumerate(pool.map(open_batch, jobs), 1):
            if i % 100 == 0:
                print(f"Verified opening windows through {day}", flush=True)


def plan(
    eligible: pd.DataFrame,
    grid: pd.DataFrame,
    root: Path = ROOT,
    from_date: str = "2016-01-04",
    opening_root: Path | None = None,
) -> pd.DataFrame:
    configs = design(True)
    eligible = eligible.set_index(["date", "symbol"])
    active_dates = set(eligible.index.get_level_values(0))
    history: deque = deque(maxlen=14)
    signals = []
    receipts = {}
    for d in grid.index:
        day = str(d.date())
        path = (opening_root or root) / "open" / day / "opening.parquet"
        rec = path.with_name("receipt.json")
        receipts[day] = digest(rec)
        if digest(path) != json.loads(rec.read_text())["sha256"]:
            raise ValueError("Opening values failed integrity check")
        bars = pd.read_parquet(path).set_index("symbol")
        prev = (
            pd.DataFrame(list(history)).mean(skipna=False)
            if len(history) == 14
            else pd.Series(dtype=float)
        )
        history.append(bars.v)
        if day < from_date or d not in active_dates:
            continue
        f = eligible.loc[d]
        names = f.index.to_numpy()
        today = bars.reindex(names)
        sig = tuple(today[k].to_numpy() for k in ["o", "h", "l", "c", "v"])
        for label, cfg in configs.items():
            pick, sides, rv = candidates(
                cfg, day, names, f, sig, prev.reindex(names).to_numpy(), set()
            )
            for rank, i in enumerate(pick):
                signals.append(
                    (
                        day,
                        label,
                        rank,
                        names[i],
                        float(sides[i]),
                        rv[i],
                        sig[1][i],
                        sig[2][i],
                        f.atr.iloc[i],
                        f.adv.iloc[i],
                    )
                )
    out = pd.DataFrame(
        signals,
        columns=[
            "date",
            "model",
            "rank",
            "symbol",
            "side",
            "rvol",
            "high",
            "low",
            "atr",
            "adv",
        ],
    )
    out.to_parquet(root / "signals.parquet", index=False)
    write_json(
        root / "signal_manifest.json",
        {
            "features": digest(root / "features.json"),
            "opens": receipts,
            "signals": digest(root / "signals.parquet"),
            "configs": {k: c.model_dump() for k, c in configs.items()},
        },
    )
    return out


def prepare_paths(
    sig: pd.DataFrame, grid: pd.DataFrame, workers: int, root: Path = ROOT
) -> None:
    grouped = sig.groupby("date").symbol.agg(set).to_dict()
    jobs = []
    previous: set[str] = set()
    for d, b in grid.iterrows():
        day = str(d.date())
        picks = grouped.get(day, set())
        # One extra day of paths permits realistic next-session exits.
        names = picks | previous
        key = hashlib.sha256(",".join(sorted(names)).encode()).hexdigest()
        jobs.append((day, b.open, b.close, names, key))
        previous = picks
    with ThreadPoolExecutor(workers) as pool:
        for i, day in enumerate(
            pool.map(lambda j: fetch_day(j, root / "paths"), jobs), 1
        ):
            if i % 100 == 0:
                print(f"Acquired selected paths through {day}", flush=True)


def paths(workers: int) -> None:
    grid = sessions("2016-01-04", END)
    prepare_paths(plan(eligibility(), grid), grid, workers)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["references", "open", "paths", "all"])
    p.add_argument("--workers", type=int, default=5)
    a = p.parse_args()
    for stage, fn in [
        ("references", prepare_refs),
        ("open", prepare_open),
        ("paths", paths),
    ]:
        if a.stage in ("all", stage):
            t = time.monotonic()
            fn(a.workers)
            print(stage, round(time.monotonic() - t, 1), flush=True)


if __name__ == "__main__":
    main()
