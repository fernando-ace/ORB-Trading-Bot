"""Read-only Alpaca stock data. Every checkpoint belongs to one exact query."""

import argparse
import hashlib
import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from dotenv import load_dotenv

from .storage import digest, sessions, write_json

ROOT = "https://data.alpaca.markets"
KINDS = {
    "minute": "bars",
    "daily": "bars",
    "quotes": "quotes",
    "trades": "trades",
    "actions": "corporate_actions",
}


class MarketData:
    def __init__(self) -> None:
        load_dotenv(Path(".env"), interpolate=False)
        key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise RuntimeError("Alpaca credentials unavailable")
        self.client = requests.Session()
        self.client.headers.update(
            {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
        )
        Path("data").mkdir(exist_ok=True)
        self.clock = sqlite3.connect("data/request_clock.sqlite3", timeout=30)
        with self.clock:
            self.clock.execute(
                "CREATE TABLE IF NOT EXISTS pacer(id PRIMARY KEY, next REAL)"
            )

    def pace(self) -> None:
        # One budget across independent downloads, their workers and retries.
        with self.clock:
            self.clock.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = self.clock.execute("SELECT next FROM pacer WHERE id=1").fetchone()
            scheduled = max(now, row[0]) if row else now
            self.clock.execute(
                "INSERT OR REPLACE INTO pacer VALUES(1,?)", (scheduled + 0.32,)
            )
        time.sleep(max(0, scheduled - time.time()))

    def get(self, path: str, params: dict) -> dict:
        for attempt in range(7):
            self.pace()
            try:
                r = self.client.get(
                    ROOT + path, params=params, timeout=(10, 90), allow_redirects=False
                )
                if r.status_code == 200:
                    return r.json()
            except (
                requests.Timeout,
                requests.ConnectionError,
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.JSONDecodeError,
            ):
                if attempt == 6:
                    raise RuntimeError("Market data transport unavailable") from None
                time.sleep(2**attempt)
                continue
            if r.status_code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"Market data HTTP {r.status_code}")
            retry_after = r.headers.get("Retry-After", "")
            time.sleep(
                max(2**attempt, int(retry_after) if retry_after.isdecimal() else 0)
            )
        raise RuntimeError("Market data retry limit reached")


def collect(
    api: MarketData,
    kind: str,
    feed: str,
    symbols: list[str],
    start: str,
    end: str,
    root: Path = Path("data/alpaca"),
    *,
    adjustment: str = "raw",
    batch_size: int = 50,
) -> list[Path]:
    if feed not in {"iex", "sip"} or kind not in KINDS or not symbols:
        raise ValueError("Specify a stock data type, explicit feed and symbols")
    field = KINDS[kind]
    names = sorted(set(symbols))
    outputs = []
    if not 1 <= batch_size <= 900:
        raise ValueError("Invalid symbol batch size")
    for i in range(0, len(names), batch_size):
        batch = names[i : i + batch_size]
        params = {"symbols": ",".join(batch), "start": start, "end": end}
        if kind == "actions":
            path = "/v1/corporate-actions"
            params["limit"] = "1000"
        else:
            path = "/v2/stocks/" + field
            params.update(feed=feed, limit="10000", asof="-")
            if field == "bars":
                params.update(
                    timeframe="1Min" if kind == "minute" else "1Day",
                    adjustment=adjustment,
                )
        request = {"path": path, "params": params.copy()}
        key = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()[
            :24
        ]
        folder = root / kind / key
        folder.mkdir(parents=True, exist_ok=True)
        manifest = folder / "manifest.json"
        if manifest.exists():
            state = json.loads(manifest.read_text())
            if state["request"] != request or any(
                digest(folder / p["name"]) != p["sha256"] for p in state["pages"]
            ):
                raise ValueError("Market data checkpoint failed integrity check")
        else:
            state = {"request": request, "pages": [], "complete": False, "next": None}
        seen = {p.get("cursor") for p in state["pages"]}
        while not state["complete"]:
            token = state["next"]
            if token in seen:
                raise ValueError("Repeated pagination cursor")
            seen.add(token)
            page = api.get(path, params | ({"page_token": token} if token else {}))
            groups = page[field] or {}
            index = "action_type" if kind == "actions" else "symbol"
            rows = [
                dict(row, **{index: group})
                for group, items in groups.items()
                for row in items
            ]
            dest = folder / f"{len(state['pages']):05d}.parquet"
            temp = dest.with_suffix(".partial")
            pd.DataFrame(rows).to_parquet(temp, index=False)
            temp.replace(dest)
            state["pages"].append(
                {
                    "name": dest.name,
                    "sha256": digest(dest),
                    "rows": len(rows),
                    "cursor": token,
                }
            )
            state.update(
                next=page.get("next_page_token"),
                complete=not page.get("next_page_token"),
            )
            write_json(manifest, state)
        outputs.append(manifest)
    return outputs


