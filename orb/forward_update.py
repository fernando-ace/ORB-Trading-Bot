"""Chain newly completed sessions onto the sealed native holdout without retuning."""

import argparse
import json
import shutil
from pathlib import Path

import pandas as pd

from .alpaca import collect
from .breadth import frames, open_batch, plan, prepare_paths
from .broad_replay import settle
from .panel import Membership, client
from .statistics import performance
from .storage import digest, sessions, write_json
from .strategy import reference

ORIGIN = Path("data/selected_holdout")
BASE_RESULT = Path("evidence/selected_holdout.json")
BASE_VERIFIED = Path("evidence/holdout_verification.json")
FROM = "2026-11-30"
LAST_VERIFIED_MEMBERSHIP_DATE = "2026-12-01"


def extend_reference(root: Path, end: str, names: set[str]) -> dict:
    baseline = Path("evidence/reference.json")
    history = json.loads(baseline.read_text())
    result: dict = {"frozen_reference": digest(baseline), "new": {}}
    end_at_close = sessions(FROM, end).close.iloc[-1].isoformat()
    for role in ("daily", "actions", "benchmark"):
        old = Path(history[role]["file"])
        if digest(old) != history[role]["sha256"]:
            raise ValueError(f"Frozen {role} input changed")
        if role == "benchmark":
            manifests = collect(
                client(),
                "daily",
                "sip",
                ["SPY"],
                "2026-11-27",
                end_at_close,
                root=root / "api",
                adjustment="all",
            )
            table = frames(manifests)
            if len(table) != len(sessions("2026-11-27", end)):
                raise ValueError("Adjusted SPY update lacks a scheduled session")
        else:
            manifests = collect(
                client(),
                role,
                "sip",
                sorted(names),
                FROM,
                end_at_close if role == "daily" else end,
                root=root / "api",
            )
            table = pd.concat(
                [pd.read_parquet(old), frames(manifests)], ignore_index=True
            )
        dest = root / f"{role}.parquet"
        table.to_parquet(dest, index=False)
        result["new"][role] = {
            "sha256": digest(dest),
            "source": {str(p): digest(p) for p in manifests},
        }
    return result


def run(end: str, workers: int) -> None:
    if not FROM <= end <= LAST_VERIFIED_MEMBERSHIP_DATE:
        raise ValueError(
            "Choose a session covered by the verified constituent timeline"
        )
    update = sessions(FROM, end)
    if update.empty or pd.Timestamp.now(tz="UTC") < update.close.iloc[
        -1
    ] + pd.Timedelta(minutes=16):
        raise ValueError("Latest requested session is still inside SIP delay")
    base = json.loads(BASE_RESULT.read_text())
    audit = json.loads(BASE_VERIFIED.read_text())
    if digest(BASE_RESULT) != audit["receipt_sha256"] or any(
        base["residuals"]["holdout"].values()
    ):
        raise ValueError("Expected a verified, flat starting ledger")
    for f, sha in base["files"].items():
        if digest(Path(f)) != sha:
            raise ValueError(f"Frozen dataset changed at {f}")
    prior_signal = ORIGIN / "signal_manifest.json"
    if digest(prior_signal) != base["signal_manifest"]:
        raise ValueError("Original selection manifest changed")
    proof = json.loads(prior_signal.read_text())
    members = Membership()
    grid = sessions("2026-10-01", end)
    grid = grid.iloc[-(14 + len(update)) :]
    names = {
        str(stamp.date()): members.names(str(stamp.date())) for stamp in grid.index
    }
    root = Path("data/forward") / end
    root.mkdir(parents=True, exist_ok=True)
    refs = extend_reference(root, end, set.union(*names.values(), {"SPY"}))
    write_json(
        root / "features.json",
        refs
        | {
            "membership": members.sha,
            "index_updates": digest(Path("configs/membership_changes.json")),
            "base_receipt": digest(BASE_RESULT),
            "base_verification": digest(BASE_VERIFIED),
            "code_sha256": digest(Path(__file__)),
        },
    )
    for stamp, bounds in grid.iterrows():
        day = stamp.date().isoformat()
        if day < FROM:
            original = ORIGIN / "open" / day
            dest = root / "open" / day
            dest.mkdir(parents=True, exist_ok=True)
            if digest(original / "receipt.json") != proof["opens"][day]:
                raise ValueError(f"Warmup receipt changed on {day}")
            for file in ("opening.parquet", "receipt.json"):
                shutil.copyfile(original / file, dest / file)
            continue
        open_batch((day, bounds, names[day]), root)
    daily = reference("2026-10-01", end, 14, root).reset_index()
    daily = daily.loc[daily.date.isin(update.index)]
    eligible = pd.concat(
        [g[g.symbol.isin(names[str(d.date())])] for d, g in daily.groupby("date")]
    )
    signals = plan(eligible, grid, root, FROM)
    if (
        json.loads((root / "signal_manifest.json").read_text())["configs"]
        != proof["configs"]
    ):
        raise ValueError("Replay inputs diverged from the frozen strategy")
    prepare_paths(signals, update, workers, root)
    result = root / "result.json"
    settle(
        root,
        FROM,
        end,
        result,
        benchmark_source=(
            root / "benchmark.parquet",
            refs["new"]["benchmark"]["sha256"],
        ),
        starting_equity={
            name: stats["terminal_equity"] for name, stats in audit["models"].items()
        },
    )
    after = json.loads(result.read_text())
    latest = pd.read_parquet(root / "results" / "daily.parquet")
    prior = pd.read_parquet(ORIGIN / "results" / "daily.parquet")
    prior_trades = pd.read_parquet(ORIGIN / "results" / "trades.parquet")
    update_trades = pd.read_parquet(root / "results" / "trades.parquet")
    portfolios = {}
    for name in proof["configs"]:
        new = latest[latest.model == name].sort_values("date")
        portfolio = pd.concat([prior[prior.model == name], new], ignore_index=True)
        trades = pd.concat(
            [
                prior_trades[prior_trades.model == name],
                update_trades[update_trades.model == name],
            ]
        )
        perf = performance(portfolio.sort_values("date"), trades)
        if (
            abs(
                perf["total_return"]
                - (new.equity.iloc[-1] / proof["configs"][name]["cash"] - 1)
            )
            > 1e-10
        ):
            raise ValueError("Chained return fails terminal accounting")
        portfolios[name] = {
            "combined": perf,
            "updates": new[["date", "return", "equity", "pnl", "entries"]].to_dict(
                "records"
            ),
        }
    returns = pd.concat(
        [prior[prior.model == "academic"], latest[latest.model == "academic"]]
    ).spy
    write_json(
        Path(f"evidence/forward_through_{end}.json"),
        {
            "original_holdout": digest(BASE_RESULT),
            "forward_signal_manifest": digest(root / "signal_manifest.json"),
            "forward_features": digest(root / "features.json"),
            "forward_run": digest(result),
            "latest_complete_session": end,
            "benchmark_total_return_through_latest": float((1 + returns).prod() - 1),
            "files": after["files"],
            "residual": after["residuals"],
            "models": portfolios,
        },
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--end", default=LAST_VERIFIED_MEMBERSHIP_DATE)
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    run(args.end, args.workers)


if __name__ == "__main__":
    main()
