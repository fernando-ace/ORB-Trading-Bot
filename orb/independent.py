"""Independent restricted-panel replay from a content-addressed public minute archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import duckdb
import exchange_calendars as xcals
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import requests

ARCHIVE = Path("data/stocks_bars_1m.parquet")
PREFIX = ARCHIVE.with_suffix(".parquet.part")
SIZE = 10_927_267_185
SHA256 = "59bc5acc7d278680c9090c53b10de6d6add796ebf19586be3873f19e3e789d7b"
REV = "0c6f25f287918b1421c2572d2c9e2b75bd8959a9"
URL = f"https://huggingface.co/datasets/CryptoSpartan/stocks_bars_1m/resolve/{REV}/stocks_bars_1m.parquet"
MEMBERSHIP = Path("data/membership.csv")
MEMBER_HASH = "36326709d46d6cd25834de5df457b16f5f96fad3a06b9beac28f7b88aa0b0d54"
MEMBER_URL = (
    "https://raw.githubusercontent.com/fja05680/sp500/a2430f2af0c79ddf0748e91de11bdeb1616ab5a7/"
    "S%26P%20500%20Historical%20Components%20%26%20Changes%20%28Updated%29.csv"
)
WORK = Path("data/independent")
EVIDENCE = Path("evidence")
HOLDOUT = pd.Timestamp("2024-01-01")
FIELDS = ["open", "high", "low", "close", "volume"]


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch() -> None:
    """Use immutable HTTP byte ranges, with a digest check before publication."""
    if ARCHIVE.exists():
        if ARCHIVE.stat().st_size != SIZE or sha256(ARCHIVE) != SHA256:
            raise ValueError("Local archive integrity check failed")
        return
    parts = Path("data/archive_parts")
    parts.mkdir(exist_ok=True, parents=True)
    prefix_size = PREFIX.stat().st_size if PREFIX.exists() else 0
    chunk = 64 * 1024**2
    offsets = list(range(prefix_size, SIZE, chunk))

    def part(start: int) -> Path:
        stop = min(start + chunk, SIZE)
        output = parts / f"{start}-{stop}"
        if output.exists() and output.stat().st_size == stop - start:
            return output
        for attempt in range(6):
            try:
                with requests.get(
                    URL,
                    headers={"Range": f"bytes={start}-{stop - 1}"},
                    stream=True,
                    timeout=(20, 90),
                ) as response:
                    response.raise_for_status()
                    expected = f"bytes {start}-{stop - 1}/{SIZE}"
                    if response.headers.get("Content-Range") != expected:
                        raise ValueError(
                            "Archive server did not honor exact byte range"
                        )
                    temp = output.with_suffix(".partial")
                    with temp.open("wb") as target:
                        for block in response.iter_content(1024**2):
                            target.write(block)
                    if temp.stat().st_size != stop - start:
                        raise OSError("Truncated archive range")
                    temp.replace(output)
                    return output
            except (requests.RequestException, OSError):
                if attempt == 5:
                    raise
                time.sleep(2**attempt)
        raise AssertionError("unreachable")

    with ThreadPoolExecutor(max_workers=12) as pool:
        files = list(pool.map(part, offsets))
    if PREFIX.exists() and PREFIX.stat().st_size != prefix_size:
        raise RuntimeError("Another downloader is modifying the archive prefix")
    with PREFIX.open("ab") as target:
        for file in files:
            with file.open("rb") as src:
                shutil.copyfileobj(src, target, length=8 * 1024**2)
    if PREFIX.stat().st_size != SIZE or sha256(PREFIX) != SHA256:
        raise ValueError("Archive integrity check failed")
    PREFIX.replace(ARCHIVE)
    for file in files:
        file.unlink()


def metadata() -> tuple[pd.DataFrame, list[str], int]:
    meta = pq.ParquetFile(ARCHIVE).metadata
    timestamps = [
        meta.row_group(i).column(7).statistics for i in range(meta.num_row_groups)
    ]
    start = min(item.min for item in timestamps).date().isoformat()
    end = max(item.max for item in timestamps).date().isoformat()
    # The last local date is admitted only if the archive extends through exchange close.
    schedule = xcals.get_calendar("XNYS", start="2015-12-01", end="2030-12-31").schedule
    schedule = schedule.loc[start:end].copy()
    schedule = schedule.loc[
        schedule.close <= pd.Timestamp(max(item.max for item in timestamps))
    ]
    cal = pd.DataFrame({"date": schedule.index})
    # Convert explicitly because pandas may expose either ns or us datetime columns.
    for key, col in (("start_ms", "open"), ("end_ms", "close")):
        cal[key] = schedule[col].dt.as_unit("ms").astype("int64").to_numpy()
    cal["ordinal"] = np.arange(len(cal))
    cal["utc_day"] = cal.start_ms // 86_400_000
    cal["minutes"] = (cal.end_ms - cal.start_ms) // 60_000
    bounds = sorted(
        {
            meta.row_group(i).column(8).statistics.min
            for i in range(0, meta.num_row_groups, 32)
        }
    )
    return cal, bounds, meta.num_rows


def historical_membership(cal: pd.DataFrame) -> pd.DataFrame:
    if not MEMBERSHIP.exists():
        r = requests.get(MEMBER_URL, timeout=60)
        r.raise_for_status()
        MEMBERSHIP.write_bytes(r.content)
    if sha256(MEMBERSHIP) != MEMBER_HASH:
        raise ValueError("Unexpected index membership source")
    snapshots = pd.read_csv(MEMBERSHIP)
    snapshots["date"] = pd.to_datetime(snapshots.date)
    if cal.date.max() > snapshots.date.max():
        raise ValueError("Membership evidence ends before archive")
    linked = pd.merge_asof(
        cal[["ordinal", "date"]], snapshots, on="date", direction="backward"
    )
    return linked.assign(ticker=linked.tickers.str.split(",")).explode("ticker")[
        ["ordinal", "ticker"]
    ]


def connection(cal: pd.DataFrame) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute("SET memory_limit='1400MB'")
    db.execute("SET threads=3")
    db.execute("SET preserve_insertion_order=false")
    db.execute("SET temp_directory='data/independent/spill'")
    db.register("calendar", cal)
    return db


def day_features(
    db: duckdb.DuckDBPyConnection, lower: str, upper: str | None
) -> pd.DataFrame:
    """Reduce one bounded ticker partition. Keep opening and trailing quality independent."""
    source = "SELECT * FROM read_parquet(?) WHERE ticker >= ?"
    args = [str(ARCHIVE), lower]
    if upper is not None:
        source += " AND ticker < ?"
        args.append(upper)
    query = f"""
        WITH stamped AS (
            SELECT *, epoch_ms(timestamp) AS ts FROM ({source})
        ), regular AS (
            SELECT s.*, c.ordinal, c.start_ms, c.minutes,
                   (ts - c.start_ms) // 60000 AS minute,
                   isfinite(open) AND isfinite(high) AND isfinite(low) AND isfinite(close)
                   AND low > 0 AND high >= greatest(open, close) AND low <= least(open, close)
                   AND volume > 0 AND ts % 60000 = 0 AS valid
            FROM stamped s JOIN calendar c ON ts // 86400000 = c.utc_day
            WHERE ts >= c.start_ms AND ts < c.end_ms
        )
        SELECT ticker, ordinal, any_value(minutes) AS minutes, count(*) AS n,
            count(DISTINCT minute) AS distinct_n, count(*) FILTER (WHERE NOT coalesce(valid,false)) AS bad,
            count(*) FILTER (WHERE minute < 5) AS opening_n,
            count(DISTINCT minute) FILTER (WHERE minute < 5 AND valid) AS opening_good,
            arg_min(open, minute) FILTER (WHERE minute < 5) AS first,
            arg_max(close, minute) FILTER (WHERE minute < 5) AS fifth,
            max(high) FILTER (WHERE minute < 5) AS range_high,
            min(low) FILTER (WHERE minute < 5) AS range_low,
            sum(volume) FILTER (WHERE minute < 5) AS opening_volume,
            min(low) AS day_low, max(high) AS day_high, sum(volume) AS day_volume,
            arg_max(close, minute) AS last, max(minute) AS last_minute
        FROM regular GROUP BY ticker, ordinal
    """
    return db.execute(query, args).df()


def prepare() -> None:
    fetch()
    cal, bounds, rows = metadata()
    WORK.mkdir(parents=True, exist_ok=True)
    db = connection(cal)
    collected = []
    for i, lower in enumerate(bounds):
        upper = bounds[i + 1] if i + 1 < len(bounds) else None
        part = WORK / f"daily-{i:03d}.parquet"
        if not part.exists():
            temp = part.with_suffix(".tmp")
            day_features(db, lower, upper).to_parquet(temp, index=False)
            temp.replace(part)
        collected.append(part)
    days = pd.concat([pd.read_parquet(p) for p in collected], ignore_index=True)
    days = days.sort_values(["ticker", "ordinal"], ignore_index=True)
    temp = WORK / "daily.tmp"
    days.to_parquet(temp, index=False)
    temp.replace(WORK / "daily.parquet")
    print(
        f"Prepared {len(days):,} symbol-sessions from {rows:,} source bars", flush=True
    )


def indicators(block: pd.DataFrame) -> pd.DataFrame:
    """Exactly 14 consecutive preceding exchange sessions, with a preceding close for TR."""
    block = block.copy()
    prior_close = block["last"].shift(1)
    consecutive = block.ordinal.diff().eq(1)
    complete_open = block.opening_n.eq(5) & block.opening_good.eq(5)
    # Inputs from later minutes of the evaluation date never enter eligibility.
    usable_day = (
        block.bad.eq(0)
        & block.n.eq(block.distinct_n)
        & block.n.ge(0.95 * block.minutes)
        & block.last_minute.eq(block.minutes - 1)
    )
    true_range = pd.concat(
        [
            block.day_high - block.day_low,
            (block.day_high - prior_close).abs(),
            (block.day_low - prior_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    true_range = true_range.where(
        consecutive
        & prior_close.notna()
        & usable_day
        & usable_day.shift(1, fill_value=False)
    )
    block["atr"] = true_range.shift(1).rolling(14).mean()
    block["adv"] = block.day_volume.where(usable_day).shift(1).rolling(14).mean()
    normal = block.opening_volume.where(complete_open).shift(1).rolling(14).mean()
    block["rvol"] = block.opening_volume / normal
    # Suppress likely unadjusted price-basis breaks from contaminating historical windows.
    ratio = block["first"] / prior_close
    dislocation = ratio.gt(1.75) | ratio.lt(1 / 1.75)
    block["basis_alert"] = dislocation.rolling(15, min_periods=1).max().astype(bool)
    block["history"] = block.ordinal.sub(block.ordinal.shift(15)).eq(15)
    block["eligible"] = (
        complete_open
        & block.history
        & ~block.basis_alert
        & block["first"].gt(5)
        & block.adv.ge(1_000_000)
        & block.atr.gt(0.5)
        & block.rvol.ge(1)
        & block["first"].ne(block.fifth)
    )
    return block


def rank(days: pd.DataFrame, members: pd.DataFrame) -> pd.DataFrame:
    active = days.loc[days.eligible].merge(
        members, on=["ordinal", "ticker"], validate="1:1"
    )
    active = active.sort_values(
        ["ordinal", "rvol", "ticker"], ascending=[True, False, True]
    )
    selected = active.groupby("ordinal", sort=False).head(20).copy()
    selected["slots"] = selected.groupby("ordinal").ticker.transform("size")
    return selected


@dataclass(frozen=True)
class PathResult:
    trigger_minute: int
    entry_minute: int
    exit_minute: int
    entry: float
    exit: float
    stop: float
    reason: str
    ambiguous: bool
    gap_minutes: int


def replay(
    minutes: np.ndarray,
    bars: np.ndarray,
    signal: int,
    trigger: float,
    distance: float,
    duration: int,
    stress: bool,
) -> PathResult | None:
    """Resolve a single order path in time order; bound ambiguous entry bars adversely."""
    penetration = bars[:, 1] > trigger if signal == 1 else bars[:, 2] < trigger
    triggers = np.flatnonzero(penetration & (minutes >= 5))
    if not len(triggers):
        return None
    event = int(triggers[0])
    entry_i = event + int(stress)
    if entry_i >= len(bars) or (stress and minutes[entry_i] >= duration - 1):
        return None
    friction = 0.0005 if stress else 0
    opening = bars[entry_i, 0]
    raw = opening if stress else signal * max(signal * trigger, signal * opening)
    entry = raw * (1 + signal * friction)
    stop = entry - signal * distance
    after = bars[entry_i:]
    stopped = after[:, 2] <= stop if signal == 1 else after[:, 1] >= stop
    hit = np.flatnonzero(stopped)
    if len(hit):
        exit_i = entry_i + int(hit[0])
        # On a trigger bar, its opening price may precede the order. A gap through
        # the stop applies only to a position already held at that minute's open.
        price = (
            stop
            if exit_i == entry_i
            else signal * min(signal * stop, signal * bars[exit_i, 0])
        )
        reason = "stop"
    else:
        exit_i = len(bars) - 1
        price = bars[exit_i, 3]
        reason = "close" if minutes[exit_i] == duration - 1 else "stale_mark"
    return PathResult(
        int(minutes[event]),
        int(minutes[entry_i]),
        int(minutes[exit_i]),
        entry,
        price * (1 - signal * friction),
        stop,
        reason,
        exit_i == entry_i
        and not stress
        and bool(len(hit))
        and signal * (opening - trigger) < 0,
        int(minutes[exit_i] - minutes[entry_i] - (exit_i - entry_i)),
    )


def outcome_paths(
    db: duckdb.DuckDBPyConnection,
    cal: pd.DataFrame,
    selected: pd.DataFrame,
    bounds: list[str],
) -> pd.DataFrame:
    signals = selected[
        [
            "ordinal",
            "ticker",
            "slots",
            "first",
            "fifth",
            "range_high",
            "range_low",
            "atr",
            "adv",
            "rvol",
            "opening_volume",
        ]
    ].merge(cal, on="ordinal")
    signals.index.name = "signal_id"
    indexed = signals.reset_index()
    db.register("signals", indexed)
    events: list[dict] = []
    for i, lower in enumerate(bounds):
        upper = bounds[i + 1] if i + 1 < len(bounds) else None
        args = [str(ARCHIVE), lower]
        criterion = "ticker >= ?"
        if upper is not None:
            criterion += " AND ticker < ?"
            args.append(upper)
        frame = db.execute(
            f"""
            WITH raw AS (SELECT ticker, epoch_ms(timestamp) AS ts, open, high, low, close, volume
                         FROM read_parquet(?) WHERE {criterion})
            SELECT s.signal_id, (ts - start_ms) // 60000 AS minute,
                   open, high, low, close, volume
            FROM raw r JOIN signals s ON r.ticker=s.ticker AND ts // 86400000 = s.utc_day
            WHERE ts >= start_ms AND ts < end_ms ORDER BY signal_id, minute
        """,
            args,
        ).df()
        for sid, group in frame.groupby("signal_id", sort=False):
            s = signals.loc[sid]
            minutes = group.minute.to_numpy()
            bars = group[FIELDS].to_numpy(dtype=float)
            if (
                np.any(np.diff(minutes) <= 0)
                or not np.isfinite(bars).all()
                or np.any(bars[:, 2] <= 0)
                or np.any(bars[:, 1] < np.maximum(bars[:, 0], bars[:, 3]))
                or np.any(bars[:, 2] > np.minimum(bars[:, 0], bars[:, 3]))
                or np.any(bars[:, 4] <= 0)
            ):
                raise ValueError(
                    f"Ambiguous or malformed selected tape {s.ticker} {s.date.date()}"
                )
            side = 1 if s.fifth > s["first"] else -1
            trigger = s.range_high if side == 1 else s.range_low
            for stress in (False, True):
                if stress and side < 0:
                    continue
                path = replay(
                    minutes, bars, side, trigger, 0.1 * s.atr, int(s.minutes), stress
                )
                if path is None:
                    continue
                cap = None
                if stress:
                    loc = int(np.searchsorted(minutes, path.entry_minute))
                    cap = (
                        int(0.01 * bars[loc - 1, 4])
                        if minutes[loc - 1] == path.entry_minute - 1
                        else 0
                    )
                events.append(
                    dict(
                        model="stress" if stress else "academic",
                        ordinal=int(s.ordinal),
                        ticker=s.ticker,
                        slots=int(s.slots),
                        side=side,
                        rvol=s.rvol,
                        trigger=trigger,
                        atr=s.atr,
                        cap=cap,
                        **asdict(path),
                    )
                )
    return pd.DataFrame(events)


def ledger(
    cal: pd.DataFrame, paths: pd.DataFrame, model: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Budget each simultaneous order from a separate sleeve of opening equity."""
    funds = 25_000.0
    daily, trades = [], []
    groups = dict(tuple(paths.loc[paths.model.eq(model)].groupby("ordinal")))
    for d in cal.itertuples():
        initial = funds
        pnl = 0.0
        traded = 0.0
        for path in groups[d.ordinal].itertuples() if d.ordinal in groups else ():
            sleeve = max(0.0, initial) / path.slots
            risk_qty = sleeve * 0.01 / (0.1 * path.atr)
            leverage = 1 if model == "stress" else 4
            # Reserve both commissions as well as the fill notional in the sleeve.
            qty = int(
                min(risk_qty, leverage * sleeve / (path.entry + 0.007 * leverage))
            )
            if model == "stress":
                qty = min(qty, int(path.cap))
            if not qty:
                continue
            net = qty * (path.side * (path.exit - path.entry) - 0.007)
            turnover = qty * (path.entry + path.exit)
            pnl += net
            traded += turnover
            trades.append(
                dict(
                    date=d.date,
                    model=model,
                    ticker=path.ticker,
                    qty=qty,
                    pnl=net,
                    commission=0.007 * qty,
                    turnover=turnover,
                    **{
                        name: getattr(path, name)
                        for name in [
                            "side",
                            "slots",
                            "rvol",
                            "trigger",
                            "atr",
                            "trigger_minute",
                            "entry_minute",
                            "exit_minute",
                            "entry",
                            "exit",
                            "stop",
                            "reason",
                            "ambiguous",
                            "gap_minutes",
                        ]
                    },
                )
            )
        funds += pnl
        daily.append(
            {
                "date": d.date,
                "model": model,
                "opening_equity": initial,
                "closing_equity": funds,
                "pnl": pnl,
                "turnover": traded,
                "net_return": pnl / initial if initial > 0 else 0,
            }
        )
    return pd.DataFrame(daily), pd.DataFrame(trades)


