"""Cross-check archived directory coverage with dated FINRA activity and issuer listings."""

import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from .breadth import rosters
from .storage import digest, sessions, write_json

SAMPLE_ROOT = Path("data/finra")
URL = "https://cdn.finra.org/equity/regsho/daily/CNMSshvol{date}.txt"
LISTINGS = {
    "SNAP": (
        "2017-03-02",
        "2017-12-29",
        "https://www.sec.gov/Archives/edgar/data/1564408/000156459018002721/snap-10k_20171231.htm",
    ),
    "ROKU": (
        "2017-09-28",
        "2017-12-29",
        "https://www.sec.gov/Archives/edgar/data/1428439/000156459018004134/roku-10k_20171231.htm",
    ),
    "SPOT": (
        "2018-04-03",
        "2018-12-31",
        "https://www.sec.gov/Archives/edgar/data/1639920/000156459019002688/ck0001639920-20f_20181231.htm",
    ),
    "PINS": (
        "2019-04-18",
        "2019-12-31",
        "https://www.sec.gov/Archives/edgar/data/1506293/000150629322000016/pins-20211231.htm",
    ),
}


def sample(day: str) -> tuple[dict, dict[str, float]]:
    date = day.replace("-", "")
    url = URL.format(date=date)
    path = SAMPLE_ROOT / f"{date}.txt"
    if not path.exists():
        response = requests.get(url, timeout=35)
        if response.status_code in (403, 404):
            return {"date": day, "url": url, "http": response.status_code}, {}
        response.raise_for_status()
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(response.content)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    records = list(csv.DictReader(lines[:-1], delimiter="|"))
    if int(lines[-1]) != len(records) or not all(r["Date"] == date for r in records):
        raise ValueError(f"FINRA file fails date or footer check on {day}")
    volume = {
        r["Symbol"]: float(r["TotalVolume"])
        for r in records
        if float(r["TotalVolume"]) > 0
    }
    if len(volume) != len(records):
        raise ValueError(
            f"FINRA symbols disagree with expected positive-vol rows on {day}"
        )
    return {"date": day, "url": url, "http": 200, "source_sha256": digest(path)}, volume


def main() -> None:
    monthly = rosters()
    days = sessions("2016-01-04", "2026-11-27").index.strftime("%Y-%m-%d")
    dates = sorted(
        {
            d
            for year in range(2016, 2027)
            for d in (
                next(x for x in days if x.startswith(str(year))),
                next(x for x in reversed(days) if x.startswith(str(year))),
            )
        }
        | {row[1] for row in LISTINGS.values()}
    )
    with ThreadPoolExecutor(5) as pool:
        data = dict(zip(dates, pool.map(sample, dates), strict=True))
    summary = []
    for day, (meta, activity) in data.items():
        roster = monthly[day[:7]]
        eligible = {sym for sym, value in activity.items() if value >= 1_000_000}
        summary.append(
            meta
            | {
                "roster_symbols": len(roster),
                "finra_observed_symbols": len(activity) if activity else None,
                "roster_symbols_observed_on_finra": len(roster & activity.keys())
                if activity
                else None,
                "finra_million_share_symbols": len(eligible) if activity else None,
                "finra_million_share_symbols_outside_directory": len(eligible - roster)
                if activity
                else None,
            }
        )
    verified = {
        sym: {
            "first_trade": start,
            "check_date": date,
            "issuer_filing": url,
            "in_sample_directory": sym in monthly[date[:7]],
            "finra_off_exchange_volume": data[date][1].get(sym),
        }
        for sym, (start, date, url) in LISTINGS.items()
    }
    write_json(
        Path("evidence/directory_audit.json"),
        {
            "directory_sha256": digest(Path("evidence/breadth_directories.json")),
            "code_sha256": digest(Path(__file__)),
            "samples": summary,
            "documented_listings": verified,
        },
    )


if __name__ == "__main__":
    main()
