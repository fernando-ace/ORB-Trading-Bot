"""Offline Plotly research report from verified ledgers."""

import argparse
import hashlib
import html
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import pyarrow.parquet as pq
from plotly.offline import get_plotlyjs

from .statistics import drawdown, paired_tests, performance
from .storage import digest, sessions, write_json

COLORS = {
    "academic": "#006d77",
    "broker": "#c04e22",
    "SPY": "#364668",
    "unfiltered": "#78528a",
    "randomized": "#a07627",
    "momentum": "#387b49",
}


def read_run(path: Path, through: str | None = None) -> tuple:
    protocol = json.loads((path / "protocol.json").read_text())
    if through is None:
        result = json.loads((path / "result.json").read_text())
        if (
            digest(path / "protocol.json") != result["protocol_sha256"]
            or digest(path / "dataset.json") != result["dataset_sha256"]
        ):
            raise ValueError("Run provenance mismatch")
        shards = sorted(path.glob("*/complete.json"))
    else:
        if not protocol["start"] <= through <= protocol["end"]:
            raise ValueError("Checkpoint cutoff outside registered interval")
        dates = sessions(protocol["start"], through).index
        shards = [path / d.date().isoformat() / "complete.json" for d in dates]
    root = hashlib.sha256(
        json.dumps({p.parent.name: digest(p) for p in shards}, sort_keys=True).encode()
    ).hexdigest()
    if through is not None:
        source_hashes = {}
        from .panel import ROOT

        for shard in shards:
            day = shard.parent.name
            sha = digest(ROOT / day[:4] / day / "manifest.json")
            if sha != json.loads(shard.read_text())["manifest"]:
                raise ValueError(f"Minute source changed on {day}")
            source_hashes[day] = sha
        result = {
            "protocol_sha256": digest(path / "protocol.json"),
            "dataset_sha256": hashlib.sha256(
                json.dumps(source_hashes, sort_keys=True).encode()
            ).hexdigest(),
            "ledger_root": root,
            "sessions": len(shards),
            "residual": json.loads(shards[-1].read_text())["carry"],
            "checkpoint_through": through,
        }
    if root != result["ledger_root"] or len(shards) != result["sessions"]:
        raise ValueError("Incomplete result ledger")
    files: dict[str, list[str]] = {"daily": [], "trades": []}
    for p in shards:
        state = json.loads(p.read_text())
        for k, paths in files.items():
            f = p.parent / (k + ".parquet")
            if digest(f) != state["outputs"][f.name]:
                raise ValueError(f"Ledger digest mismatch {f}")
            if pq.ParquetFile(f).metadata.num_columns:
                paths.append(str(f))
    with duckdb.connect(config={"threads": 4, "memory_limit": "1GB"}) as conn:
        daily = conn.read_parquet(files["daily"], union_by_name=True).df()
        trades = conn.read_parquet(files["trades"], union_by_name=True).df()
    return daily.sort_values(["model", "date"]), trades, protocol, result


def compounded(x: pd.Series) -> float:
    return float(np.prod(1 + x) - 1)


def analysis(
    daily: pd.DataFrame, trades: pd.DataFrame, protocol: dict, result: dict
) -> dict:
    rows = {
        m: performance(g, trades[trades.model == m]) for m, g in daily.groupby("model")
    }
    matrix = daily.pivot(index="date", columns="model", values="return").sort_index()
    data = daily[daily.model == "academic"].copy()
    data["year"] = data.date.str[:4]
    folds = {}
    for year, g in data.groupby("year"):
        training = data[data.year < year]
        if len(training) < 500:
            continue
        boundary = training.spy_lag_vol.median()
        folds[str(year)] = {
            "prior_sessions": len(training),
            "forward_sessions": len(g),
            "vol_split": float(boundary),
            "forward_return": compounded(g["return"]),
            "forward_spy": compounded(g.spy),
            "vol_regimes": {
                str(k): {"sessions": len(v), "mean": float(v["return"].mean())}
                for k, v in g.groupby(g.spy_lag_vol > boundary)
            },
        }
    regimes = {}
    classified = data.dropna(subset=["spy_lag_vol", "spy_lag_trend"])
    for key, group in classified.groupby(
        [
            np.where(classified.spy_lag_vol > 0.2, "vol>20%", "vol<=20%"),
            np.where(classified.spy_lag_trend > 0, "rising", "falling"),
        ]
    ):
        regimes[" / ".join(key)] = {
            "sessions": len(group),
            "mean_daily": float(group["return"].mean()),
        }
    return {
        "protocol_sha256": result["protocol_sha256"],
        "ledger_root": result["ledger_root"],
        "dataset_sha256": result["dataset_sha256"],
        "checkpoint_through": result.get("checkpoint_through"),
        "residual_positions": result["residual"],
        "models": rows,
        "walk_forward": folds,
        "regimes": regimes,
        "paired_improvements": paired_tests(matrix) if len(matrix.columns) > 2 else {},
        "annual_returns": {
            str(y): {str(k): compounded(v) for k, v in g.items()}
            for y, g in matrix.groupby(matrix.index.str[:4])
        },
        "monthly_returns": {
            str(y): {str(k): compounded(v) for k, v in g.items()}
            for y, g in matrix.groupby(matrix.index.str[:7])
        },
        "benchmark_total_return": compounded(data.spy),
        "mean_capital_utilization": {
            m: (stats["gross_exposure_time_mean"] or 0)
            / protocol["configs"][m]["leverage"]
            for m, stats in rows.items()
        },
    }