def summary(daily: pd.DataFrame, trades: pd.DataFrame) -> dict:
    r = daily.net_return.to_numpy()
    eq = np.r_[1.0, np.cumprod(1 + r)]
    turnover = daily.turnover.sum()
    generator = np.random.default_rng(4729284)
    samples = np.empty(2000)
    for j in range(len(samples)):
        starts = generator.integers(0, len(r), size=(len(r) + 4) // 5)
        idx = (starts[:, None] + np.arange(5)) % len(r)
        samples[j] = np.mean(r[idx.ravel()[: len(r)]])
    return {
        "sessions": len(r),
        "total_return": eq[-1] - 1,
        "cagr": eq[-1] ** (252 / len(r)) - 1,
        "sharpe": np.sqrt(252) * r.mean() / r.std(ddof=1)
        if r.std(ddof=1) > 0
        else None,
        "max_drawdown": float(np.min(eq / np.maximum.accumulate(eq) - 1)),
        "trades": len(trades),
        "ambiguous": int(trades.ambiguous.sum()),
        "stale_marks": int((trades.reason == "stale_mark").sum()),
        "gapped_paths": int((trades.gap_minutes > 0).sum()),
        "average_pnl_per_trade": trades.pnl.mean() if len(trades) else None,
        "extra_bps_to_break_even": daily.pnl.sum() / turnover * 10000
        if turnover > 0
        else None,
        "mean_daily_return_95pct_block_ci": list(np.quantile(samples, [0.025, 0.975])),
    }


def run() -> None:
    prepare()
    cal, bounds, rows = metadata()
    days = pd.read_parquet(WORK / "daily.parquet")
    members = historical_membership(cal)
    days = pd.concat(
        [indicators(g) for _, g in days.groupby("ticker", sort=False)],
        ignore_index=True,
    )
    candidates = rank(days, members)
    coverage = members.merge(
        days[["ordinal", "ticker", "n"]], on=["ordinal", "ticker"], how="left"
    )
    out = {
        "dataset_url": URL,
        "archive_sha256": SHA256,
        "membership_url": MEMBER_URL,
        "membership_sha256": MEMBER_HASH,
        "source_rows": rows,
        "archive_bytes": SIZE,
        "first_session": str(cal.date.min().date()),
        "last_session": str(cal.date.max().date()),
        "archive_rth_tickers": int(days.ticker.nunique()),
        "target_tickers": int(members.ticker.nunique()),
        "represented_member_tickers": int(
            coverage.loc[coverage.n.notna(), "ticker"].nunique()
        ),
        "member_symbol_sessions": len(coverage),
        "member_sessions_with_any_bars": int(coverage.n.notna().sum()),
        "member_usable_preselection_sessions": int(
            days.merge(members, on=["ticker", "ordinal"]).eligible.sum()
        ),
        "selected_signal_count": len(candidates),
        "study": {},
        "holdout": {},
    }
    db = connection(cal)
    EVIDENCE.mkdir(exist_ok=True)
    output_frames: dict[str, list[pd.DataFrame]] = {"trades": [], "daily": []}
    for period, mask in (
        ("study", cal.date < HOLDOUT),
        ("holdout", cal.date >= HOLDOUT),
    ):
        segment = cal.loc[mask]
        paths = outcome_paths(
            db, cal, candidates.loc[candidates.ordinal.isin(segment.ordinal)], bounds
        )
        for model in ("academic", "stress"):
            daily, trades = ledger(segment, paths, model)
            out[period][model] = summary(daily, trades)  # type: ignore[index]
            output_frames["trades"].append(trades)
            output_frames["daily"].append(daily)
    files = {}
    for key, frames in output_frames.items():
        dest = EVIDENCE / f"independent_{key}.parquet"
        pd.concat(frames, ignore_index=True).to_parquet(dest, index=False)
        files[dest.name] = sha256(dest)
    out["files"] = files
    (EVIDENCE / "independent_summary.json").write_text(
        json.dumps(out, indent=2, allow_nan=False) + "\n"
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["fetch", "prepare", "run"])
    cmd = p.parse_args().command
    if cmd == "fetch":
        fetch()
    elif cmd == "prepare":
        prepare()
    else:
        run()


if __name__ == "__main__":
    main()
