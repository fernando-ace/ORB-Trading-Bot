# Backtest results

**Interim verdict — INCONCLUSIVE for the published full-market strategy.** The independently implemented restricted-panel rule lost money in both periods. The authenticated SIP comparison and the wider-universe ranking experiment are in progress. The evidence assessed so far does not justify paper trading.

| Independent archive scenario | Period | Sessions | Completed trades | Net total return | Annualized return | Sharpe | Max drawdown |
|---|---|---:|---:|---:|---:|---:|---:|
| Academic | 2016–2023 | 2,012 | 29,406 | −37.75% | −5.76% | −0.40 | −52.70% |
| Execution stress | 2016–2023 | 2,012 | 15,056 | −46.99% | −7.64% | −2.75 | −47.13% |
| Academic | Jan 2024–July 7, 2026 | 629 | 9,914 | −60.44% | −31.03% | −4.13 | −60.44% |
| Execution stress | Jan 2024–July 7, 2026 | 629 | 5,016 | −17.86% | −7.58% | −3.08 | −18.36% |

Each period starts at $25,000. Stress combines long-only trading, 1× leverage, latency, spread/slippage and reduced available size. The difference between rows cannot isolate the short-selling or leverage effect. The paper reports +1,637% for its own stocks-in-play study. This archive implementation uses an incomplete large-cap universe and an undocumented feed. The cross-sectional pool of high-volume surprises therefore differs materially. [Frozen independent methods](INDEPENDENT.md) · [Computed metrics and source hashes](../evidence/independent_summary.json) · [Original study, Table 2](https://ssrn.com/abstract=4729284)

## Authenticated SIP checkpoint

The 503-session checkpoint covers January 4, 2016 through December 29, 2017. It includes 32 preregistered and execution scenarios. Capital was $25,000 at entry to the sample. The independent audit separately reconciles the corrected 21-session pilot. [Verified checkpoint metrics](../evidence/checkpoint_metrics.json) · [Audit and trade reconstructions](AUDIT.md)

| Scenario | Net return | Sharpe |
|---|---:|---:|
| Adjusted SPY buy and hold | +37.93% | |
| Academic approximation | +8.31% | 0.39 |
| Broker-constrained | −20.72% | −2.82 |
| Unfiltered ORB | −13.18% | −1.74 |
| Seeded random selection | −8.13% | −0.41 |
| Opening-candle momentum comparator | +92.75% | 2.32 |
| Favorable intrabar ordering | +185.10% | 3.87 |
| Academic profile with 2 bp additional one-way slippage | −50.92% | −3.20 |

The academic 95% interval for daily net return was −5.38 to +10.65 bp. The broker case's interval was −6.67 to −2.23 bp. The favorable ordering scenario changes whether a protective stop can execute in its entry minute. The large difference makes intrabar chronology a material source of uncertainty. Momentum is an in-sample comparator. Its performance does not select a new candidate. Open `reports/orb.html` locally to review sensitivity, drawdown and attribution.

Replaying the same 503 sessions with nine issuer-verified historical ticker corrections moved academic net return from +8.31% to +9.00% and constrained net return from −20.72% to −20.77%. The corrected academic confidence interval still crossed zero. Additional cost headroom was 0.30 bp per side. The ticker correction improved coverage without changing the interpretation of the checkpoint. [Identity replay receipt](../evidence/alias_replay.json)