def fig_html(fig: go.Figure, title: str, ylabel: str = "") -> str:
    fig.update_layout(
        title=title,
        template="plotly_white",
        height=360,
        margin={"l": 54, "r": 22, "t": 58, "b": 45},
        yaxis_title=ylabel,
        font={"family": "Arial", "size": 12},
        legend={"orientation": "h", "y": -0.18},
    )
    return pio.to_html(
        fig,
        full_html=False,
        include_plotlyjs=False,
        config={"responsive": True, "displaylogo": False},
    )


def curves(frame: pd.DataFrame, title: str, underwater: bool = False) -> str:
    fig = go.Figure()
    for name, s in frame.items():
        vals = drawdown(s.to_numpy())[0] if underwater else (1 + s).cumprod() - 1
        fig.add_scatter(
            x=frame.index,
            y=vals * 100,
            name=name,
            mode="lines",
            line={"color": COLORS.get(str(name))},
        )
    return fig_html(fig, title, "Percent")


def plots(daily: pd.DataFrame, trades: pd.DataFrame, stats: dict) -> list[str]:
    d = daily.pivot(index="date", columns="model", values="return").sort_index()
    selected = [m for m in COLORS if m in d]
    comp = d[selected].copy()
    comp["SPY"] = daily[daily.model == "academic"].set_index("date").spy
    blocks = [
        curves(comp, "Cumulative net return"),
        curves(comp, "Drawdown from peak", True),
    ]
    heat = (
        pd.Series({k: v["academic"] for k, v in stats["monthly_returns"].items()})
        .rename("return")
        .to_frame()
    )
    heat["year"], heat["month"] = heat.index.str[:4], heat.index.str[5:]
    table = heat.pivot(index="year", columns="month", values="return")
    fig = go.Figure(
        go.Heatmap(
            z=table.to_numpy() * 100,
            x=table.columns,
            y=table.index,
            zmid=0,
            colorscale="RdBu",
        )
    )
    blocks.append(fig_html(fig, "Academic monthly net returns (%)"))
    t = trades[trades.model == "academic"]
    hist, edges = np.histogram(t.net, bins=65)
    blocks.append(
        fig_html(
            go.Figure(
                go.Bar(
                    x=(edges[:-1] + edges[1:]) / 2,
                    y=hist,
                    marker_color=COLORS["academic"],
                )
            ),
            "Net P&L per completed trade (USD)",
            "Trades",
        )
    )
    annual = pd.DataFrame(stats["annual_returns"]).T
    if "window_10" in annual:
        levels = [
            "academic",
            "window_10",
            "window_15",
            "window_30",
            "rvol_floor_0",
            "rvol_floor_1.5",
            "rvol_floor_2",
        ]
        fig = go.Figure(
            go.Heatmap(
                z=annual[levels].T.to_numpy() * 100,
                x=annual.index,
                y=levels,
                zmid=0,
                colorscale="RdBu",
            )
        )
        blocks.append(fig_html(fig, "Parameter sensitivity by year (%)"))
        costs = [0, 2, 5, 10]
        ret = [
            stats["models"][k]["total_return"] * 100
            for k in ["academic", "slippage_bp_2", "slippage_bp_5", "slippage_bp_10"]
        ]
        blocks.append(
            fig_html(
                go.Figure(go.Scatter(x=costs, y=ret, mode="lines+markers")),
                "Net return by added basis points per side",
                "Percent",
            )
        )
    core = pd.DataFrame({m: stats["models"][m] for m in ("academic", "broker")})
    fig = go.Figure()
    for model in core:
        v = core[model]
        fig.add_bar(
            name=model,
            x=[
                "Long net P&L",
                "Short net P&L",
                "Fees",
                "Spread and slippage",
                "Borrow",
            ],
            y=[v.long_pnl, v.short_pnl, v.fees, v.spread_slippage, v.borrow],
        )
    blocks.append(fig_html(fig, "Trade attribution and modeled costs", "USD"))
    fig = go.Figure()
    for model in core:
        vals = np.asarray(core[model]["mc_drawdown_5_50_95"]) * 100
        fig.add_scatter(
            x=["5th percentile", "Median", "95th percentile"], y=vals, name=model
        )
    blocks.append(
        fig_html(fig, "Maximum drawdown in 2,000 block-resampled paths", "Percent")
    )
    if stats["regimes"]:
        regimes = pd.DataFrame(stats["regimes"]).T
        fig = go.Figure(
            go.Bar(
                x=regimes.index,
                y=regimes.mean_daily * 10000,
                text=regimes.sessions.astype(int).astype(str) + " days",
            )
        )
        blocks.append(
            fig_html(fig, "Academic return by prior market regime", "Mean daily bp")
        )
    return blocks


