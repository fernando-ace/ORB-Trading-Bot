"""Reconcile the selected-path native holdout against its frozen inputs and ledgers."""

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from orb.panel import Membership
from orb.storage import digest, sessions, write_json

ROOT = Path("data/selected_holdout")
RECEIPT = Path("evidence/selected_holdout.json")
OUT = Path("evidence/holdout_verification.json")


def load(path: Path, expected: str | None = None) -> dict:
    if expected is not None and digest(path) != expected:
        raise ValueError(f"Content mismatch at {path}")
    return json.loads(path.read_text())


def verify() -> dict:
    result = load(RECEIPT)
    for name, sha in result["files"].items():
        if digest(Path(name)) != sha:
            raise ValueError(f"Result file changed: {name}")
    dataset = load(ROOT / "results" / "paths.json")
    signal_receipt = load(ROOT / "signal_manifest.json", result["signal_manifest"])
    selected = ROOT / "signals.parquet"
    if digest(selected) != signal_receipt["signals"]:
        raise ValueError("Holdout selection digest changed")
    design = signal_receipt["configs"]
    if design.keys() != {"academic", "broker"}:
        raise ValueError("Unexpected holdout configuration")
    if (
        design["academic"]["window"] != 5
        or design["academic"]["picks"] != 20
        or design["broker"]["short"] != "verified"
        or design["broker"]["leverage"] != 1
    ):
        raise ValueError("Frozen strategy invariants missing")
    features = load(ROOT / "features.json", signal_receipt["features"])
    if digest(Path("evidence/reference.json")) != features["reference_sha256"]:
        raise ValueError("Daily data receipt changed")
    members = Membership()
    if members.sha != features["membership_sha256"]:
        raise ValueError("Membership changed")
    grid = (
        sessions(features["start"], features["end"]).index.strftime("%Y-%m-%d").tolist()
    )
    warm = (
        sessions("2023-12-01", features["start"])
        .index.strftime("%Y-%m-%d")
        .tolist()[-15:-1]
    )
    if sorted(dataset) != grid or sorted(signal_receipt["opens"]) != warm + grid:
        raise ValueError("Calendar coverage or warmup mismatch")
    for day, expected in signal_receipt["opens"].items():
        root = ROOT / "open" / day
        opening = load(root / "receipt.json", expected)
        if (
            set(opening["symbols"]) != members.names(day)
            or digest(root / "opening.parquet") != opening["sha256"]
        ):
            raise ValueError(f"Opening window source mismatch {day}")
        symbols = set()
        for raw, sha in opening["requests"].items():
            request = load(Path(raw), sha)
            q = request["request"]["params"]
            if (
                not request["complete"]
                or q["feed"] != "sip"
                or q["adjustment"] != "raw"
            ):
                raise ValueError(f"Incomplete raw opening capture {day}")
            symbols.update(q["symbols"].split(","))
        if symbols != members.names(day):
            raise ValueError(f"Opening request universe changed {day}")
    sig = pd.read_parquet(selected)
    picks = sig.groupby("date").symbol.agg(set).to_dict()
    previous: set[str] = set()
    pages, bars = 0, 0
    for day in grid:
        today = picks.get(day, set())
        folder = ROOT / "paths" / day[:4] / day
        manifest = load(folder / "manifest.json", dataset[day]["paths"])
        q = manifest["query"]
        if (
            not manifest["complete"]
            or q["feed"] != "sip"
            or q["adjustment"] != "raw"
            or set(q["symbols"].split(",")) != today | previous | {"SPY"}
        ):
            raise ValueError(f"Selected path query changed {day}")
        for page in manifest["pages"]:
            path = folder / page["file"]
            if digest(path) != page["sha256"]:
                raise ValueError(f"Minute page changed {path}")
            pages += 1
            bars += page["rows"]
        previous = today

    daily = pd.read_parquet(ROOT / "results" / "daily.parquet").sort_values(
        ["model", "date"]
    )
    trades = pd.read_parquet(ROOT / "results" / "trades.parquet")
    checks = {}
    for label, cfg in design.items():
        df = daily[daily.model == label]
        ledger = trades[trades.model == label]
        starting = float(cfg["cash"])
        if (
            df.date.tolist() != grid
            or not np.allclose(df.equity, starting + df.pnl.cumsum(), rtol=0, atol=1e-7)
            or not np.allclose(
                df["return"],
                df.pnl / df.equity.shift(fill_value=starting),
                rtol=0,
                atol=1e-12,
            )
        ):
            raise ValueError(f"Session ledger fails cash roll-forward {label}")
        if label == "broker" and (ledger.side != 1).any():
            raise ValueError("Unverified short in constrained ledger")
        for trade in ledger.itertuples():
            legs = json.loads(trade.exit_fills)
            if sum(x[2] for x in legs) != trade.qty:
                raise ValueError("Closed order has residual shares")
            raw = trade.side * sum(x[2] * (x[3] - trade.entry) for x in legs)
            if not math.isclose(
                raw - trade.fees - trade.borrow, trade.net, abs_tol=1e-10
            ):
                raise ValueError("Trade ledger fails fill reconciliation")
        residual = result["residuals"]["holdout"][label]
        marked = sum(
            p["record"]["net"]
            + p["record"]["side"] * p["remaining"] * (p["mark"] - p["record"]["entry"])
            for p in residual
        )
        if not math.isclose(ledger.net.sum() + marked, df.pnl.sum(), abs_tol=1e-7):
            raise ValueError(f"Daily and trade net sums disagree {label}")
        checks[label] = {
            "session_rows": len(df),
            "completed_trades_reconciled": len(ledger),
            "unresolved_end_positions": len(residual),
            "sessions_with_carry": int((df.carried > 0).sum()),
            "terminal_equity": float(df.equity.iloc[-1]),
            "annual_returns": {
                year: float(np.prod(1 + segment["return"]) - 1)
                for year, segment in df.groupby(df.date.str[:4])
            },
        }
    return {
        "receipt_sha256": digest(RECEIPT),
        "signals": len(sig),
        "opening_receipts": len(warm + grid),
        "sessions_with_paths": len(grid),
        "path_pages_sha256_verified": pages,
        "path_bars_in_verified_pages": bars,
        "benchmark_total_return": float(
            np.prod(1 + daily.loc[daily.model == "academic", "spy"]) - 1
        ),
        "models": checks,
    }


if __name__ == "__main__":
    write_json(OUT, verify())
