# Goal 1 evidence

**Status in progress.** The authenticated and independent large-cap holdouts, ticker identity diagnostic, and engineering audit are complete. The 2016–2023 native full-panel study and the wider-cohort run continue.

| Requirement | Evidence |
|---|---|
| Prior experiment registration | Commit `b1d95c2`, [protocol](PREREGISTRATION.md) |
| Published strategy and alternatives | [Research](RESEARCH.md), [strategy decisions](STRATEGY.md), [engine choice](ARCHITECTURE.md) |
| Historical data and account entitlements | [Authenticated probe](../evidence/alpaca_access.json), [data-quality review](DATA_QUALITY.md), [daily and action receipts](../evidence/reference.json) |
| Independent estimation | Frozen implementation `a547c72` and [results](../evidence/independent_summary.json), including two period resets and 59,392 trades across both models |
| Authenticated SIP holdout | [730-session result](../evidence/selected_holdout.json), [reconciliation of 21,939 trades and 1,460 portfolio-day rows](../evidence/holdout_verification.json), [verifier](../evidence/verify_holdout.py) |
| Independent implementation audit | [Report](AUDIT.md), [reconstruction script](../evidence/audit_reconcile.py), [corrected evidence](../evidence/audit_corrected_pilot.json) |
| Execution sensitivity | [Sampled entry quotes](../evidence/execution_check.json), [80 ambiguous tick sequences](../evidence/stop_sequence.json), [selected-path parity](../evidence/selected_parity.json) |
| Wider-universe selection | [Post hoc scope](BREADTH_PROTOCOL.md), [dated roster receipts](../evidence/breadth_directories.json) |
| Offline report generation | `python -m orb.report`, local `reports/orb.html` with embedded JavaScript, [2016–2018 study and native holdout metrics](../evidence/expanded_checkpoint.json), [initial 2016–2017 checkpoint](../evidence/checkpoint_metrics.json) and frozen model configs |
| Operational boundaries | Market-data GET requests, no execution client, no real or paper orders, no purchased subscription |

The native data download and calculation use per-page and per-day checkpoints. Runtime outputs alone establish completion of a full interval. A pilot or green test suite cannot substitute for the final portfolio ledgers. [Reproduction commands](../README.md)

## Interim recommendation for Goal 2

Keep the next milestone in offline research. The native constrained holdout lost 32.36% across 730 sessions. It would take a 3.74 bp one-way reduction in modeled friction to break even at the observed turnover and fills. Complete the wider-universe comparison before committing to further execution research. A candidate for autonomy would need verified historical identities and contemporaneous bars, documented borrow eligibility for any shorts, measured latency and a fresh positive holdout after costs. Real-time IEX access supports a single-venue research design. A 09:35 consolidated-volume ranking needs consolidated data available at decision time.