def build(
    study: Path,
    holdout: Path | None,
    output: Path,
    metrics: Path,
    through: str | None = None,
    selected_holdout: Path | None = None,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    sections = []
    analyses = {}
    for label, path in [("Study", study), ("Holdout", holdout)]:
        if path is None:
            continue
        daily, trades, proto, res = read_run(
            path, through if label == "Study" else None
        )
        stats = analysis(daily, trades, proto, res)
        analyses[label] = stats
        lead = stats["models"]["academic"]
        is_full = (label == "Study" and lead["sessions"] == 2012) or (
            label == "Holdout" and lead["last"] == "2026-11-27"
        )
        scope = "SIP dated constituent panel" if is_full else "SIP partial window"
        summary = pd.DataFrame(stats["models"]).T[
            [
                "total_return",
                "cagr_252",
                "sharpe",
                "max_drawdown",
                "trades",
                "break_even_additional_bp_side",
            ]
        ]
        sections.append(
            f"<h2>{label} · {scope}</h2><p>{lead['first']} through {lead['last']} · {lead['sessions']:,} sessions. "
            f"SPY includes distributions. Gross exposure is measured at entry cost. "
            f"Portfolio ledgers use {html.escape(res['ledger_root'][:16])}.</p>"
            + "<div class='charts'>"
            + "".join(plots(daily, trades, stats))
            + "</div>"
            + "<details><summary>Scenario statistics · returns in decimal units</summary>"
            + summary.to_html(float_format=lambda v: f"{v:,.4f}", border=0)
            + "</details><details><summary>Risk, exposure and execution metrics</summary>"
            + pd.DataFrame(
                {m: stats["models"][m] for m in ("academic", "broker")}
            ).to_html(border=0)
            + "</details><details><summary>Annual forward validation and paired tests</summary>"
            + pd.DataFrame(stats["walk_forward"]).T.to_html(border=0)
            + pd.DataFrame(stats["paired_improvements"]).T.to_html(border=0)
            + "</details>"
        )
    if selected_holdout:
        receipt = json.loads(selected_holdout.read_text())
        tables = {}
        for name, sha in receipt["files"].items():
            path = Path(name)
            if digest(path) != sha:
                raise ValueError("Selected-path ledger digest mismatch")
            tables[path.name] = path
        frame = pd.read_parquet(tables["daily.parquet"])
        trades = pd.read_parquet(tables["trades.parquet"])
        matrix = frame.pivot(
            index="date", columns="model", values="return"
        ).sort_index()
        expected = sessions("2024-01-02", "2026-11-27").index.strftime("%Y-%m-%d")
        if (
            list(matrix.index) != list(expected)
            or set(matrix.columns) != {"academic", "broker"}
            or matrix.isna().any().any()
        ):
            raise ValueError("Selected holdout is missing sessions or frozen models")
        charts = plots(
            frame,
            trades,
            {
                "models": {
                    k.removeprefix("holdout_"): v for k, v in receipt["models"].items()
                },
                "monthly_returns": {
                    month: {k: compounded(v) for k, v in data.items()}
                    for month, data in matrix.groupby(matrix.index.str[:7])
                },
                "annual_returns": {},
                "regimes": {},
            },
        )
        attribution_path = Path("evidence/holdout_attribution.json")
        if attribution_path.exists():
            diagnostic = json.loads(attribution_path.read_text())
            if diagnostic["holdout_sha256"] != digest(selected_holdout):
                raise ValueError(
                    "Holdout attribution does not match the selected receipt"
                )
            regime_fig = go.Figure()
            cost_fig = go.Figure()
            for name, values in diagnostic["lagged_spy_regimes"].items():
                regime_fig.add_bar(
                    name=name,
                    x=list(values),
                    y=[item["mean_daily_bp"] for item in values.values()],
                    text=[f"{item['sessions']} sessions" for item in values.values()],
                    marker_color=COLORS[name],
                )
                gross = diagnostic["trade_groups"][name]["all"]
                cost_fig.add_bar(
                    name=name,
                    x=["Before modeled costs", "Net of modeled costs"],
                    y=[gross["net_before_modeled_costs"], gross["net"]],
                    marker_color=COLORS[name],
                )
            charts.extend(
                [
                    fig_html(
                        regime_fig,
                        "Holdout return by lagged SPY regime",
                        "Mean daily bp",
                    ),
                    fig_html(cost_fig, "Fixed-fill holdout P&L and cost drag", "USD"),
                ]
            )
        table = pd.DataFrame(receipt["models"]).T[
            [
                "total_return",
                "sharpe",
                "max_drawdown",
                "trades",
                "break_even_additional_bp_side",
            ]
        ]
        sections.append(
            f"<h2>Holdout · selected paths from authenticated SIP</h2><p>"
            f"{matrix.index.min()} through {matrix.index.max()} · "
            f"{len(matrix):,} sessions. Selection uses the complete dated opening panel.</p>"
            + "<div class='charts'>"
            + "".join(charts)
            + "</div>"
            + table.to_html(float_format=lambda v: f"{v:.4f}", border=0)
            + "<details><summary>Risk, exposure and execution metrics</summary>"
            + pd.DataFrame(receipt["models"]).to_html(border=0)
            + "</details>"
        )
        analyses["Selected Holdout"] = {
            "receipt_sha256": digest(selected_holdout),
            "models": receipt["models"],
            "residual_positions": receipt["residuals"],
            "benchmark_total_return": compounded(
                frame.loc[frame.model == "academic", "spy"]
            ),
        }
        if attribution_path.exists():
            analyses["Selected Holdout"]["attribution_sha256"] = digest(
                attribution_path
            )
        forward_path = Path("evidence/forward_through_2026-12-01.json")
        if forward_path.exists():
            forward = json.loads(forward_path.read_text())
            if forward["original_holdout"] != digest(selected_holdout):
                raise ValueError("Forward extension belongs to a different holdout")
            for name, sha in forward["files"].items():
                if digest(Path(name)) != sha:
                    raise ValueError("Forward update ledger digest mismatch")
            summary = pd.DataFrame(
                {
                    profile: {
                        "Sessions": entry["combined"]["sessions"],
                        "Net return (%)": 100 * entry["combined"]["total_return"],
                        "Sharpe": entry["combined"]["sharpe"],
                    }
                    for profile, entry in forward["models"].items()
                }
            ).T
            summary.loc["SPY"] = [
                summary["Sessions"].max(),
                100 * forward["benchmark_total_return_through_latest"],
                np.nan,
            ]
            sections.append(
                "<h2>Post-freeze extension through December 1, 2026</h2>"
                "<p>The two new sessions carry forward the November 27 ending equity and fixed strategy parameters.</p>"
                + summary.to_html(float_format=lambda v: f"{v:,.2f}", border=0)
            )
            analyses["Forward Extension"] = {
                "receipt_sha256": digest(forward_path),
                "last": forward["latest_complete_session"],
            }
    independent = json.loads(Path("evidence/independent_summary.json").read_text())
    for name, sha in independent["files"].items():
        if digest(Path("evidence") / name) != sha:
            raise ValueError("Independent source digest mismatch")
    archived = pd.read_parquet("evidence/independent_daily.parquet")
    groups = archived.groupby(
        np.where(archived.date < pd.Timestamp("2024-01-01"), "Study", "Holdout"),
        sort=False,
    )
    charts = []
    for label, g in groups:
        d = g.pivot(index="date", columns="model", values="net_return")
        charts.append(curves(d, f"Independent {label.lower()} · public archive"))
    comparison = go.Figure()
    comparison.add_bar(name="Original study", x=["Academic 2016–2023"], y=[1637])
    comparison.add_bar(
        name="Independent restricted panel",
        x=["Academic 2016–2023"],
        y=[100 * independent["study"]["academic"]["total_return"]],
    )
    if analyses["Study"]["models"]["academic"]["sessions"] == 2012:
        comparison.add_bar(
            name="Authenticated restricted SIP panel",
            x=["Academic 2016–2023"],
            y=[100 * analyses["Study"]["models"]["academic"]["total_return"]],
        )
    charts.append(
        fig_html(comparison, "Published and restricted-panel study returns", "Percent")
    )
    sections.append(
        "<h2>Independent implementation</h2><p>The public archive credits Alpaca. Feed and adjustment "
        "are unspecified. Coverage ends July 7, 2026. Each period starts at $25,000. "
        "Universe and fill assumptions differ from the original paper.</p><div class='charts'>"
        + "".join(charts)
        + "</div>"
    )
    breadth_receipt = Path("evidence/breadth_results.json")
    if breadth_receipt.exists():
        breadth = json.loads(breadth_receipt.read_text())
        for file, sha in breadth["files"].items():
            if digest(Path(file)) != sha:
                raise ValueError("Wider cohort result digest mismatch")
        frame = pd.read_parquet("data/breadth/results/daily.parquet")
        charts = []
        for period, subset in frame.groupby(
            np.where(frame.date < "2024", "Study", "Subsequent period"), sort=False
        ):
            curves_frame = subset.pivot(index="date", columns="model", values="return")
            charts.append(curves(curves_frame, f"Wider cohort · {period}"))
        sections.append(
            "<h2>Exchange-directory cohort</h2><p>Additional universe chosen after the independent "
            "archive results were available. Early rosters can miss new listings. Capital resets "
            "in January 2024.</p><div class='charts'>"
            + "".join(charts)
            + "</div>"
            + pd.DataFrame(breadth["models"])
            .T[
                [
                    "sessions",
                    "total_return",
                    "sharpe",
                    "max_drawdown",
                    "off_index_slot_share",
                ]
            ]
            .to_html(float_format=lambda v: f"{v:,.4f}", border=0)
        )
        analyses["Breadth"] = {
            "receipt_sha256": digest(breadth_receipt),
            "models": breadth["models"],
        }
    write_json(metrics, analyses)
    style = "body{font:16px/1.5 Arial,sans-serif;color:#172f39;max-width:1450px;margin:auto;padding:2vw}h1{font:42px Georgia}h2{margin-top:2em}p{max-width:90ch}.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,530px),1fr));gap:14px}details{overflow:auto;margin:1em 0}td,th{padding:.3em .7em;text-align:right}summary{cursor:pointer}"
    output.write_text(
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Opening range breakout research</title><style>"
        + style
        + "</style><script>"
        + get_plotlyjs()
        + "</script></head><body><h1>Opening range breakout research</h1><p>Daily net returns from historical simulations. "
        "Hover to inspect values. Click a legend entry to toggle a series.</p>"
        + "".join(sections)
        + "</body></html>",
        encoding="utf-8",
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--study", type=Path, default=Path("data/study"))
    p.add_argument(
        "--study-through", help="Report verified completed shards through this date"
    )
    p.add_argument("--holdout", type=Path)
    p.add_argument(
        "--selected-holdout",
        type=Path,
        help="Verified selected-path holdout result receipt",
    )
    p.add_argument("--html", type=Path, default=Path("reports/orb.html"))
    p.add_argument("--metrics", type=Path, default=Path("evidence/metrics.json"))
    a = p.parse_args()
    if a.holdout and a.selected_holdout:
        p.error("Pick one native holdout ledger")
    build(a.study, a.holdout, a.html, a.metrics, a.study_through, a.selected_holdout)


if __name__ == "__main__":
    main()
