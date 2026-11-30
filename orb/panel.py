"""Dated constituent panel and parallel, crash-resumable consolidated minute downloads."""

import argparse
import csv
import hashlib
import json
import threading
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
import requests

from .alpaca import MarketData
from .storage import digest, sessions, write_json

REV = "a2430f2af0c79ddf0748e91de11bdeb1616ab5a7"
MEMBERS = f"https://raw.githubusercontent.com/fja05680/sp500/{REV}/S%26P%20500%20Historical%20Components%20%26%20Changes%20%28Updated%29.csv"
ROOT = Path("data/sip")
LIMIT_LOCK = threading.Lock()
LOCAL = threading.local()
last_request = 0.0


class Membership:
    def __init__(self, path: Path = Path("data/membership.csv")) -> None:
        if not path.exists():
            response = requests.get(MEMBERS, timeout=60)
            response.raise_for_status()
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as f:
                f.write(response.content)
            Path(f.name).replace(path)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = sorted(
                (r["date"], set(r["tickers"].split(",")))
                for r in csv.DictReader(stream)
            )
        self.dates = [x[0] for x in rows]
        self.groups = [x[1] for x in rows]
        self.sha = digest(path)
        if path == Path("data/membership.csv"):
            if (
                self.sha
                != "36326709d46d6cd25834de5df457b16f5f96fad3a06b9beac28f7b88aa0b0d54"
            ):
                raise ValueError("Historical membership archive digest mismatch")
            for change in json.loads(
                Path("configs/membership_changes.json").read_text()
            ):
                prior = self.groups[-1]
                added, removed = set(change["add"]), set(change["remove"])
                if (
                    added & prior
                    or not removed <= prior
                    or change["effective"] <= self.dates[-1]
                ):
                    raise ValueError("Inconsistent dated constituent change")
                self.dates.append(change["effective"])
                self.groups.append((prior - removed) | added)

    def names(self, day: str) -> set[str]:
        i = bisect_right(self.dates, day) - 1
        if i < 0:
            raise ValueError("Date precedes membership archive")
        return self.groups[i]


def client() -> MarketData:
    if not hasattr(LOCAL, "api"):
        LOCAL.api = MarketData()
    return LOCAL.api


def get(path: str, params: dict) -> dict:
    global last_request
    with LIMIT_LOCK:
        time.sleep(max(0, 0.34 - (time.monotonic() - last_request)))
        last_request = time.monotonic()
    return client().get(path, params)


def fetch_day(job: tuple, root: Path = ROOT) -> str:
    date, opening, closing, names, membership_hash = job
    folder = root / date[:4] / date
    folder.mkdir(parents=True, exist_ok=True)
    params = {
        "symbols": ",".join(sorted(names | {"SPY"})),
        "feed": "sip",
        "adjustment": "raw",
        "timeframe": "1Min",
        "asof": "-",
        "start": opening.isoformat(),
        "end": (closing - pd.Timedelta(seconds=1)).isoformat(),
        "limit": "10000",
    }
    fingerprint = hashlib.sha256(
        json.dumps(params, sort_keys=True).encode()
    ).hexdigest()
    checkpoint = folder / "manifest.json"
    state = (
        json.loads(checkpoint.read_text())
        if checkpoint.exists()
        else {
            "query": params,
            "query_sha256": fingerprint,
            "membership_sha256": membership_hash,
            "pages": [],
            "next": None,
            "complete": False,
        }
    )
    if (
        state["query_sha256"] != fingerprint
        or state["membership_sha256"] != membership_hash
    ):
        raise ValueError(f"Panel definition changed for {date}")
    if state["complete"]:
        return date
    while True:
        token = state["next"]
        page = get("/v2/stocks/bars", params | ({"page_token": token} if token else {}))
        parts = [
            pd.DataFrame(rows).assign(symbol=symbol)
            for symbol, rows in (page["bars"] or {}).items()
            if rows
        ]
        bars = (
            pd.concat(parts, ignore_index=True)
            if parts
            else pd.DataFrame(columns=["t", "o", "h", "l", "c", "v", "symbol"])
        )
        dest = folder / f"{len(state['pages']):03}.parquet"
        bars.to_parquet(dest.with_suffix(".partial"), index=False)
        dest.with_suffix(".partial").replace(dest)
        state["pages"].append(
            {"file": dest.name, "sha256": digest(dest), "rows": len(bars)}
        )
        state["next"] = page.get("next_page_token")
        if token and state["next"] == token:
            raise ValueError("Provider repeated a page cursor")
        state["complete"] = not state["next"]
        write_json(checkpoint, state)
        if state["complete"]:
            return date


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2016-01-04")
    p.add_argument("--end", default="2026-11-27")
    p.add_argument("--workers", type=int, default=8)
    a = p.parse_args()
    members = Membership()
    grid = sessions(a.start, a.end)
    jobs = [
        (str(d.date()), r.open, r.close, members.names(str(d.date())), members.sha)
        for d, r in grid.iterrows()
    ]
    with ThreadPoolExecutor(a.workers) as pool:
        for i, day in enumerate(pool.map(fetch_day, jobs), 1):
            if i % 25 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)} sessions complete through {day}", flush=True)


if __name__ == "__main__":
    main()
