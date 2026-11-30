# Research architecture

The project runs from a local Python environment. The data client issues GET requests to Alpaca's market-data host. It has no order-submission client. Each batch identifies its feed and date range. The explicit page cursor makes interrupted downloads resumable, and Parquet pages retain symbol and timestamp. API keys enter through environment variables or the ignored project-local .env file. Use one panel downloader per cache.

## Engine choice

A custom minute-event simulator lets the experiment expose uncertain same-minute ordering, measure the effect of participation, retain partial exits and reconcile the exact source bar for each decision. LEAN has mature consolidated data, order modeling and infrastructure, and supplied an independent reference implementation. Reproducing its data entitlements, symbol mappings and fill models would add dependencies while obscuring differences from the user's own Alpaca feed. A vectorized daily-return framework alone would miss competition for capital within a session. The chosen implementation vectorizes features and scans individual order paths while accounting for active positions in time order.

| Stage | Input | Output |
|---|---|---|
| Reference acquisition | Dated historical memberships, Alpaca daily bars and actions | Pinned membership source, daily raw bars, corporate actions, adjusted SPY benchmark and request hashes |
| Minute acquisition | Each session's dated symbols and exchange open/close | Per-session paginated raw SIP Parquet and completion manifest |
| Features | Previous scheduled sessions and completed opening interval | Lagged ADV, ATR, opening volume ratio and deterministic ranking |
| Portfolio replay | Frozen configuration, completed feature set, later minute events | Per-session balances, completed trades, exit slices, overnight residuals and digests |
| Research report | Verified ledger and dataset manifests | Reproducible statistics, paired robustness tests and offline Plotly HTML |
| Independent implementation | Independently downloaded public archive and membership history | Separate indicators, path reconstruction, settlement and interval estimates |

The primary code reads one day of minute bars at a time. Missing observations remain missing. The replay checks file hashes and source membership before calculating signals. The source/run manifests capture normalized configs, code digests, input handles and output digests. Resuming a completed date checks its ledgers. Different configurations and source revisions belong in different output directories. Historical providers may revise bars and corporate actions. Preserve the cache to reproduce an old run byte-for-byte. A new download can legitimately produce a different manifest.

The primary module uses direct REST calls because explicit provider pagination is the unit of recovery. DuckDB scans Parquet ledgers for analysis. The independent implementation uses separate DuckDB queries over the public archive and shares no portfolio logic with the primary implementation. Both use the exchange calendar. A shared upstream vendor and related membership history limit the independence of their source data.
