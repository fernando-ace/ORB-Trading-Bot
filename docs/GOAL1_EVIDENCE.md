# Goal 1 evidence

**Status in progress.** The independent holdout and engineering audit are complete. The authenticated large-cap and wider-cohort runs are being collected and evaluated through the research cutoff. Interim evidence supports continued offline investigation.

| Requirement | Evidence |
|---|---|
| Prior experiment registration | Commit `b1d95c2`, [protocol](PREREGISTRATION.md) |
| Published strategy and alternatives | [Research](RESEARCH.md), [strategy decisions](STRATEGY.md), [engine choice](ARCHITECTURE.md) |
| Historical data and account entitlements | [Authenticated probe](../evidence/alpaca_access.json), [data-quality review](DATA_QUALITY.md), [daily and action receipts](../evidence/reference.json) |
| Independent estimation | Frozen implementation `a547c72` and [results](../evidence/independent_summary.json), including two period resets and 59,392 trades across both models |
| Independent implementation audit | [Report](AUDIT.md), [reconstruction script](../evidence/audit_reconcile.py), [corrected evidence](../evidence/audit_corrected_pilot.json) |
| Wider-universe selection | [Post hoc scope](BREADTH_PROTOCOL.md), [dated roster receipts](../evidence/breadth_directories.json) |
| Offline report generation | `python -m orb.report`, local `reports/orb.html` with embedded JavaScript, [2016–2017 verified metrics](../evidence/checkpoint_metrics.json) and frozen model configs |
| Operational boundaries | Market-data GET requests, no execution client, no real or paper orders, no purchased subscription |

The native data download and calculation use per-page and per-day checkpoints. Runtime outputs alone establish completion of a full interval. A pilot or green test suite cannot substitute for the final portfolio ledgers. [Reproduction commands](../README.md)
