"""Independent reconstruction from the February 2, 2016 study pilot and raw SIP pages."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

DEFAULT_PILOT = Path("data/pilot")
DAY = "2016-02-02"
TAPE = Path("data/sip/2016")
SYMBOLS = ["D", "GS", "OXY"]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pages(path: Path) -> pd.DataFrame:
    manifest = json.loads(path.read_text())
    assert manifest["complete"]
    frames = []
    for page in manifest["pages"]:
        source = path.parent / page.get("file", page.get("name"))
        assert digest(source) == page["sha256"]
        frames.append(pd.read_parquet(source))
    return pd.concat(frames, ignore_index=True)


def audit(pilot: Path) -> dict:
    dates = sorted(p.name for p in pilot.iterdir() if p.is_dir() and p.name <= DAY)
    assert dates[-1] == DAY and len(dates) >= 15
    inputs = {}
    opening_volumes = []
    for d in dates[-15:]:
        m = TAPE / d / "manifest.json"
        inputs[d] = digest(m)
        frame = pages(m)
        selected = frame[frame.symbol.isin(SYMBOLS)].copy()
        selected["t"] = pd.to_datetime(selected.t, utc=True)
        selected = selected.sort_values("t")
        orbars = selected[selected.t.dt.strftime("%H:%M").between("14:30", "14:34")]
        assert orbars.groupby("symbol").size().eq(5).all()
        opening_volumes.append(orbars.groupby("symbol").v.sum())
    volumes = pd.concat(opening_volumes, axis=1)
    rv = volumes.iloc[:, -1] / volumes.iloc[:, :-1].mean(axis=1)
    dailies = pd.read_parquet("data/daily.parquet")
    dailies = dailies[dailies.symbol.isin(SYMBOLS)].copy()
    dailies["session"] = pd.to_datetime(dailies.t, utc=True).dt.strftime("%Y-%m-%d")
    history = dailies[dailies.session < DAY].sort_values("session")
    tape_paths = {}
    for kind, folder in (
        ("trades", "62983ccc23ee2a438dd54de9"),
        ("quotes", "9e8d746c9bbc649e330a0b35"),
    ):
        path = Path("data/alpaca") / kind / folder / "manifest.json"
        tape_paths[kind] = path
        inputs[kind] = digest(path)
    ticks = pages(tape_paths["trades"])
    quotes = pages(tape_paths["quotes"])
    for observations in (ticks, quotes):
        observations["t"] = pd.to_datetime(observations.t, utc=True, format="mixed")
    ledger = pd.read_parquet(pilot / DAY / "trades.parquet")
    previous = pd.read_parquet(pilot / dates[-2] / "daily.parquet")
    capital = previous.set_index("model").loc["academic", "equity"]
    today = pd.read_parquet(pilot / DAY / "daily.parquet").set_index("model")
    sleeve = capital / today.loc["academic", "selected"]
    examples = []
    for symbol in SYMBOLS:
        row = ledger[(ledger.model == "academic") & (ledger.symbol == symbol)].iloc[0]
        daybars = selected[selected.symbol == symbol].set_index("t").sort_index()
        first = orbars[orbars.symbol == symbol]
        side = int(np.sign(first.iloc[-1].c - first.iloc[0].o))
        level = first.h.max() if side == 1 else first.l.min()
        last15 = history[history.symbol == symbol].tail(15)
        assert len(last15) == 15
        tr = pd.concat(
            [
                last15.h - last15.l,
                (last15.h - last15.c.shift()).abs(),
                (last15.l - last15.c.shift()).abs(),
            ],
            axis=1,
        ).max(axis=1)
        atr = tr.tail(14).mean()
        adv = last15.v.tail(14).mean()
        after = daybars.loc[first.iloc[-1].t + pd.Timedelta(minutes=1) :]
        cross = after[after.h > level] if side == 1 else after[after.l < level]
        when = cross.index[0]
        entry = (
            max(level, cross.iloc[0].o) if side == 1 else min(level, cross.iloc[0].o)
        )
        stop = entry - side * 0.1 * atr
        after_entry = after.loc[when:]
        exits = (
            after_entry[after_entry.l <= stop]
            if side == 1
            else after_entry[after_entry.h >= stop]
        )
        if exits.empty:
            exit_when, price = after.index[-1], after.iloc[-1].c
        else:
            exit_when = exits.index[0]
            price = (
                min(stop, exits.iloc[0].o) if side == 1 else max(stop, exits.iloc[0].o)
            )
            if exit_when == when:
                price = stop
        qty = min(
            math.floor(sleeve * 0.01 / (0.1 * atr)),
            math.floor(4 * sleeve / (entry + 0.0035)),
        )
        pnl = side * qty * (price - entry) - 2 * qty * 0.0035
        details = json.loads(row.exit_fills)[0]
        minute = int((exit_when - pd.Timestamp(DAY + "T14:30Z")).total_seconds() // 60)
        assert (row.side, row.qty, details[1], details[2]) == (side, qty, minute, qty)
        np.testing.assert_allclose(
            [
                row.rvol,
                row.atr,
                row.adv,
                row.trigger,
                row.entry,
                row.stop,
                details[3],
                row.net,
            ],
            [rv[symbol], atr, adv, level, entry, stop, price, pnl],
            rtol=1e-10,
        )
        prints = ticks[(ticks.symbol == symbol) & (ticks.s >= 100)].sort_values("t")
        through = prints[prints.p > level] if side == 1 else prints[prints.p < level]
        px = through.iloc[0]
        nbbo = (
            quotes[(quotes.symbol == symbol) & (quotes.t < px.t)]
            .sort_values("t")
            .iloc[-1]
        )
        later = prints[prints.t > px.t]
        all_prints = ticks[ticks.symbol == symbol]
        crossed = (
            all_prints[all_prints.p > level]
            if side == 1
            else all_prints[all_prints.p < level]
        )
        since_first = all_prints[all_prints.t >= crossed.t.min()]
        touched_after = (later.p <= stop if side == 1 else later.p >= stop).any()
        examples.append(
            {
                "symbol": symbol,
                "side": side,
                "opening_volume": int(volumes.loc[symbol].iloc[-1]),
                "prior_mean_opening_volume": float(
                    volumes.loc[symbol].iloc[:-1].mean()
                ),
                "rvol": rv[symbol],
                "adv": adv,
                "atr": atr,
                "trigger": level,
                "entry": entry,
                "stop": stop,
                "qty": qty,
                "exit_utc": str(exit_when),
                "exit": price,
                "net": pnl,
                "first_100_share_cross_utc": str(px.t),
                "print": px.p,
                "print_conditions": list(px.c),
                "after_first_cross_max_price_inclusive": since_first.p.max(),
                "after_first_cross_min_price_inclusive": since_first.p.min(),
                "prior_quote_utc": str(nbbo.t),
                "bid": nbbo.bp,
                "ask": nbbo.ap,
                "100_share_stop_price_observed_after_cross_within_minute": bool(
                    touched_after
                ),
            }
        )
    gross = ledger[ledger.model == "academic"].net.sum()
    assert np.isclose(gross, today.loc["academic", "pnl"])
    return {
        "pilot_protocol_sha256": digest(pilot / "protocol.json"),
        "current_dated_ledger_sha256": digest(pilot / DAY / "trades.parquet"),
        "source_manifest_hashes": inputs,
        "daily_parquet_sha256": digest(Path("data/daily.parquet")),
        "opening_equity": capital,
        "academic_daily_pnl": gross,
        "examples": examples,
    }


def execution_diagnostics(pilot: Path) -> dict:
    db = duckdb.connect()
    pilot_dates = sorted(
        p.name for p in pilot.iterdir() if p.is_dir() and p.name <= DAY
    )
    tape_files = [str(p) for d in pilot_dates for p in (TAPE / d).glob("*.parquet")]
    fills = pd.concat(
        [pd.read_parquet(pilot / d / "trades.parquet") for d in pilot_dates],
        ignore_index=True,
    )
    broker = fills[fills.model == "broker"].copy()
    daily = pd.concat(
        [pd.read_parquet(pilot / d / "daily.parquet") for d in pilot_dates]
    )
    assert not daily.carried.any()
    configurations = json.loads((pilot / "protocol.json").read_text())["configs"]
    pnl_by_day = fills.groupby(["model", "date"]).net.sum()
    for model, group in daily.groupby("model"):
        series = group.sort_values("date").set_index("date")
        aggregate = pnl_by_day.get(model)
        expected = (
            aggregate.reindex(series.index).fillna(0.0)
            if aggregate is not None
            else pd.Series(0.0, index=series.index)
        )
        np.testing.assert_allclose(series.pnl, expected, atol=1e-8)
        np.testing.assert_allclose(
            series.equity, configurations[model]["cash"] + expected.cumsum()
        )
    legs = []
    for r in broker.itertuples():
        legs.append([r.date, r.symbol, int(r.entry_min), r.qty, r.entry / 1.0005, True])
        for d, m, q, px, _ in json.loads(r.exit_fills):
            legs.append([d, r.symbol, m, q, px / 0.9995, False])
    orders = pd.DataFrame(
        legs, columns=["day", "symbol", "minute", "qty", "raw", "entry_leg"]
    )
    db.register("orders", orders)
    evidence = db.execute(
        """
        with ohlcv as (
          select symbol, substr(t,1,10) as day,
                 date_diff('minute', cast(substr(t,1,10)||' 14:30:00' as timestamp),
                           cast(t as timestamp)) as minute, h,l,v
          from read_parquet(?)
        )
        select o.*,b.l,b.h, floor(least(b.v,p.v)*.01) as minute_cap,
               sum(qty) over (partition by o.day,o.symbol,o.minute) as used
        from orders o join ohlcv b using(day,symbol,minute)
        left join ohlcv p on p.day=o.day and p.symbol=o.symbol and p.minute=o.minute-1
        order by o.day,o.symbol,o.minute,o.entry_leg desc,o.qty,o.raw
    """,
        [tape_files],
    ).df()
    invalid = evidence[
        (evidence.raw < evidence.l - 1e-6) | (evidence.raw > evidence.h + 1e-6)
    ]
    over = evidence[evidence.used > evidence.minute_cap].drop_duplicates(
        ["day", "symbol", "minute"]
    )
    return {
        "pilot_days": len(pilot_dates),
        "accounting_model_sessions_checked": len(daily),
        "accounting_completed_trades_checked": len(fills),
        "broker_trades": len(broker),
        "broker_legs": len(evidence),
        "outside_range_entries": int(invalid.entry_leg.sum()),
        "outside_range_exits": int((~invalid.entry_leg).sum()),
        "overused_minutes": len(over),
        "outside_range_examples": invalid.head(3).to_dict("records"),
        "overused_examples": over.head(3).to_dict("records"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", type=Path, default=DEFAULT_PILOT)
    parser.add_argument("--out", type=Path, default=Path("evidence/audit_pilot.json"))
    args = parser.parse_args()
    output = audit(args.pilot)
    output["execution_diagnostics"] = execution_diagnostics(args.pilot)
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
