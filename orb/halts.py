"""Apply known exchange halt intervals to minute-level execution data."""

import argparse
import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .alpaca import collect
from .breadth import frames
from .panel import client
from .storage import digest, write_json

SOURCE = "https://www.nyse.com/api/trade-halts/current/download"


@dataclass(frozen=True)
class Halt:
    symbol: str
    start: pd.Timestamp
    end: pd.Timestamp | None
    reason: str


def read_nyse(data: bytes) -> list[Halt]:
    frame = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False)

    def parse(date: str, time: str) -> pd.Timestamp:
        return pd.Timestamp(f"{date} {time}", tz="America/New_York").tz_convert("UTC")

    frame["start"] = [
        parse(row["Halt Date"], row["Halt Time"]) for _, row in frame.iterrows()
    ]
    events = []
    following: dict[str, pd.Timestamp | None] = {}
    for _, row in frame.sort_values("start", ascending=False).iterrows():
        symbol, start = row["Symbol"].strip(), row.start
        resume_date, resume_time = row["Resume Date"], row["NYSE Resume Time"]
        if resume_date == "See Subsequent Halt" or resume_time == "See Subsequent Halt":
            end = following.get(symbol)
        else:
            end = (
                parse(resume_date, resume_time) if resume_date and resume_time else None
            )
        if end is not None and end <= start:
            raise ValueError(f"Resume must follow halt for {symbol}")
        events.append(Halt(symbol, start, end, row["Reason"]))
        following[symbol] = end
    return events


def execution_mask(
    names: np.ndarray, opens: pd.DatetimeIndex, halts: list[Halt]
) -> np.ndarray:
    """Mark any minute overlapping a known pause, including partial boundary bars."""
    if opens.tz is None:
        raise ValueError("Execution minutes require an explicit timezone")
    blocked = np.zeros((len(names), len(opens)), dtype=bool)
    for event in halts:
        affected = opens + pd.Timedelta(minutes=1) > event.start
        if event.end is not None:
            affected &= opens < event.end
        blocked[names == event.symbol] |= np.asarray(affected)
    return blocked


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("symbol")
    p.add_argument("--date", required=True)
    p.add_argument(
        "--csv",
        type=Path,
        required=True,
        help="Pinned NYSE halt snapshot or new cache file",
    )
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if not args.csv.exists():
        payload = requests.get(SOURCE, timeout=40)
        payload.raise_for_status()
        args.csv.parent.mkdir(exist_ok=True, parents=True)
        args.csv.write_bytes(payload.content)
    records = read_nyse(args.csv.read_bytes())
    date = pd.Timestamp(args.date, tz="America/New_York")
    eligible = [
        h
        for h in records
        if h.symbol == args.symbol
        and date <= h.start < date + pd.Timedelta(days=1)
        and h.end is not None
        and h.end < pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=18)
    ]
    if not eligible:
        raise ValueError("No completed halt old enough for a delayed SIP cross-check")
    event = min(eligible, key=lambda h: h.start)
    assert event.end is not None
    lo = event.start.floor("min") - pd.Timedelta(minutes=2)
    hi = event.end.ceil("min") + pd.Timedelta(minutes=2)
    manifests = collect(
        client(), "minute", "sip", [args.symbol], lo.isoformat(), hi.isoformat()
    )
    bars = frames(manifests)
    bars["t"] = pd.to_datetime(bars.t, utc=True)
    labels = pd.date_range(lo, hi, freq="min")
    blocked = execution_mask(np.array([args.symbol]), labels, [event])[0]
    observed = labels.isin(bars.t)
    rows = [
        {
            "utc": t.isoformat(),
            "observed_bar": bool(present),
            "overlaps_halt": bool(pause),
        }
        for t, present, pause in zip(labels, observed, blocked, strict=True)
    ]
    fully_inside = (labels >= event.start) & (
        labels + pd.Timedelta(minutes=1) <= event.end
    )
    write_json(
        args.out,
        {
            "halt_source": SOURCE,
            "csv_sha256": digest(args.csv),
            "symbol": event.symbol,
            "halt_start_utc": event.start.isoformat(),
            "resume_utc": event.end.isoformat(),
            "reason": event.reason,
            "sip_sources": {str(m): digest(m) for m in manifests},
            "minutes": rows,
            "fully_halted_minutes": int(fully_inside.sum()),
            "sip_bars_during_full_halt": int((fully_inside & observed).sum()),
            "sip_bars_in_overlapping_boundary_minutes": int(
                (~fully_inside & blocked & observed).sum()
            ),
        },
    )


if __name__ == "__main__":
    main()
