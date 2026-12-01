"""Settle wide-cohort signals against authenticated minute paths."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .breadth import END, ROOT
from .engine import simulate
from .panel import Membership, fetch_day
from .replay import close_carry, design, load_day, trade_record
from .statistics import performance
from .storage import digest, sessions, write_json


def settle(
    root: Path,
    start: str,
    end: str,
    report: Path,
    path_root: Path | None = None,
    *,
    benchmark_source: tuple[Path, str] | None = None,
    starting_equity: dict[str, float] | None = None,
) -> None:
    path = root / "signals.parquet"
    signal_receipt = root / "signal_manifest.json"
    proof = json.loads(signal_receipt.read_text())
    if digest(path) != proof["signals"]:
        raise ValueError("Selection digest mismatch")
    models = design(True)
    if {k: c.model_dump() for k, c in models.items()} != proof["configs"]:
        raise ValueError("Selection configuration changed")
    sig = pd.read_parquet(path)
    groups = dict(tuple(sig.groupby("date")))
    members = Membership()
    benchmark_file, benchmark_hash = benchmark_source or (
        Path("data/benchmark.parquet"),
        json.loads(Path("evidence/reference.json").read_text())["benchmark"]["sha256"],
    )
    if digest(benchmark_file) != benchmark_hash:
        raise ValueError("Invalid benchmark")
    benchmark = pd.read_parquet(benchmark_file)
    benchmark.index = pd.to_datetime(benchmark.t, utc=True).dt.strftime("%Y-%m-%d")
    spy = benchmark.c.pct_change(fill_method=None)
    spy.iloc[0] = benchmark.c.iloc[0] / benchmark.o.iloc[0] - 1
    output = root / "results"
    output.mkdir(exist_ok=True)
    receipts, trades, dailies = {}, [], []
    equity = (
        {k: c.cash for k, c in models.items()}
        if starting_equity is None
        else starting_equity.copy()
    )
    if equity.keys() != models.keys() or any(
        not np.isfinite(v) or v <= 0 for v in equity.values()
    ):
        raise ValueError("Invalid opening portfolio state")
    carry: dict[str, list] = {k: [] for k in models}
    final_carry = {}
    for stamp, bounds in sessions(start, end).iterrows():
        day = str(stamp.date())
        if start < "2024-01-02" and day == "2024-01-02":
            final_carry["study"] = carry
            equity = {k: c.cash for k, c in models.items()}
            carry = {k: [] for k in models}
        folder = (path_root or root) / "paths" / day[:4] / day
        names, cube, qc = load_day(folder, bounds.open, bounds.close)
        receipts[day] = {"paths": qc["manifest"]}
        extra = {
            p["record"]["symbol"] for positions in carry.values() for p in positions
        } - set(names)
        if extra:
            fingerprint = hashlib.sha256(",".join(sorted(extra)).encode()).hexdigest()
            fetch_day(
                (day, bounds.open, bounds.close, extra, fingerprint),
                root / "liquidations",
            )
            syms, bars, extra_qc = load_day(
                root / "liquidations" / day[:4] / day, bounds.open, bounds.close
            )
            needed = np.isin(syms, sorted(extra))
            names, cube = (
                np.r_[names, syms[needed]],
                np.concatenate([cube, bars[needed]]),
            )
            receipts[day]["extra"] = extra_qc["manifest"]
        idx = pd.Index(names)
        closes = pd.DataFrame(cube[:, :, 3], index=idx).ffill(axis=1).iloc[:, -1]
        for label, cfg in models.items():
            today = groups.get(day, sig.iloc[:0])
            selected = today[today.model == label].sort_values("rank")
            f = selected.set_index("symbol").reindex(names)
            pick = idx.get_indexer(selected.symbol)
            if (pick < 0).any():
                raise ValueError("Ranked symbol missing from path request")
            before = equity[label]
            open_carry = bool(carry[label])
            pnl, finished, pending = close_carry(
                carry[label], day, names, cube, cfg, closes
            )
            trades.extend(finished)
            active = (
                []
                if open_carry
                else simulate(
                    cfg,
                    names,
                    cube,
                    pick,
                    f.side.values,
                    f.high.values,
                    f.low.values,
                    f.atr.values,
                    before,
                    True,
                )
            )
            gross = np.zeros(cube.shape[1] + 1)
            for t in active:
                rec = trade_record(
                    t,
                    day,
                    label,
                    f.rvol.iloc[t.index],
                    f.atr.iloc[t.index],
                    f.adv.iloc[t.index],
                )
                pnl += t.net
                remaining = t.qty - sum(x.qty for x in t.exits)
                gross[t.entry.minute] += t.entry.price * t.qty
                for x in t.exits:
                    gross[x.minute + 1] -= t.entry.price * x.qty
                if remaining:
                    mark = float(closes[t.symbol])
                    pnl += remaining * t.side * (mark - t.entry.price)
                    pending.append(
                        {
                            "record": rec,
                            "remaining": remaining,
                            "mark": mark,
                            "last_date": day,
                        }
                    )
                else:
                    trades.append(rec)
            carry[label] = pending
            equity[label] += pnl
            exposure = (
                gross.cumsum()[:-1] / before if before > 0 else np.zeros(cube.shape[1])
            )
            dailies.append(
                {
                    "date": day,
                    "model": label,
                    "equity": equity[label],
                    "pnl": pnl,
                    "return": pnl / before if before > 0 else 0.0,
                    "selected": len(pick),
                    "entries": len(active),
                    "off_index": int((~selected.symbol.isin(members.names(day))).sum()),
                    "carried": len(pending),
                    "spy": spy.loc[day],
                    "exposure": np.nan if open_carry else exposure.mean(),
                    "peak_gross": np.nan if open_carry else exposure.max(),
                }
            )
    final_carry["holdout" if end >= "2024-01-02" else "study"] = carry
    d, t = pd.DataFrame(dailies), pd.DataFrame(trades)
    d.to_parquet(output / "daily.parquet", index=False)
    t.to_parquet(output / "trades.parquet", index=False)
    write_json(output / "paths.json", receipts)
    summary = {}
    for period, lo, hi in [("study", "2016", "2024"), ("holdout", "2024", "2027")]:
        for model, df in d[d.date.ge(lo) & d.date.lt(hi)].groupby("model"):
            completed = t[t.date.ge(lo) & t.date.lt(hi) & t.model.eq(model)]
            metrics = performance(df, completed)
            metrics["off_index_slot_share"] = float(
                df.off_index.sum() / df.selected.sum()
            )
            summary[f"{period}_{model}"] = metrics
    write_json(
        report,
        {
            "models": summary,
            "residuals": final_carry,
            "signal_manifest": digest(signal_receipt),
            "benchmark_sha256": benchmark_hash,
            "starting_equity": starting_equity
            or {k: c.cash for k, c in models.items()},
            "source_code": {
                m: digest(Path("orb") / m)
                for m in [
                    "broad_replay.py",
                    "breadth.py",
                    "engine.py",
                    "strategy.py",
                    "replay.py",
                    "directories.py",
                ]
            },
            "files": {str(p): digest(p) for p in output.iterdir() if p.is_file()},
        },
    )


def main() -> None:
    settle(ROOT, "2016-01-04", END, Path("evidence/breadth_results.json"))


if __name__ == "__main__":
    main()
