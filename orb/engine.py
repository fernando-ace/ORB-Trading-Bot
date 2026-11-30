"""Minute-event stop-market simulator. Times are zero-based exchange minutes."""

from dataclasses import dataclass
from math import floor

import numpy as np

from .strategy import Strategy


class UnpricedPosition(RuntimeError):
    """A residual position prevents a defensible flat-at-close return."""


@dataclass(frozen=True)
class Entry:
    minute: int
    price: float
    trigger_minute: int
    trigger: float


@dataclass(frozen=True)
class Exit:
    minute: int
    qty: int
    price: float
    reason: str


@dataclass
class Trade:
    index: int
    symbol: str
    side: int
    qty: int
    wanted: int
    entry: Entry
    exits: list[Exit]
    stop: float
    ambiguous: bool
    spread_slip: float
    fees: float
    borrow: float

    @property
    def net(self) -> float:
        return (
            self.side * sum(e.qty * (e.price - self.entry.price) for e in self.exits)
            - self.fees
            - self.borrow
        )

    @property
    def turnover(self) -> float:
        return self.qty * self.entry.price + sum(e.price * e.qty for e in self.exits)


def adjusted(raw: float, side: int, cfg: Strategy) -> float:
    return raw * (1 + side * (cfg.half_spread_bp + cfg.slippage_bp) / 10000)


def capacity(bars: np.ndarray, minute: int, cfg: Strategy) -> int:
    current = bars[minute, 4]
    if not np.isfinite(current):
        return 0
    if cfg.participation < 1:
        prior = bars[minute - 1, 4] if minute else 0
        if not np.isfinite(prior):
            return 0
        current = min(current, prior)
    return floor(cfg.participation * current)


def find_entry(
    bars: np.ndarray, side: int, level: float, cfg: Strategy
) -> Entry | None:
    end = min(len(bars) - cfg.liquidation_minutes, cfg.deadline)
    if end <= cfg.window:
        return None
    segment = bars[cfg.window : end]
    if cfg.entry == "momentum":
        crossings = np.flatnonzero(np.isfinite(segment[:, 0]))
    else:
        crossings = np.flatnonzero(
            segment[:, 1] > level if side > 0 else segment[:, 2] < level
        )
    if not len(crossings):
        return None
    trigger_minute = cfg.window + int(crossings[0])
    first = trigger_minute + cfg.delay
    valid = np.flatnonzero(np.isfinite(bars[first:end, 0]))
    if not len(valid):
        return None
    minute = first + int(valid[0])
    raw = bars[minute, 0]
    if cfg.entry == "breakout" and minute == trigger_minute:
        raw = max(level, raw) if side > 0 else min(level, raw)
    return Entry(minute, adjusted(raw, side, cfg), trigger_minute, level)


def fill_exits(
    bars: np.ndarray,
    entry: Entry,
    qty: int,
    side: int,
    distance: float,
    cfg: Strategy,
    allow_carry: bool = False,
) -> tuple[list[Exit], bool]:
    stop = entry.price - side * distance
    breach = bars[:, 2] <= stop if side > 0 else bars[:, 1] >= stop
    ambiguous = (
        bool(breach[entry.minute])
        and entry.minute == entry.trigger_minute
        and cfg.entry == "breakout"
    )
    start = entry.minute + int(ambiguous and cfg.path == "favorable")
    hit = np.flatnonzero(breach[start:])
    close_at = len(bars) - cfg.liquidation_minutes
    stop_at = start + int(hit[0]) if len(hit) else len(bars)
    stopped = stop_at <= close_at
    first = min(stop_at, close_at)
    remaining = qty
    exits = []
    for minute in range(first, len(bars)):
        available = capacity(bars, minute, cfg) - (qty if minute == entry.minute else 0)
        amount = min(remaining, max(0, available))
        if not amount:
            continue
        raw = bars[minute, 0]
        if stopped:
            if minute == stop_at:
                raw = min(raw, stop) if side > 0 else max(raw, stop)
            reason = "stop"
            # An opening print before an intrabar entry cannot be a later gap.
            # The adverse ordering assumes the stop traded after the entry.
            if minute == entry.minute and ambiguous and cfg.path == "adverse":
                raw = stop
        elif cfg.liquidation_minutes == 1:
            raw = bars[minute, 3]
            reason = "closing_bar"
        else:
            reason = "scheduled_exit"
        exits.append(Exit(minute, amount, adjusted(raw, -side, cfg), reason))
        remaining -= amount
        if not remaining:
            return exits, ambiguous
    if allow_carry:
        return exits, ambiguous
    raise UnpricedPosition(f"{remaining} shares unresolved at close")


