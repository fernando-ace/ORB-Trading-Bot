"""Portfolio statistics and paired, dependence-aware inference on daily returns."""

import numpy as np
import pandas as pd

SEED = 4729284


def drawdown(r: np.ndarray) -> tuple[np.ndarray, int]:
    path = np.r_[1.0, np.cumprod(1 + r)]
    dd = (path / np.maximum.accumulate(path) - 1)[1:]
    lengths = np.arange(1, len(dd) + 1)
    duration = lengths - np.maximum.accumulate(np.where(dd >= 0, lengths, 0))
    return dd, int(duration.max(initial=0))


def resamples(
    r: np.ndarray, simulations: int = 2000, block: int = 5
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(SEED)
    n = len(r)
    means, terminal, depth = np.empty((3, simulations))
    for j in range(simulations):
        starts = rng.integers(0, n, size=(n + block - 1) // block)
        sample = r[((starts[:, None] + np.arange(block)) % n).ravel()[:n]]
        means[j] = np.mean(sample)
        # Once a sampled path exhausts its capital, later draws cannot restart it.
        loss = np.flatnonzero(sample <= -1)
        live = sample[: loss[0] + 1] if len(loss) else sample
        terminal[j] = np.prod(1 + live) - 1
        depth[j] = drawdown(live)[0].min()
    return means, terminal, depth


def ratio(num: float, den: float) -> float | None:
    return float(num / den) if np.isfinite(den) and den > 0 else None


def performance(daily: pd.DataFrame, trades: pd.DataFrame) -> dict:
    r = daily["return"].to_numpy()
    n = len(r)
    dd, duration = drawdown(r)
    total = np.prod(1 + r) - 1
    cagr = (1 + total) ** (252 / n) - 1 if total >= -1 else None
    pnl = trades.net
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    trn = trades.turnover.sum()
    mean, terminal, depth = resamples(r)
    bench = daily[["return", "spy"]].dropna()
    profits = trades.groupby("symbol").net.sum().sort_values(ascending=False)
    dayprofits = daily.pnl.sort_values(ascending=False)
    costs = trades[["fees", "spread_slip", "borrow"]].sum()
    return {
        "sessions": n,
        "first": str(daily.date.iloc[0])[:10],
        "last": str(daily.date.iloc[-1])[:10],
        "total_return": float(total),
        "cagr_252": float(cagr) if cagr is not None else None,
        "annual_vol": float(r.std(ddof=1) * np.sqrt(252)) if n > 1 else None,
        "sharpe": ratio(np.sqrt(252) * r.mean(), r.std(ddof=1)) if n > 1 else None,
        "sortino": ratio(
            np.sqrt(252) * r.mean(), np.sqrt(np.mean(np.minimum(r, 0) ** 2))
        ),
        "calmar": ratio(cagr, -dd.min()) if cagr is not None else None,
        "max_drawdown": float(dd.min()),
        "drawdown_sessions": duration,
        "trades": len(pnl),
        "win_rate": ratio(len(wins), len(pnl)),
        "profit_factor": ratio(wins.sum(), -losses.sum()),
        "mean_win": float(wins.mean()) if len(wins) else None,
        "mean_loss": float(losses.mean()) if len(losses) else None,
        "expectancy": float(pnl.mean()) if len(pnl) else None,
        "long_pnl": float(pnl[trades.side == 1].sum()),
        "short_pnl": float(pnl[trades.side == -1].sum()),
        "long_trades": int((trades.side == 1).sum()),
        "ambiguous_trades": int(trades.ambiguous.sum()),
        "partially_filled_entries": int((trades.qty < trades.wanted).sum()),
        "fees": float(costs.fees),
        "borrow": float(costs.borrow),
        "spread_slippage": float(costs.spread_slip),
        "turnover": float(trn),
        "pnl": float(daily.pnl.sum()),
        "break_even_additional_bp_side": ratio(10000 * daily.pnl.sum(), trn),
        "break_even_all_in_bp_side": ratio(
            10000 * (daily.pnl.sum() + costs.sum()), trn
        ),
        "gross_exposure_time_mean": float(daily.exposure.mean())
        if daily.exposure.notna().any()
        else None,
        "peak_gross": float(daily.peak_gross.max())
        if daily.peak_gross.notna().any()
        else None,
        "carry_session_count": int((daily.carried > 0).sum()),
        "beta": ratio(bench["return"].cov(bench.spy), bench.spy.var())
        if len(bench) > 1
        else None,
        "positive_symbol_profit_top5_share": ratio(
            profits[profits > 0].head(5).sum(), profits[profits > 0].sum()
        ),
        "positive_day_profit_top5_share": ratio(
            dayprofits[dayprofits > 0].head(5).sum(), dayprofits[dayprofits > 0].sum()
        ),
        "mean_daily_95ci": np.quantile(mean, [0.025, 0.975]).tolist(),
        "mc_terminal_return_5_50_95": np.quantile(
            terminal, [0.05, 0.50, 0.95]
        ).tolist(),
        "mc_drawdown_5_50_95": np.quantile(depth, [0.05, 0.50, 0.95]).tolist(),
        "mc_loss_frequency": float(np.mean(terminal < 0)),
    }


def paired_tests(returns: pd.DataFrame) -> dict:
    pvalues = {}
    for key in sorted(set(returns) - {"academic"}):
        diff = (returns[key] - returns.academic).dropna().to_numpy()
        if not len(diff):
            continue
        empirical = resamples(diff - diff.mean())[0]
        pvalues[key] = (1 + float((empirical >= diff.mean()).sum())) / (
            1 + len(empirical)
        )
    orders = sorted(pvalues, key=lambda name: pvalues[name])
    bound = 0.0
    adjusted = {}
    for i, name in enumerate(orders):
        bound = max(bound, min(1.0, (len(orders) - i) * pvalues[name]))
        adjusted[name] = {"p_one_sided": pvalues[name], "holm_p": bound}
    return adjusted
