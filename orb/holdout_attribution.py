"""Explain frozen SIP holdout losses without changing signals, orders or fills."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .storage import digest, write_json

ROOT = Path("data/selected_holdout")
RESULT = Path("evidence/selected_holdout.json")
VERIFIED = Path("evidence/holdout_verification.json")


def summarize(rows: pd.DataFrame) -> dict:
    volume = rows.turnover.sum()
    values = {
        "trades": len(rows),
        "net": float(rows.net.sum()),
        "mean_net": float(rows.net.mean()),
        "win_rate": float(rows.net.gt(0).mean()),
        "net_before_modeled_costs": float(rows.before_cost.sum()),
        "modeled_cost": float(rows.cost.sum()),
        "holding_minutes_median": float(rows.holding_minutes.median()),
    }
    return values | {
        "net_basis_points_of_turnover": float(10_000 * rows.net.sum() / volume)
    }


def attribution(trades: pd.DataFrame, configs: dict) -> dict:
    trades = trades.copy()
    legs = trades.exit_fills.map(json.loads)
    if any(
        any(e[0] != d for e in order)
        for d, order in zip(trades.date, legs, strict=True)
    ):
        raise ValueError("Intraday attribution requires a flat-at-close ledger")
    trades["exit_path"] = legs.map(
        lambda exits: "stop" if exits[0][-1] == "stop" else "scheduled"
    )
    trades["holding_minutes"] = legs.map(lambda exits: exits[-1][1]) - trades.entry_min
    trades["cost"] = trades.fees + trades.borrow + trades.spread_slip
    trades["before_cost"] = trades.net + trades.cost
    trades["entry_window_et"] = pd.cut(
        trades.entry_min,
        [5, 30, 90, 210, 390],
        right=False,
        labels=["09:35–09:59", "10:00–10:59", "11:00–12:59", "13:00–close"],
    )
    trades["rvol"] = pd.cut(
        trades.rvol,
        [1.0, 1.5, 2.0, 3.0, np.inf],
        right=False,
        labels=["1–<1.5", "1.5–<2", "2–<3", "3 or higher"],
    )
    trades["year"] = trades.date.str[:4]
    if trades[["entry_window_et", "rvol"]].isna().any().any():
        raise ValueError(
            "Trades outside frozen ORB timing or relative volume thresholds"
        )
    groups = {}
    for label, rows in trades.groupby("model", sort=True):
        out = {"all": summarize(rows)}
        for key in ("year", "exit_path", "entry_window_et", "rvol", "ambiguous"):
            out[key] = {
                str(category): summarize(subgroup)
                for category, subgroup in rows.groupby(key, observed=True, sort=True)
            }
        stopped = rows[rows.exit_path == "stop"]
        cfg = configs[label]
        friction = (cfg["half_spread_bp"] + cfg["slippage_bp"]) / 10000
        price = stopped.exit_fills.map(lambda s: json.loads(s)[0][3]) / (
            1 - stopped.side * friction
        )
        gap = stopped.side * (price - stopped.stop)
        out["first_stop_fill_vs_intended_stop"] = {
            "trades": len(stopped),
            "worse_after_removing_configured_friction": int(gap.lt(-1e-9).sum()),
            "better_after_removing_configured_friction": int(gap.gt(1e-9).sum()),
            "median_signed_price_difference_bp": float(
                (10000 * gap / stopped.stop.abs()).median()
            ),
        }
        groups[label] = out
    return groups


def regimes(daily: pd.DataFrame, benchmark: pd.DataFrame) -> dict:
    benchmark = benchmark.set_index(
        pd.to_datetime(benchmark.t, utc=True).dt.strftime("%Y-%m-%d")
    ).sort_index()
    returns = benchmark.c.pct_change(fill_method=None)
    vol = returns.rolling(20).std().shift() * np.sqrt(252)
    trend = benchmark.c.pct_change(20, fill_method=None).shift()
    data = daily.join(pd.DataFrame({"vol": vol, "trend": trend}), on="date")
    if data[["vol", "trend"]].isna().any().any():
        raise ValueError("SPY history is incomplete")
    data["regime"] = np.char.add(
        np.where(data.vol > 0.2, "vol>20%", "vol<=20%"),
        np.where(data.trend > 0, " rising", " falling"),
    )
    return {
        m: {
            name: {
                "sessions": len(group),
                "mean_daily_bp": float(group["return"].mean() * 10000),
            }
            for name, group in rows.groupby("regime", sort=True)
        }
        for m, rows in data.groupby("model", sort=True)
    }


def main() -> None:
    proof = json.loads(RESULT.read_text())
    verified = json.loads(VERIFIED.read_text())
    if digest(RESULT) != verified["receipt_sha256"]:
        raise ValueError("Attribution requires the independently reconciled holdout")
    if any(proof["residuals"]["holdout"].values()):
        raise ValueError("Attribution requires a settled portfolio")
    for name, sha in proof["files"].items():
        if digest(Path(name)) != sha:
            raise ValueError(f"Holdout file changed: {name}")
    decisions = ROOT / "signal_manifest.json"
    bench = Path("data/benchmark.parquet")
    if (
        digest(decisions) != proof["signal_manifest"]
        or digest(bench) != proof["benchmark_sha256"]
    ):
        raise ValueError("Source/config mismatch")
    config = json.loads(decisions.read_text())["configs"]
    trades = pd.read_parquet(ROOT / "results" / "trades.parquet")
    day = pd.read_parquet(ROOT / "results" / "daily.parquet")
    write_json(
        Path("evidence/holdout_attribution.json"),
        {
            "protocol": "descriptive, fixed fills",
            "holdout_sha256": digest(RESULT),
            "holdout_verification_sha256": digest(VERIFIED),
            "code_sha256": digest(Path(__file__)),
            "trade_groups": attribution(trades, config),
            "lagged_spy_regimes": regimes(day, pd.read_parquet(bench)),
        },
    )


if __name__ == "__main__":
    main()
