"""Validate every session and portfolio in the full preregistered native study."""

import json
import math
from pathlib import Path

import numpy as np

from orb.panel import ROOT as SIP_ROOT
from orb.replay import design
from orb.report import read_run
from orb.storage import digest, sessions, write_json

ROOT = Path("data/study")
START, END = "2016-01-04", "2023-12-29"


def main() -> None:
    daily, trades, protocol, result = read_run(ROOT)
    if protocol["configs"] != {
        label: cfg.model_dump() for label, cfg in design(False).items()
    }:
        raise ValueError("Study scenarios diverged from the registered grid")
    if protocol["reference"] != digest(Path("evidence/reference.json")):
        raise ValueError("Reference dataset receipt changed")
    dates = sessions(START, END).index.strftime("%Y-%m-%d").tolist()
    dataset = json.loads((ROOT / "dataset.json").read_text())
    if list(dataset) != dates or result["sessions"] != len(dates):
        raise ValueError("Study contains unexpected or missing scheduled dates")
    totals: dict[str, dict[str, int]] = {}
    for day, receipt in dataset.items():
        path = SIP_ROOT / day[:4] / day / "manifest.json"
        if digest(path) != receipt["manifest"]:
            raise ValueError(f"SIP manifest changed on {day}")
        group = totals.setdefault(day[:4], {k: 0 for k in receipt if k != "manifest"})
        for key in group:
            group[key] += receipt[key]
    expected_models = set(protocol["configs"])
    if set(daily.model) != expected_models or set(trades.model) - expected_models:
        raise ValueError("Unregistered portfolio appears in study")
    checked = {}
    for name, spec in protocol["configs"].items():
        portfolio = daily[daily.model == name]
        fills = trades[trades.model == name]
        initial = spec["cash"]
        eq = portfolio.equity
        starts = eq.shift(fill_value=initial)
        with np.errstate(invalid="ignore", divide="ignore"):
            expected_return = np.where(starts > 0, portfolio.pnl / starts, 0.0)
        if (
            portfolio.date.tolist() != dates
            or not np.allclose(eq, initial + portfolio.pnl.cumsum(), rtol=0, atol=1e-6)
            or not np.allclose(portfolio["return"], expected_return, rtol=0, atol=1e-12)
            or not math.isclose(
                float(eq.iloc[-1]), result["final_equity"][name], abs_tol=1e-6
            )
        ):
            raise ValueError(f"Cash or calendar reconciliation failed for {name}")
        for rec in fills.itertuples():
            exits = json.loads(rec.exit_fills)
            settled = (
                rec.side * sum(e[2] * (e[3] - rec.entry) for e in exits)
                - rec.fees
                - rec.borrow
            )
            if sum(e[2] for e in exits) != rec.qty or not math.isclose(
                settled, rec.net, abs_tol=1e-10
            ):
                raise ValueError(f"Trade arithmetic failed for {name}")
        residual = result["residual"][name]
        mark = sum(
            p["record"]["net"]
            + p["record"]["side"] * p["remaining"] * (p["mark"] - p["record"]["entry"])
            for p in residual
        )
        if not math.isclose(fills.net.sum() + mark, portfolio.pnl.sum(), abs_tol=1e-6):
            raise ValueError(f"Trade ledger does not close to portfolio net for {name}")
        checked[name] = {
            "session_rows": len(portfolio),
            "trade_count": len(fills),
            "pending_at_cutoff": len(residual),
            "sessions_with_carry": int(portfolio.carried.gt(0).sum()),
            "terminal_equity": float(eq.iloc[-1]),
        }
    write_json(
        Path("evidence/native_study_verification.json"),
        {
            "source": digest(ROOT / "result.json"),
            "protocol": result["protocol_sha256"],
            "dataset": result["dataset_sha256"],
            "ledger_root": result["ledger_root"],
            "sessions": len(dates),
            "data_coverage": totals,
            "models": checked,
            "daily_rows": len(daily),
            "trade_rows": len(trades),
        },
    )


if __name__ == "__main__":
    main()
