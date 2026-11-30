"""Atomic research artifacts and the exchange session grid."""

import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import exchange_calendars as xcals
import pandas as pd


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(value, f, sort_keys=True, indent=2, allow_nan=False)
        f.write("\n")
    Path(f.name).replace(path)


def sessions(start: str, end: str) -> pd.DataFrame:
    cal = xcals.get_calendar("XNYS", start="2015-01-01", end="2030-12-31")
    frame = cal.schedule.loc[start:end, ["open", "close"]].copy()
    frame.index.name = "session"
    return frame
