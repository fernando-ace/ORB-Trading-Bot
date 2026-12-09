# Opening Range Breakout Research

A local Python platform for testing whether the published opening-range strategy survives realistic execution, a different universe and a chronological holdout. The default candidate is the five-minute stocks-in-play rule. All financial results are historical simulations.

Start with the [results](docs/BACKTEST_RESULTS.md), [interactive report](reports/orb.html), [risk analysis](docs/RISK_ANALYSIS.md) and [evidence ledger](docs/GOAL1_EVIDENCE.md). The [strategy](docs/STRATEGY.md), [data quality](docs/DATA_QUALITY.md), [independent audit](docs/AUDIT.md) and [research review](docs/RESEARCH.md) explain the assumptions behind the numbers.

## Install

Use Python 3.11 from the repository root. The lock file captures the analysis environment. The code runs locally without a trading service.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.lock
.venv/Scripts/python -m pip install --no-deps -e .
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

When setting up a fresh checkout, fill the two empty fields in the ignored .env file locally. Preserve an existing .env. All provider calls use Alpaca's market-data host. Local trade ledgers contain simulated executions. Neither the credentials nor the licensed raw market-data cache belong in Git.

## Reproduce the dated-constituent study

```powershell
.venv/Scripts/python -m orb.alpaca probe
.venv/Scripts/python -m orb.reference
.venv/Scripts/python -m orb.panel --workers 10
.venv/Scripts/python -m orb.replay --start 2016-01-04 --end 2023-12-29 --out data/study
.venv/Scripts/python -m orb.replay --start 2024-01-02 --end 2026-11-27 --out data/holdout
.venv/Scripts/python -m orb.report --study data/study --holdout data/holdout --html reports/orb.html --metrics evidence/metrics.json
```

Open the checked-in HTML directly in a local browser; it embeds Plotly and the chart data. Regeneration and exact numerical reproduction require the local market-data cache, which is excluded from Git. The study has 32 configurations and the holdout admits only the two frozen profiles. To run a custom study-period scenario, pass a validated JSON configuration to `orb.replay --config` with a new output directory. The primary acquisition and replay can overlap with `--follow`. Downloads resume at the last committed page. A shared request clock paces separate processes using the same workspace.

The completed full study and frozen holdout report can be rebuilt from the verified local caches:

```powershell
.venv/Scripts/python -m orb.report --study data/study --selected-holdout evidence/selected_holdout.json --html reports/orb.html --metrics evidence/metrics.json
```

The read-only acquisition CLI also accepts `minute`, `daily`, `quotes`, `trades` and `actions`. Supply symbols, inclusive ISO date/time bounds and an explicit feed for stock data. For example, the [audit](docs/AUDIT.md) gives the historical quote and trade commands used to reconcile GS, D and OXY.

To get the same frozen holdout selection with fewer data requests, run `python -m orb.selected_panel`. It acquires five-minute histories for all dated constituents and full minute paths for the selected names. A seven-session study diagnostic reconciled both models to full-panel replay. The two-stage route uses the last observed regular-session price to value any overnight residual. [Parity result](evidence/selected_parity.json)

The report includes the completed 2016–2023 native study, the 730-session frozen holdout, its two-session post-freeze extension, and the wider-universe comparison. Rebuild and verify it from the preserved data cache as follows.

```powershell
.venv/Scripts/python evidence/verify_holdout.py
.venv/Scripts/python -m orb.holdout_attribution
.venv/Scripts/python -m orb.forward_update
.venv/Scripts/python -m orb.report --study data/study --selected-holdout evidence/selected_holdout.json --html reports/orb.html --metrics evidence/metrics.json
```

Run `python -m orb.alias_replay` after the 2016–2017 raw SIP cache is complete to sensitivity-test nine issuer-verified historical tickers. The run stores its derived data in a separate directory and records the source manifests. [Identity sensitivity](docs/DATA_QUALITY.md)

## Reproduce the independent and broader checks

```powershell
.venv/Scripts/python -m orb.independent fetch
.venv/Scripts/python -m orb.independent run
.venv/Scripts/python -m orb.directories
.venv/Scripts/python -m orb.breadth all
.venv/Scripts/python -m orb.broad_replay
.venv/Scripts/python evidence/verify_breadth.py
```

The independent replay uses a 10.93 GB pinned public archive. The wider study uses prior-month listings, daily SIP bars, all required opening windows and full paths for selected equities. The [wider-universe protocol](docs/BREADTH_PROTOCOL.md) records when its scope was chosen. The exchange directory history requires Git. Allow hours for a full first acquisition under the account's API allowance.

To settle a completed prefix of wider-universe opening data, run `python -m orb.breadth_checkpoint --through 2018-12-31`. The checkpoint uses the same path cache as the full run, so finish one path downloader before starting another.

## Verify

```powershell
.venv/Scripts/python -m pytest -q
.venv/Scripts/ruff check orb tests evidence/audit_reconcile.py
.venv/Scripts/python -m mypy
```

The [architecture](docs/ARCHITECTURE.md) describes how the cache, signals, portfolio and evidence records fit together. Test fixtures exercise edge cases separately from the market-data experiments.
