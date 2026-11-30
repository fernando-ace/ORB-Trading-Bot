"""Summarize coverage for a completed interval of verified raw SIP minute data."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from .panel import ROOT, Membership
from .replay import load_day
from .storage import digest, sessions, write_json


def summarize(start: str, end: str, output: Path) -> None:
    membership = Membership()
    stats: dict[str, list[dict]] = {}
    names_seen: set[str] = set()
    expected: set[str] = set()
    receipts = {}
    for stamp, bounds in sessions(start, end).iterrows():
        day = stamp.date().isoformat()
        folder = ROOT / day[:4] / day
        names, data, quality = load_day(folder, bounds.open, bounds.close)
        current = set(names) - {"SPY"}
        if current != membership.names(day):
            raise ValueError(f"Unexpected constituent query on {day}")
        expected |= current
        frame = data[names != "SPY", :, 4]
        present = np.isfinite(frame)
        names_seen.update(names[names != "SPY"][present.any(axis=1)].tolist())
        receipts[day] = quality["manifest"]
        stats.setdefault(day[:4], []).append(
            {
                "requested_name_sessions": len(current),
                "observed_name_sessions": quality["observed_names"],
                "complete_five_minute_open": quality["complete_open_5"],
                "requested_minute_slots": present.size,
                "observed_minute_slots": int(present.sum()),
                "open_to_close_dense_name_sessions": int(present.all(axis=1).sum()),
                "absent_closing_minute_with_observed_open": int(
                    (present[:, 0] & ~present[:, -1]).sum()
                ),
            }
        )
    if not stats:
        raise ValueError("No sessions in interval")
    totals = {
        yr: {
            "sessions": len(records),
            **{key: sum(x[key] for x in records) for key in records[0]},
        }
        for yr, records in stats.items()
    }
    write_json(
        output,
        {
            "start": start,
            "end": end,
            "unique_constituents_requested": len(expected),
            "unique_constituents_with_any_bar": len(names_seen),
            "unique_constituents_without_bars": sorted(expected - names_seen),
            "ordered_source_manifest_hashes_sha256": hashlib.sha256(
                json.dumps(receipts, sort_keys=True).encode()
            ).hexdigest(),
            "code_sha256": digest(Path(__file__)),
            "by_year": totals,
        },
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2016-01-04")
    p.add_argument("--end", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    summarize(a.start, a.end, a.out)


if __name__ == "__main__":
    main()
