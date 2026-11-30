"""Build prior-month common-share cohorts from timestamped exchange archives."""

import csv
import io
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

from .storage import digest, write_json

HISTORY = "6b96d97a0fb7eca50e96c4f58db7746cccdd32fb"
REPO = "rreichel3/US-Stock-Symbols"
LEGACY = {
    "nyse": [
        (
            "2015-04-27",
            "datasets/nyse-other-listings",
            "16bde6663e241788780f0de2cd41f70ebe25e545",
            "data/other-listed.csv",
        )
    ],
    "nasdaq": [
        (
            "2015-01-10",
            "datasets/nasdaq-listings",
            "f533e2ad467c2728978554974c0ff41f86927a4e",
            "data/nasdaq-listed.csv",
        ),
        ("2018-08-22", "datasets/nasdaq-listings", "f9e4d34", "data/nasdaq-listed.csv"),
    ],
}
ROOT = Path("data/breadth")


def common(symbol: str, name: str) -> str | None:
    if not re.search(
        r"\b(common (?:stock|shares?|units of beneficial interest)|ordinary (?:shares?|stock)|shares? of beneficial interest)\b",
        name,
        re.IGNORECASE,
    ):
        return None
    if re.search(
        r"\b(preferred|preference|warrants?|units?|rights?|notes?|ETF|fund|depositary)\b",
        name,
        re.IGNORECASE,
    ):
        return None
    symbol = symbol.strip().replace("/", ".")
    return symbol if re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", symbol) else None


def download(item: tuple) -> tuple:
    date, repo, rev, path, venue = item
    url = f"https://raw.githubusercontent.com/{repo}/{rev}/{path}"
    local = ROOT / "directories" / rev / Path(path).name
    if not local.exists():
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        local.parent.mkdir(parents=True, exist_ok=True)
        temp = local.with_suffix(".partial")
        temp.write_bytes(r.content)
        temp.replace(local)
    text = local.read_text(encoding="utf-8-sig")
    if path.endswith(".csv"):
        rows = [
            (r.get("Symbol") or r.get("ACT Symbol"), r["Security Name"])
            for r in csv.DictReader(io.StringIO(text))
            if r.get("Test Issue", "N") == "N"
            and r.get("ETF", "N") == "N"
            and (venue == "nasdaq" or r.get("Exchange") == "N")
        ]
    else:
        rows = [(r["symbol"], r["name"]) for r in json.loads(text)]
    names = sorted({s for sym, n in rows if sym and n and (s := common(sym, n))})
    if len(names) < 450:
        raise ValueError(f"Unexpectedly small directory at {url}")
    return item, {
        "date": date,
        "url": url,
        "sha256": digest(local),
        "count": len(names),
        "names": names,
    }


def main() -> None:
    repo = Path("data/listing-history.git")
    if not repo.exists():
        subprocess.run(
            [
                "git",
                "clone",
                "--bare",
                "--filter=tree:0",
                "--single-branch",
                f"https://github.com/{REPO}.git",
                str(repo),
            ],
            check=True,
        )
    history = subprocess.check_output(
        ["git", "-C", str(repo), "log", "--format=%ct %H", HISTORY], text=True
    )
    revs = sorted(
        (pd.Timestamp(int(t), unit="s", tz="UTC"), r)
        for t, r in (v.split() for v in history.splitlines())
    )
    plan = {}
    for month in pd.date_range("2016-01-01", "2026-11-01", freq="MS", tz="UTC"):
        versions = [x for x in revs if x[0] < month]
        frame = {}
        for venue, old in LEGACY.items():
            if versions:
                ts, rev = versions[-1]
                frame[venue] = (
                    ts.date().isoformat(),
                    REPO,
                    rev,
                    f"{venue}/{venue}_full_tickers.json",
                    venue,
                )
            else:
                frame[venue] = (
                    *[x for x in old if x[0] < month.date().isoformat()][-1],
                    venue,
                )
        plan[month.strftime("%Y-%m")] = frame
    items = sorted({item for mapping in plan.values() for item in mapping.values()})
    with ThreadPoolExecutor(5) as pool:
        sources = dict(pool.map(download, items))
    index = {
        k: {v: sources[item]["url"] for v, item in d.items()} for k, d in plan.items()
    }
    archive = {s["url"]: s for s in sources.values()}
    write_json(ROOT / "rosters.json", {"months": index, "sources": archive})
    write_json(
        Path("evidence/breadth_directories.json"),
        {
            "history_revision": HISTORY,
            "roster_sha256": digest(ROOT / "rosters.json"),
            "months": index,
            "sources": {
                url: {k: v for k, v in s.items() if k != "names"}
                for url, s in archive.items()
            },
        },
    )
    print(f"{len(index)} monthly rosters, {len(archive)} source files")


if __name__ == "__main__":
    main()