def probe(api: MarketData) -> dict:
    result: dict = {"checked_utc": datetime.now(UTC).isoformat(), "checks": {}}
    for feed in ("sip", "iex"):
        for label, path, params in (
            (
                "historical",
                "/v2/stocks/bars",
                {
                    "timeframe": "1Min",
                    "start": "2016-01-04T14:30:00Z",
                    "end": "2016-01-04T14:31:00Z",
                },
            ),
            ("latest_quote", "/v2/stocks/quotes/latest", {}),
        ):
            try:
                data = api.get(path, {"symbols": "SPY", "feed": feed} | params)
                observations = data.get("bars", data.get("quotes", {})) or {}
                result["checks"][f"{feed}_{label}"] = {
                    "returned_SPY": bool(observations.get("SPY"))
                }
            except RuntimeError as e:
                result["checks"][f"{feed}_{label}"] = {"error": str(e)}
    return result


def probe_recency(api: MarketData) -> dict:
    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    grid = sessions(today, today)
    if (
        grid.empty
        or not grid.iloc[0].open + timedelta(minutes=20) <= now < grid.iloc[0].close
    ):
        raise ValueError(
            "Run the recency probe at least 20 minutes into a regular session"
        )
    observations: dict[str, dict] = {}
    symbols = {"symbols": "SPY"}
    for feed in ("iex", "sip"):
        try:
            payload = api.get("/v2/stocks/quotes/latest", symbols | {"feed": feed})
            row = (payload.get("quotes") or {}).get("SPY")
            ts = datetime.fromisoformat(row["t"]) if row else None
            observations[feed] = {
                "returned_quote": bool(row),
                "observation_timestamp": row["t"] if row else None,
                "age_seconds": (datetime.now(UTC) - ts).total_seconds() if ts else None,
            }
        except RuntimeError as e:
            observations[feed] = {"error": str(e)}
    for label, age in (("older_than_15_minutes", 18), ("inside_15_minutes", 2)):
        end = (now - timedelta(minutes=age)).replace(second=0, microsecond=0)
        start = end - timedelta(minutes=1)
        bounds = {"start": start.isoformat(), "end": end.isoformat()}
        try:
            data = api.get(
                "/v2/stocks/bars",
                symbols | bounds | {"feed": "sip", "timeframe": "1Min"},
            )
            observations[label] = bounds | {
                "rows": len((data.get("bars") or {}).get("SPY", []))
            }
        except RuntimeError as e:
            observations[label] = bounds | {"error": str(e)}
    return {
        "checked_utc": now.isoformat(),
        "market_was_open": True,
        "checks": observations,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=["probe", "probe-recency", *KINDS])
    p.add_argument("--feed", choices=["sip", "iex"], default="sip")
    p.add_argument("--symbols")
    p.add_argument("--start")
    p.add_argument("--end")
    a = p.parse_args()
    api = MarketData()
    if a.kind == "probe":
        result = probe(api)
        write_json(Path("evidence/alpaca_access.json"), result)
        print(json.dumps(result))
    elif a.kind == "probe-recency":
        result = probe_recency(api)
        write_json(Path("evidence/alpaca_recency.json"), result)
        print(json.dumps(result))
    elif a.symbols and a.start and a.end:
        for manifest in collect(
            api, a.kind, a.feed, a.symbols.split(","), a.start, a.end
        ):
            print(manifest)
    else:
        p.error("Downloads require --symbols, --start and --end")


if __name__ == "__main__":
    main()
