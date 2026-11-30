"""Measure the effect of nine issuer-verified historical names on the first two study years."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .alias_check import CATALOG
from .alpaca import collect
from .breadth import frames, plan
from .broad_replay import settle
from .panel import ROOT as SIP_ROOT
from .panel import Membership, client
from .replay import FIELDS, load_day
from .storage import digest, sessions, write_json
from .strategy import opening, reference

ROOT = Path("data/alias_replay")
FIRST, LAST = "2016-01-04", "2017-12-29"
REFERENCE_START = "2015-12-01"


def replacements(catalog: list[dict], roster: set[str], day: str) -> dict[str, str]:
    pairs = {
        item["snapshot_symbol"]: item["historical_symbol"]
        for item in catalog
        if item["snapshot_symbol"] in roster and day < item["before"]
    }
    if len(set(pairs.values())) != len(pairs):
        raise ValueError(f"Conflicting historical tickers on {day}")
    return pairs


def fetch_month(job: tuple) -> tuple[pd.DataFrame, dict[str, str]]:
    names, start, end = job
    result = collect(client(), "minute", "sip", names, start, end, root=ROOT / "api")
    data = frames(result)
    data["t"] = pd.to_datetime(data.t, utc=True, format="ISO8601")
    return data[["symbol", "t", *FIELDS]], {m.as_posix(): digest(m) for m in result}


def sources() -> tuple[pd.DataFrame, dict, list[dict]]:
    catalog = json.loads(CATALOG.read_text())
    names = sorted({item["historical_symbol"] for item in catalog})
    pinned = Path("evidence/reference.json")
    for item in json.loads(pinned.read_text()).values():
        if digest(Path(item["file"])) != item["sha256"]:
            raise ValueError("Reference digest changed")
    refs = ROOT / "reference"
    refs.mkdir(exist_ok=True, parents=True)
    proof: dict = {
        "reference_sha256": digest(pinned),
        "catalog_sha256": digest(CATALOG),
        "files": {},
    }
    for kind in ("daily", "actions"):
        manifests = collect(
            client(), kind, "sip", names, REFERENCE_START, LAST, root=ROOT / "api"
        )
        data = frames(manifests)
        if data.empty and kind == "actions":
            data = pd.DataFrame(columns=["action_type", "symbol", "process_date"])
        target = refs / f"{kind}.parquet"
        data.to_parquet(target, index=False)
        proof["files"][kind] = {
            "table_sha256": digest(target),
            "requests": {m.as_posix(): digest(m) for m in manifests},
        }
    native = reference(REFERENCE_START, LAST, 14)
    supplement = reference(REFERENCE_START, LAST, 14, refs)
    daily = pd.concat([native, supplement.loc[~supplement.index.isin(native.index)]])
    return daily.sort_index(), proof, catalog


def path_manifest(
    day: str,
    names: set[str],
    alias: pd.DataFrame,
    opening_time: pd.Timestamp,
    closing_time: pd.Timestamp,
    source: Path,
    source_hashes: dict[str, str],
) -> None:
    folder = ROOT / "paths" / day[:4] / day
    folder.mkdir(exist_ok=True, parents=True)
    source_proof = json.loads(source.read_text())
    observed = set(source_proof["query"]["symbols"].split(","))
    needed = sorted(names & observed)
    historical = alias.loc[
        alias.symbol.isin(names - observed)
        & alias.t.ge(opening_time)
        & alias.t.lt(closing_time)
    ]
    native = []
    for page in source_proof["pages"]:
        raw = source.parent / page["file"]
        if digest(raw) != page["sha256"]:
            raise ValueError(f"Source page changed {raw}")
        frame = pq.read_table(
            raw, columns=["symbol", "t", *FIELDS], filters=[("symbol", "in", needed)]
        ).to_pandas()
        frame["t"] = pd.to_datetime(frame.t, utc=True, format="ISO8601")
        native.append(frame)
    table = pd.concat([*native, historical], ignore_index=True)
    path = folder / "derived.parquet"
    table.to_parquet(path, index=False)
    write_json(
        folder / "manifest.json",
        {
            "complete": True,
            "query": {
                "feed": "sip",
                "adjustment": "raw",
                "symbols": ",".join(sorted(names)),
            },
            "transformation": "selection of native and issuer-resolved SIP rows",
            "source_manifests": source_hashes | {source.as_posix(): digest(source)},
            "pages": [{"file": path.name, "sha256": digest(path), "rows": len(table)}],
        },
    )


def main() -> None:
    daily, proof, catalog = sources()
    grid = sessions(FIRST, LAST)
    members = Membership()
    proof["membership_sha256"] = members.sha
    write_json(ROOT / "features.json", proof)
    monthly = list(grid.groupby(grid.index.to_period("M")))
    with ThreadPoolExecutor(4) as pool:
        jobs = [
            (
                sorted({item["historical_symbol"] for item in catalog}),
                str(days.index[0].date()),
                str((days.index[-1] + pd.Timedelta(days=1)).date()),
            )
            for _, days in monthly
        ]
        archive = list(pool.map(fetch_month, jobs))
    available: dict[str, tuple] = {}
    for (_, month), (alias, alias_hashes) in zip(monthly, archive, strict=True):
        alias["date"] = alias.t.dt.strftime("%Y-%m-%d")
        parts = dict(tuple(alias.groupby("date")))
        for day, bounds in month.iterrows():
            date = day.date().isoformat()
            base = SIP_ROOT / date[:4] / date
            names, cube, qc = load_day(base, bounds.open, bounds.close)
            pair = replacements(catalog, members.names(date), date)
            for k in pair:
                if np.isfinite(cube[names == k]).any():
                    raise ValueError(
                        f"Retrospective symbol {k} has observations on {date}"
                    )
            values = pd.DataFrame(
                dict(zip(FIELDS, opening(cube, 5), strict=True)), index=names
            )
            values = values.drop(index=list(pair)).dropna()
            minute = parts.get(date, alias.iloc[:0])
            raw_open = minute.loc[
                minute.symbol.isin(set(pair.values()) - set(names))
                & minute.t.ge(bounds.open)
                & minute.t.lt(bounds.open + pd.Timedelta(minutes=5))
            ].sort_values("t")
            grouped = raw_open.groupby("symbol")
            adj = grouped.agg(
                o=("o", "first"),
                h=("h", "max"),
                l=("l", "min"),
                c=("c", "last"),
                v=("v", "sum"),
            )
            adj = adj.loc[grouped.t.nunique() == 5]
            values = pd.concat([values, adj])
            folder = ROOT / "open" / date
            folder.mkdir(exist_ok=True, parents=True)
            file = folder / "opening.parquet"
            values.rename_axis("symbol").reset_index().to_parquet(file, index=False)
            write_json(
                folder / "receipt.json",
                {
                    "sha256": digest(file),
                    "source_sha256": qc["manifest"],
                    "aliases": pair,
                    "alias_requests": alias_hashes,
                },
            )
            available[date] = (base / "manifest.json", minute, alias_hashes)
        print(f"Identity-corrected opens through {month.index[-1].date()}", flush=True)
    eligible = daily.reset_index()
    eligible = eligible.loc[
        eligible.date.isin(grid.index)
        & (eligible.adv >= 1e6)
        & (eligible.atr > 0.5)
        & ~eligible.action
    ]
    mask = {}
    for stamp in grid.index:
        day = stamp.date().isoformat()
        roster = members.names(day)
        pair = replacements(catalog, roster, day)
        mask[stamp] = (roster - pair.keys()) | set(pair.values())
    eligible = pd.concat(
        [group[group.symbol.isin(mask[d])] for d, group in eligible.groupby("date")]
    )
    signals = plan(eligible, grid, ROOT, FIRST)
    picks = signals.groupby("date").symbol.agg(set).to_dict()
    previous: set[str] = set()
    for stamp, bounds in grid.iterrows():
        date = stamp.date().isoformat()
        current = picks.get(date, set())
        source, alias, hashes = available[date]
        path_manifest(
            date,
            current | previous | {"SPY"},
            alias,
            bounds.open,
            bounds.close,
            source,
            hashes,
        )
        previous = current
    result = Path("evidence/alias_replay.json")
    settle(ROOT, FIRST, LAST, result)
    report = json.loads(result.read_text())
    for row in report["models"].values():
        row.pop("off_index_slot_share")
    report["identity_replay_code_sha256"] = digest(Path(__file__))
    report["alias_slots"] = {
        label: int(group.symbol.isin({e["historical_symbol"] for e in catalog}).sum())
        for label, group in signals.groupby("model")
    }
    report["baseline_checkpoint_sha256"] = digest(
        Path("evidence/checkpoint_metrics.json")
    )
    write_json(result, report)


if __name__ == "__main__":
    main()
