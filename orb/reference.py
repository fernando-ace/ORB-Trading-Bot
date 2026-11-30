"""Fetch and index official daily SIP bars and symbol lifecycle events."""

import argparse
import json
from pathlib import Path

import pandas as pd

from .alpaca import MarketData, collect
from .panel import Membership
from .storage import digest, write_json


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--end", default="2026-11-27")
    end = p.parse_args().end
    members = Membership()
    names = sorted(
        set.union(
            members.names("2016-01-04"),
            *(
                members.names(d)
                for d in members.dates
                if "2016" <= d <= min(end, "2026-08-18")
            ),
            {"SPY"},
        )
    )
    api = MarketData()
    catalog = {}
    extra = sorted(
        set.union(
            *(members.names(d) for d in members.dates if d <= end and d >= "2016")
        )
        - set(names)
    )
    for kind in ("daily", "actions", "benchmark"):
        if kind == "benchmark":
            manifests = collect(
                api, "daily", "sip", ["SPY"], "2015-12-01", end, adjustment="all"
            )
        else:
            manifests = collect(api, kind, "sip", names, "2015-12-01", end)
            if extra:
                manifests.extend(collect(api, kind, "sip", extra, "2015-12-01", end))
        frames = []
        for m in manifests:
            for page in json.loads(m.read_text())["pages"]:
                if page["rows"]:
                    frames.append(pd.read_parquet(m.parent / page["name"]))
        data = pd.concat(frames, ignore_index=True)
        output = Path(f"data/{kind}.parquet")
        data.to_parquet(output, index=False)
        catalog[kind] = {
            "file": str(output),
            "rows": len(data),
            "sha256": digest(output),
            "requests": {str(m): digest(m) for m in manifests},
        }
    write_json(Path("evidence/reference.json"), catalog)


if __name__ == "__main__":
    main()
