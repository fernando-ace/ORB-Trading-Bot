"""Reconcile both periods, path manifests and the shared wider-universe checkpoint."""

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from orb.alias_check import CATALOG
from orb.alias_replay import replacements
from orb.panel import Membership
from orb.statistics import resamples
from orb.storage import digest, sessions, write_json

ROOT = Path("data/breadth")
EVIDENCE = Path("evidence/breadth_results.json")
PREFIX = Path("evidence/breadth_through_2018-12-31.json")
NATIVE = Path("evidence/selected_holdout.json")


def read_json(path: Path, sha: str | None = None) -> dict:
    if sha and digest(path) != sha:
        raise ValueError(f"Changed content at {path}")
    return json.loads(path.read_text())


def verify_files(receipt: dict) -> None:
    for name, sha in receipt["files"].items():
        if digest(Path(name)) != sha:
            raise ValueError(f"Changed result file {name}")


def compare(broad: pd.DataFrame, native: pd.DataFrame) -> dict:
    result = {}
    keys = ["model", "date"]
    paired = broad[keys + ["return"]].merge(
        native[keys + ["return"]],
        on=keys,
        how="outer",
        suffixes=("_wide", "_native"),
        validate="one_to_one",
    )
    if len(paired) != len(broad) or paired.isna().any().any():
        raise ValueError("Expected matching native and wider sessions")
    for model, df in paired.sort_values(keys).groupby("model"):
        delta = (df.return_wide - df.return_native).to_numpy()
        boot, _, _ = resamples(delta)
        result[model] = {
            "sessions": len(df),
            "mean_wider_minus_native_daily_bp": float(delta.mean() * 10000),
            "paired_mean_daily_difference_95ci_bp": (
                10000 * np.quantile(boot, [0.025, 0.975])
            ).tolist(),
        }
    return result