def size(
    slot: float, available: float, price: float, distance: float, cfg: Strategy
) -> int:
    if min(price, distance, available, slot) <= 0:
        return 0
    return max(
        0,
        min(
            floor(slot * cfg.risk / distance),
            floor(min(slot * cfg.leverage, available) / (price + cfg.commission)),
        ),
    )


def account_before(
    trades: list[Trade], cube: np.ndarray, minute: int, initial: float, cfg: Strategy
) -> tuple[float, int]:
    equity = initial
    gross = 0.0
    active = 0
    for t in trades:
        fills = [e for e in t.exits if e.minute < minute]
        qty = t.qty - sum(e.qty for e in fills)
        if not qty:
            equity += t.net
            continue
        previous = cube[t.index, t.entry.minute : minute, 3]
        prices = previous[np.isfinite(previous)]
        mark = float(prices[-1]) if len(prices) else t.entry.price
        equity += t.side * (
            sum(e.qty * (e.price - t.entry.price) for e in fills)
            + qty * (mark - t.entry.price)
        )
        # Reserve all assessed order charges for this still-open position using
        # only prices observed by this instant.
        equity -= cfg.commission * (t.qty + sum(e.qty for e in fills))
        sell_value = (
            t.qty * t.entry.price if t.side < 0 else sum(e.qty * e.price for e in fills)
        )
        sold = t.qty if t.side < 0 else sum(e.qty for e in fills)
        equity -= sell_value * cfg.sell_fee_bp / 10000 + sold * cfg.sell_fee_share
        gross += qty * mark
        active += 1
    return max(0.0, equity * cfg.leverage - gross), active


def simulate(
    cfg: Strategy,
    names: np.ndarray,
    cube: np.ndarray,
    selected: np.ndarray,
    sides: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    atr: np.ndarray,
    equity: float,
    allow_carry: bool = False,
) -> list[Trade]:
    if equity <= 0 or not len(selected):
        return []
    allocations = min(len(selected), cfg.positions)
    slot = equity / allocations
    pending = []
    for rank, i in enumerate(selected):
        side = int(sides[i])
        entry = find_entry(cube[i], side, high[i] if side > 0 else low[i], cfg)
        if entry:
            pending.append((entry.minute, rank, i, side, entry))
    trades: list[Trade] = []
    for minute, _, i, side, entry in sorted(pending):
        available, active = account_before(trades, cube, minute, equity, cfg)
        if active >= cfg.positions:
            continue
        distance = atr[i] * cfg.atr_multiple if cfg.stop == "atr" else high[i] - low[i]
        submission_price = (
            entry.trigger if cfg.entry == "breakout" else cube[i, cfg.window - 1, 3]
        )
        wanted = size(slot, slot * cfg.leverage, submission_price, distance, cfg)
        sell_cost = (
            cfg.sell_fee_share + entry.price * cfg.sell_fee_bp / 10000
            if side < 0
            else 0.0
        )
        bp_qty = floor(
            available / (entry.price + cfg.leverage * (cfg.commission + sell_cost))
        )
        qty = min(wanted, bp_qty, capacity(cube[i], minute, cfg))
        if not qty:
            continue
        try:
            exits, ambiguous = fill_exits(
                cube[i], entry, qty, side, distance, cfg, allow_carry
            )
        except UnpricedPosition as e:
            raise UnpricedPosition(f"{names[i]} minute {minute}: {e}") from e
        sell_value = (
            qty * entry.price if side < 0 else sum(x.qty * x.price for x in exits)
        )
        closed = sum(x.qty for x in exits)
        fees = (
            (qty + closed) * cfg.commission
            + sell_value * cfg.sell_fee_bp / 10000
            + (qty if side < 0 else closed) * cfg.sell_fee_share
        )
        borrow = qty * entry.price * cfg.borrow_apr / 360 if side < 0 else 0
        rate = (cfg.half_spread_bp + cfg.slippage_bp) / 10000
        spread = rate * (
            qty * entry.price / (1 + side * rate)
            + sum(x.qty * x.price for x in exits) / (1 - side * rate)
        )
        trades.append(
            Trade(
                i,
                str(names[i]),
                side,
                qty,
                wanted,
                entry,
                exits,
                entry.price - side * distance,
                ambiguous,
                spread,
                fees,
                borrow,
            )
        )
    return trades
