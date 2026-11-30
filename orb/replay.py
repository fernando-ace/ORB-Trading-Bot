"""Run frozen experiments on a verified, chronological stream of SIP minute panels."""

import argparse
import hashlib
import json
import time
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .engine import Trade, adjusted, capacity, simulate
from .panel import ROOT, Membership
from .storage import digest, sessions, write_json
from .strategy import Strategy, candidates, opening, reference

FIELDS = ["o", "h", "l", "c", "v"]


def design(holdout: bool) -> dict[str, Strategy]:
    base = Strategy.model_validate_json(Path("configs/academic.json").read_text())
    broker = Strategy.model_validate_json(Path("configs/broker.json").read_text())
    models = {"academic": base, "broker": broker}
    if holdout:
        return models
    models.update(
        unfiltered=base.vary(
            selection="all", rvol_floor=0, picks=10000, positions=10000
        ),
        randomized=base.vary(selection="random"),
        momentum=base.vary(entry="momentum"),
        favorable_path=base.vary(path="favorable"),
        long_only=base.vary(short="long_only"),
        range_stop=base.vary(stop="range"),
        delayed=base.vary(delay=1),
        assumed_borrow=broker.vary(short="assumed"),
    )
    sensitivity: dict[str, list[float]] = {
        "window": [10, 15, 30],
        "rvol_floor": [0, 1.5, 2],
        "picks": [5, 10],
        "positions": [5, 10],
        "universe": [50, 100],
        "adv_floor": [2000000],
        "deadline": [30, 90],
        "cash": [10000, 100000],
        "leverage": [1, 2],
        "slippage_bp": [2, 5, 10],
    }
    for field, levels in sensitivity.items():
        for x in levels:
            models[f"{field}_{x}"] = base.vary(**{field: x})
    return models


