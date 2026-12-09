# Goal 1 evidence

**Status complete.** The preregistered 2016–2023 native constituent grid, authenticated 2024–2026 holdout, independent public-archive replay, wider-universe comparison, and implementation audits are complete. The tested strategy verdict is **NOT VIABLE**; this evidence does not justify paper orders or paid data.

| Requirement | Evidence |
|---|---|
| Prior experiment registration | Commit `b1d95c2`, [protocol](PREREGISTRATION.md) |
| Published strategy and alternatives | [Research](RESEARCH.md), [strategy decisions](STRATEGY.md), [engine choice](ARCHITECTURE.md) |
| Historical data and account entitlements | [Authenticated probe](../evidence/alpaca_access.json), [data-quality review](DATA_QUALITY.md), [daily and action receipts](../evidence/reference.json) |
| Independent estimation | Frozen implementation `a547c72` and [results](../evidence/independent_summary.json), including two period resets and 59,392 trades across both models |
| Authenticated SIP holdout | [730-session result](../evidence/selected_holdout.json), [reconciliation of 21,939 trades and 1,460 portfolio-day rows](../evidence/holdout_verification.json), [verifier](../evidence/verify_holdout.py) |
| Independent implementation audit | [Report](AUDIT.md), [reconstruction script](../evidence/audit_reconcile.py), [corrected evidence](../evidence/audit_corrected_pilot.json) |
| Execution sensitivity | [Sampled entry quotes](../evidence/execution_check.json), [80 ambiguous tick sequences](../evidence/stop_sequence.json), [selected-path parity](../evidence/selected_parity.json) |
| Wider-universe selection | [Post hoc scope](BREADTH_PROTOCOL.md), [dated roster receipts](../evidence/breadth_directories.json), [full result](../evidence/breadth_results.json), [verification and paired comparison](../evidence/breadth_verification.json), [FINRA coverage diagnostic](../evidence/directory_audit.json) |
| Full preregistered native study | [Result](../evidence/study_result.json), [32-scenario ledger reconciliation, coverage and source hashes](../evidence/native_study_verification.json), [verifier](../evidence/verify_study.py), [full report metrics](../evidence/metrics.json) |
| Post-freeze update to latest complete session | [November 30 and December 1 extension and chained returns](../evidence/forward_through_2026-12-01.json) |
| Offline report generation | [Self-contained report](../reports/orb.html); regenerate with `python -m orb.report --study data/study --selected-holdout evidence/selected_holdout.json --html reports/orb.html --metrics evidence/metrics.json` when the local raw-data cache is available |
| Operational boundaries | Market-data GET requests, no execution client, no real or paper orders, no purchased subscription |

The native download and replay use per-page and per-day checkpoints. The final ledgers were reconciled across 2,012 sessions and 32 scenarios; the checked-in verification receipt binds them to the frozen protocol and source manifests. Full raw minute data and generated HTML are intentionally local because of their size and data licensing; a fresh reproduction must reacquire the data. [Reproduction commands](../README.md)

## Interim recommendation for Goal 2

Keep the next milestone in offline research. The native constrained holdout lost 32.36% across 730 sessions. The wider subsequent-period constrained result lost 27.76% across the same dates. A candidate for autonomy would need verified historical identities and contemporaneous bars, documented borrow eligibility for any shorts, measured latency and a fresh positive holdout after costs. Real-time IEX access supports a single-venue research design. A 09:35 consolidated-volume ranking needs consolidated data available at decision time. The tested profiles give no basis for paper orders or a feed subscription.
