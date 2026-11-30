"""Validated parameters, lagged reference features and the completed opening signal."""

from datetime import date
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from .storage import sessions


class Strategy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    window: int = Field(5, ge=1, le=60)
    lookback: int = Field(14, ge=2)
    price_floor: float = Field(5, ge=0)
    adv_floor: int = Field(1_000_000, ge=0)
    atr_floor: float = Field(0.50, ge=0)
    rvol_floor: float = Field(1, ge=0)
    picks: int = Field(20, ge=1)
    positions: int = Field(20, ge=1)
    universe: int = Field(10000, ge=1)
    cash: float = Field(25000, gt=0)
    leverage: float = Field(4, gt=0)
    risk: float = Field(0.01, gt=0, le=1)
    atr_multiple: float = Field(0.10, gt=0)
    stop: Literal["atr", "range"] = "atr"
    selection: Literal["rank", "random", "all"] = "rank"
    entry: Literal["breakout", "momentum"] = "breakout"
    deadline: int = Field(390, gt=0)
    short: Literal["assumed", "long_only", "verified"] = "assumed"
    half_spread_bp: float = Field(0, ge=0, lt=1000)
    slippage_bp: float = Field(0, ge=0, lt=1000)
    commission: float = Field(0.0035, ge=0)
    sell_fee_bp: float = Field(0, ge=0)
    sell_fee_share: float = Field(0, ge=0)
    borrow_apr: float = Field(0, ge=0)
    participation: float = Field(1, gt=0, le=1)
    delay: int = Field(0, ge=0, le=30)
    liquidation_minutes: int = Field(1, ge=1, le=30)
    path: Literal["adverse", "favorable"] = "adverse"
    seed: int = 4729284

    def vary(self, **kwargs) -> "Strategy":
        return Strategy.model_validate(self.model_dump() | kwargs)


def reference(
    start: str, end: str, lookback: int, root: Path = Path("data")
) -> pd.DataFrame:
    daily = pd.read_parquet(root / "daily.parquet")
    daily["date"] = (
        pd.to_datetime(daily.t, utc=True).dt.tz_localize(None).dt.normalize()
    )
    if daily.duplicated(["date", "symbol"]).any():
        raise ValueError("Duplicate daily observation")
    fields = ["o", "h", "l", "c", "v"]
    valid = (
        np.isfinite(daily[fields]).all(axis=1)
        & (daily.v > 0)
        & (daily.n > 0)
        & (daily.l > 0)
        & (daily.h >= daily[["o", "c"]].max(axis=1))
        & (daily.l <= daily[["o", "c"]].min(axis=1))
    )
    daily = daily.loc[valid]
    actions = pd.read_parquet(root / "actions.parquet")
    grid = sessions(start, end).index
    subset = actions[
        ~actions.action_type.isin(["cash_dividends", "capital_gains_distributions"])
    ]
    tables = []
    for symbol, group in daily.groupby("symbol", sort=False):
        bars = group.set_index("date").reindex(grid)
        prev = bars.c.shift(1)
        tr = pd.concat(
            [bars.h - bars.l, (bars.h - prev).abs(), (bars.l - prev).abs()], axis=1
        ).max(axis=1)
        tr = tr.where(prev.notna() & bars.h.notna() & bars.l.notna())
        relevant = pd.Series(False, index=grid)
        for field in (
            "symbol",
            "old_symbol",
            "new_symbol",
            "initiating_symbol",
            "target_symbol",
            "source_symbol",
            "acquiree_symbol",
            "acquirer_symbol",
            "alternate_symbol",
        ):
            if field not in subset:
                continue
            changes = subset[subset[field].eq(symbol)]
            if len(changes):
                dates = changes.get(
                    "ex_date", pd.Series(index=changes.index, dtype=object)
                )
                if "effective_date" in changes:
                    dates = dates.fillna(changes.effective_date)
                dates = dates.fillna(changes.process_date)
                for d in pd.to_datetime(dates.dropna()).unique():
                    k = int(grid.searchsorted(d))
                    relevant.iloc[k : k + lookback + 1] = True
        frame = pd.DataFrame(
            {
                "symbol": symbol,
                "adv": bars.v.shift().rolling(lookback).mean(),
                "atr": tr.shift().rolling(lookback).mean(),
                "action": relevant,
                "close": bars.c,
                "prev_close": prev,
            },
            index=grid,
        )
        tables.append(frame)
    return (
        pd.concat(tables)
        .rename_axis("date")
        .reset_index()
        .set_index(["date", "symbol"])
        .sort_index()
    )


def opening(cube: np.ndarray, width: int) -> tuple[np.ndarray, ...]:
    sample = cube[:, :width]
    op = sample[:, 0, 0]
    high = np.max(sample[:, :, 1], axis=1)
    low = np.min(sample[:, :, 2], axis=1)
    close = sample[:, -1, 3]
    volume = np.sum(sample[:, :, 4], axis=1)
    return op, high, low, close, volume


def candidates(
    cfg: Strategy,
    day: str,
    names: np.ndarray,
    features: pd.DataFrame,
    signal: tuple,
    mean_vol: np.ndarray,
    available_shorts: set[str],
) -> tuple:
    op, hi, lo, close, vol = signal
    side = np.sign(close - op)
    with np.errstate(invalid="ignore", divide="ignore"):
        rv = vol / mean_vol
    adv = features.adv.to_numpy()
    atr = features.atr.to_numpy()
    base = (
        (names != "SPY")
        & (op > cfg.price_floor)
        & (adv >= cfg.adv_floor)
        & (atr > cfg.atr_floor)
        & ~features.action.fillna(True).to_numpy(dtype=bool)
        & np.isfinite(hi + lo + side)
        & (side != 0)
    )
    if cfg.short != "assumed":
        base &= (side > 0) | np.isin(
            names, sorted(available_shorts) if cfg.short == "verified" else []
        )
    by_adv = np.flatnonzero((names != "SPY") & np.isfinite(adv))
    universe = by_adv[np.lexsort((names[by_adv], -adv[by_adv]))[: cfg.universe]]
    idx = universe[base[universe]]
    eligible = (
        idx
        if cfg.rvol_floor == 0
        else idx[np.isfinite(rv[idx]) & (rv[idx] >= cfg.rvol_floor)]
    )
    count = min(len(eligible), cfg.picks)
    if cfg.selection == "random":
        rng = np.random.default_rng(cfg.seed + date.fromisoformat(day).toordinal())
        selected = rng.choice(idx, size=count, replace=False)
    elif cfg.selection == "all":
        selected = eligible
    else:
        selected = eligible[np.lexsort((names[eligible], -rv[eligible]))[:count]]
    return selected, side, rv