def main() -> None:
    result = read_json(EVIDENCE)
    control = read_json(PREFIX)
    native = read_json(NATIVE)
    for receipt in (result, control, native):
        verify_files(receipt)
    signal_proof = read_json(ROOT / "signal_manifest.json", result["signal_manifest"])
    paths = read_json(
        ROOT / "results" / "paths.json",
        result["files"][str(ROOT / "results" / "paths.json")],
    )
    grid = sessions("2016-01-04", "2026-11-27")
    dates = grid.index.strftime("%Y-%m-%d").tolist()
    if sorted(paths) != dates or sorted(signal_proof["opens"]) != dates:
        raise ValueError("Incomplete wider-universe calendar")
    sigfile = ROOT / "signals.parquet"
    if (
        digest(sigfile) != signal_proof["signals"]
        or digest(ROOT / "features.json") != signal_proof["features"]
    ):
        raise ValueError("Changed signal or reference inputs")
    signals = pd.read_parquet(sigfile)
    picks = signals.groupby("date").symbol.agg(set).to_dict()
    previous: set[str] = set()
    path_pages = path_bars = requested_opens = complete_opens = 0
    for day in dates:
        opening = ROOT / "open" / day
        note = read_json(opening / "receipt.json", signal_proof["opens"][day])
        file = opening / "opening.parquet"
        if digest(file) != note["sha256"]:
            raise ValueError(f"Opening aggregate changed {day}")
        requested_opens += len(note["symbols"])
        complete_opens += len(pd.read_parquet(file, columns=["symbol"]))
        current = picks.get(day, set())
        root = ROOT / "paths" / day[:4] / day
        manifest = read_json(root / "manifest.json", paths[day]["paths"])
        query = manifest["query"]
        if (
            not manifest["complete"]
            or query["feed"] != "sip"
            or query["adjustment"] != "raw"
            or set(query["symbols"].split(",")) != current | previous | {"SPY"}
        ):
            raise ValueError(f"Changed path query {day}")
        pages = [(root, manifest)]
        if "extra" in paths[day]:
            extra = ROOT / "liquidations" / day[:4] / day
            pages.append(
                (extra, read_json(extra / "manifest.json", paths[day]["extra"]))
            )
        for folder, state in pages:
            for p in state["pages"]:
                if digest(folder / p["file"]) != p["sha256"]:
                    raise ValueError(f"Raw path lost integrity {day}")
                path_pages += 1
                path_bars += p["rows"]
        previous = current

    daily = pd.read_parquet(ROOT / "results" / "daily.parquet")
    trades = pd.read_parquet(ROOT / "results" / "trades.parquet")
    checkpoint = ROOT / "checkpoints" / "2018-12-31"
    earlier = pd.read_parquet(checkpoint / "results" / "daily.parquet")
    axes = ["model", "date"]
    left = (
        daily.loc[daily.date.le("2018-12-31")].sort_values(axes).reset_index(drop=True)
    )
    right = earlier.sort_values(axes).reset_index(drop=True)
    pd.testing.assert_frame_equal(left, right, check_exact=True)
    prefix_trades = pd.read_parquet(checkpoint / "results" / "trades.parquet")
    pd.testing.assert_frame_equal(
        trades.loc[trades.date.le("2018-12-31")].reset_index(drop=True),
        prefix_trades,
        check_exact=True,
    )
    positions = Membership()
    catalog: list[dict] = json.loads(CATALOG.read_text())
    rosters = {}
    for day in dates:
        names = positions.names(day)
        aliases = replacements(catalog, names, day)
        rosters[day] = (names - aliases.keys()) | set(aliases.values())
    off = signals.assign(
        outside=[r.symbol not in rosters[r.date] for r in signals.itertuples()]
    )
    metrics = {}
    for period, lo, hi in (("study", "2016", "2024"), ("subsequent", "2024", "2027")):
        for label, spec in signal_proof["configs"].items():
            df = daily.loc[
                daily.model.eq(label) & daily.date.ge(lo) & daily.date.lt(hi)
            ].sort_values("date")
            fills = trades.loc[
                trades.model.eq(label) & trades.date.ge(lo) & trades.date.lt(hi)
            ]
            orders = off.loc[off.model.eq(label) & off.date.ge(lo) & off.date.lt(hi)]
            if df.date.tolist() != [d for d in dates if lo <= d < hi]:
                raise ValueError(f"Portfolio has missing sessions {label} {period}")
            if not np.allclose(
                df.equity, spec["cash"] + df.pnl.cumsum(), rtol=0, atol=1e-7
            ):
                raise ValueError(f"Equity roll-forward failed {label} {period}")
            for order in fills.itertuples():
                exits = json.loads(order.exit_fills)
                earned = order.side * sum(x[2] * (x[3] - order.entry) for x in exits)
                if sum(x[2] for x in exits) != order.qty or not math.isclose(
                    earned - order.fees - order.borrow, order.net, abs_tol=1e-10
                ):
                    raise ValueError("Trade reconciliation failed")
            if not math.isclose(fills.net.sum(), df.pnl.sum(), abs_tol=1e-7):
                raise ValueError("Completed trades do not reconcile to the portfolio")
            metrics[f"{period}_{label}"] = {
                "sessions": len(df),
                "trades": len(fills),
                "final_equity": float(df.equity.iloc[-1]),
                "slot_share_outside_dated_index": float(orders.outside.mean()),
                "sessions_with_carry": int(df.carried.gt(0).sum()),
                "annual_returns": {
                    yr: float(np.prod(1 + g["return"]) - 1)
                    for yr, g in df.groupby(df.date.str[:4])
                },
                "benchmark_return": float(np.prod(1 + df.spy) - 1),
            }
    native_days = pd.read_parquet("data/selected_holdout/results/daily.parquet")
    early = pd.concat(
        [
            pd.read_parquet(Path("data/study") / day / "daily.parquet")
            for day in dates
            if day <= "2018-12-31"
        ]
    )
    early = early[early.model.isin(["academic", "broker"])]
    write_json(
        Path("evidence/breadth_verification.json"),
        {
            "result_sha256": digest(EVIDENCE),
            "checkpoint_sha256": digest(PREFIX),
            "opening_dates": len(dates),
            "path_pages_verified": path_pages,
            "path_bars": path_bars,
            "requested_open_symbol_sessions": requested_opens,
            "complete_five_minute_open_symbol_sessions": complete_opens,
            "checkpoint_daily_rows_matched": len(left),
            "checkpoint_trades_matched": len(prefix_trades),
            "models": metrics,
            "paired_directory_minus_constituent": {
                "2016_through_2018": compare(left, early),
                "2024_through_2026_11_27": compare(
                    daily[daily.date.ge("2024")], native_days
                ),
            },
        },
    )


if __name__ == "__main__":
    main()