def load_day(folder: Path, start: pd.Timestamp, end: pd.Timestamp) -> tuple:
    path = folder / "manifest.json"
    state = json.loads(path.read_text())
    if (
        not state["complete"]
        or state["query"]["feed"] != "sip"
        or state["query"]["adjustment"] != "raw"
    ):
        raise ValueError(f"Unusable raw SIP manifest {folder}")
    names = np.array(state["query"]["symbols"].split(","))
    width = int((end - start).total_seconds() / 60)
    cube = np.full((len(names), width, 5), np.nan)
    index = pd.Index(names)
    seen = np.zeros(cube.shape[:2], dtype=bool)
    for page in state["pages"]:
        file = folder / page["file"]
        if digest(file) != page["sha256"]:
            raise ValueError(f"Page digest mismatch {file}")
        frame = pq.read_table(file, columns=["symbol", "t", *FIELDS]).to_pandas()
        if frame.empty:
            continue
        seconds = (
            (pd.to_datetime(frame.t, utc=True) - start).dt.total_seconds().to_numpy()
        )
        mins = (seconds // 60).astype(int)
        syms = index.get_indexer(frame.symbol)
        vals = frame[FIELDS].to_numpy(dtype=float)
        o, h, l, c, v = vals.T
        if (
            len(frame) != page["rows"]
            or np.any(syms < 0)
            or np.any(seconds % 60 != 0)
            or np.any(mins < 0)
            or np.any(mins >= width)
            or not np.isfinite(vals).all()
            or np.any(
                (v <= 0) | (l <= 0) | (l > np.minimum(o, c)) | (h < np.maximum(o, c))
            )
        ):
            raise ValueError(f"Invalid minute record in {file}")
        if seen[syms, mins].any() or len(np.unique(syms * width + mins)) != len(frame):
            raise ValueError(f"Duplicate minute record in {file}")
        seen[syms, mins] = True
        cube[syms, mins] = vals
    return (
        names,
        cube,
        {
            "manifest": digest(path),
            "names": len(names) - 1,
            "observed_names": int(seen[names != "SPY"].any(axis=1).sum()),
            "bars": int(seen.sum()),
            "expected_dense": int(seen.size),
            "complete_open_5": int(seen[names != "SPY", :5].all(axis=1).sum()),
        },
    )


def trade_record(
    t: Trade, day: str, model: str, rv: float, atr: float, adv: float
) -> dict:
    return {
        "model": model,
        "date": day,
        "symbol": t.symbol,
        "side": t.side,
        "qty": t.qty,
        "wanted": t.wanted,
        "entry_min": t.entry.minute,
        "trigger_min": t.entry.trigger_minute,
        "trigger": t.entry.trigger,
        "entry": t.entry.price,
        "stop": t.stop,
        "atr": atr,
        "adv": adv,
        "rvol": float(rv) if np.isfinite(rv) else None,
        "ambiguous": t.ambiguous,
        "fees": t.fees,
        "borrow": t.borrow,
        "spread_slip": t.spread_slip,
        "turnover": t.turnover,
        "net": t.net,
        "exit_fills": json.dumps(
            [[day, x.minute, x.qty, x.price, x.reason] for x in t.exits]
        ),
    }


def close_carry(
    carry: list,
    day: str,
    names: np.ndarray,
    cube: np.ndarray,
    cfg: Strategy,
    closes: pd.Series,
) -> tuple:
    records, pending = [], []
    change = 0.0
    for pos in carry:
        record = pos["record"]
        symbol, side, qty = record["symbol"], record["side"], pos["remaining"]
        prev = pos["mark"]
        found = np.flatnonzero(names == symbol)
        fills = json.loads(record["exit_fills"])
        days = (pd.Timestamp(day) - pd.Timestamp(pos["last_date"])).days
        interest = qty * prev * cfg.borrow_apr * days / 360 if side < 0 else 0.0
        record["borrow"] += interest
        record["net"] -= interest
        change -= interest
        if len(found):
            bars = cube[found[0]]
            for minute in range(len(bars)):
                amount = min(qty, capacity(bars, minute, cfg))
                if not amount:
                    continue
                raw = bars[minute, 0]
                price = adjusted(raw, -side, cfg)
                fee = amount * cfg.commission
                if side > 0:
                    fee += amount * (
                        price * cfg.sell_fee_bp / 10000 + cfg.sell_fee_share
                    )
                change += side * amount * (price - prev) - fee
                record["net"] += side * amount * (price - record["entry"]) - fee
                record["fees"] += fee
                record["turnover"] += amount * price
                record["spread_slip"] += amount * abs(raw - price)
                fills.append([day, minute, amount, price, "resumed_liquidation"])
                qty -= amount
                if qty == 0:
                    break
        record["exit_fills"] = json.dumps(fills)
        if qty:
            mark = closes.get(symbol, np.nan)
            mark = float(mark) if np.isfinite(mark) else prev
            change += side * qty * (mark - prev)
            pending.append(
                {"record": record, "remaining": qty, "mark": mark, "last_date": day}
            )
        else:
            records.append(record)
    return change, records, pending


def run(
    start: str, end: str, out: Path, follow: bool = False, custom: Path | None = None
) -> None:
    holdout = start >= "2024-01-01"
    if not holdout and end >= "2024-01-01":
        raise ValueError("Study and holdout need separate runs and fresh capital")
    models = design(holdout)
    if custom:
        if holdout:
            raise ValueError("Holdout configuration is frozen")
        models = {"custom": Strategy.model_validate_json(custom.read_text())}
    grid = sessions("2016-01-04", end)
    days = grid.loc[start:].index
    if len(days) == 0:
        raise ValueError("No sessions")
    warm = max(c.lookback for c in models.values())
    grid = grid.iloc[max(0, grid.index.get_loc(days[0]) - warm) :]
    for item in json.loads(Path("evidence/reference.json").read_text()).values():
        if digest(Path(item["file"])) != item["sha256"]:
            raise ValueError("Reference data digest mismatch")
    members = Membership()
    refs = {
        k: reference("2015-12-01", end, k)
        for k in {c.lookback for c in models.values()}
    }
    bench = pd.read_parquet("data/benchmark.parquet")
    bench.index = pd.to_datetime(bench.t, utc=True).dt.tz_localize(None).dt.normalize()
    bench = bench.sort_index()
    spy_returns = bench.c.pct_change(fill_method=None)
    spy_returns.iloc[0] = bench.c.iloc[0] / bench.o.iloc[0] - 1
    vol20 = spy_returns.rolling(20).std().shift() * np.sqrt(252)
    trend20 = bench.c.pct_change(20, fill_method=None).shift()
    windows = {c.window for c in models.values()}
    prior: dict[int, deque] = {w: deque(maxlen=warm) for w in windows}
    equity = {k: c.cash for k, c in models.items()}
    carry: dict[str, list] = {k: [] for k in models}
    out.mkdir(parents=True, exist_ok=True)
    protocol = {
        "start": start,
        "end": end,
        "configs": {k: c.model_dump() for k, c in models.items()},
        "reference": digest(Path("evidence/reference.json")),
        "code": {
            p: digest(Path("orb") / p)
            for p in ["replay.py", "engine.py", "strategy.py"]
        },
    }
    if (out / "protocol.json").exists() and json.loads(
        (out / "protocol.json").read_text()
    ) != protocol:
        raise ValueError("Run directory contains a different experiment")
    write_json(out / "protocol.json", protocol)
    qc_rows = {}
    for stamp, bounds in grid.iterrows():
        day = str(stamp.date())
        folder = ROOT / day[:4] / day
        manifest = folder / "manifest.json"
        while not (
            manifest.exists() and json.loads(manifest.read_text()).get("complete")
        ):
            if not follow:
                raise FileNotFoundError(f"Missing complete SIP session {day}")
            time.sleep(15)
        names, cube, qc = load_day(folder, bounds.open, bounds.close)
        if set(names) != members.names(day) | {"SPY"}:
            raise ValueError(f"Membership does not match acquired panel on {day}")
        qc_rows[day] = qc
        signals = {w: opening(cube, w) for w in windows}
        histories = {
            w: pd.DataFrame(list(prior[w])).reindex(columns=names) for w in windows
        }
        for w in windows:
            prior[w].append(pd.Series(signals[w][4], index=names))
        if stamp < days[0]:
            continue
        shard = out / day
        last = shard / "complete.json"
        if last.exists():
            state = json.loads(last.read_text())
            if state["manifest"] != qc["manifest"]:
                raise ValueError("Input hash changed for completed session")
            if any(
                digest(shard / name) != value
                for name, value in state["outputs"].items()
            ):
                raise ValueError("Completed ledger digest mismatch")
            equity, carry = state["equity"], state["carry"]
            continue
        shard.mkdir(exist_ok=True)
        daily, records = [], []
        previous = equity.copy()
        for name, cfg in models.items():
            data = refs[cfg.lookback].loc[stamp].reindex(names)
            sig = signals[cfg.window]
            hist = histories[cfg.window].tail(cfg.lookback)
            mean = (
                hist.mean(skipna=False).to_numpy()
                if len(hist) == cfg.lookback
                else np.full(len(names), np.nan)
            )
            pick, sides, rv = candidates(cfg, day, names, data, sig, mean, set())
            open_carry = bool(carry[name])
            active = (
                []
                if open_carry
                else simulate(
                    cfg,
                    names,
                    cube,
                    pick,
                    sides,
                    sig[1],
                    sig[2],
                    data.atr.to_numpy(),
                    equity[name],
                    True,
                )
            )
            inc, finished, pending = close_carry(
                carry[name], day, names, cube, cfg, data.close
            )
            records.extend(finished)
            gross = np.zeros(cube.shape[1] + 1)
            for t in active:
                rec = trade_record(
                    t,
                    day,
                    name,
                    rv[t.index],
                    data.atr.iloc[t.index],
                    data.adv.iloc[t.index],
                )
                inc += t.net
                qty = t.qty - sum(e.qty for e in t.exits)
                gross[t.entry.minute] += t.qty * t.entry.price
                for e in t.exits:
                    gross[e.minute + 1] -= e.qty * t.entry.price
                if qty:
                    observed = cube[t.index, :, 3]
                    observed = observed[np.isfinite(observed)]
                    mark = data.close.iloc[t.index]
                    mark = float(mark) if np.isfinite(mark) else float(observed[-1])
                    inc += t.side * qty * (mark - t.entry.price)
                    pending.append(
                        {
                            "record": rec,
                            "remaining": qty,
                            "mark": mark,
                            "last_date": day,
                        }
                    )
                else:
                    records.append(rec)
            carry[name] = pending
            equity[name] += inc
            exposure = np.cumsum(gross)[:-1] / max(previous[name], 1e-12)
            daily.append(
                {
                    "model": name,
                    "date": day,
                    "equity": equity[name],
                    "pnl": inc,
                    "return": inc / previous[name] if previous[name] > 0 else 0.0,
                    "selected": len(pick),
                    "entries": len(active),
                    "exposure": exposure.mean() if not open_carry else np.nan,
                    "peak_gross": exposure.max() if not open_carry else np.nan,
                    "carried": len(pending),
                    "carry_at_open": open_carry,
                    "spy": spy_returns.loc[stamp],
                    "spy_lag_vol": vol20.loc[stamp],
                    "spy_lag_trend": trend20.loc[stamp],
                }
            )
        pd.DataFrame(daily).to_parquet(shard / "daily.parquet", index=False)
        pd.DataFrame(records).to_parquet(shard / "trades.parquet", index=False)
        write_json(
            last,
            {
                "manifest": qc["manifest"],
                "equity": equity,
                "carry": carry,
                "outputs": {
                    k: digest(shard / k) for k in ("daily.parquet", "trades.parquet")
                },
            },
        )
        if stamp.day <= 3:
            print(f"Replayed {day}", flush=True)
    write_json(out / "dataset.json", qc_rows)
    hashes = {p.parent.name: digest(p) for p in sorted(out.glob("*/complete.json"))}
    write_json(
        out / "result.json",
        {
            "sessions": len(hashes),
            "final_equity": equity,
            "residual": carry,
            "protocol_sha256": digest(out / "protocol.json"),
            "dataset_sha256": digest(out / "dataset.json"),
            "ledger_root": hashlib.sha256(
                json.dumps(hashes, sort_keys=True).encode()
            ).hexdigest(),
        },
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--follow", action="store_true")
    p.add_argument("--config", type=Path)
    a = p.parse_args()
    run(a.start, a.end, a.out, a.follow, a.config)


if __name__ == "__main__":
    main()
