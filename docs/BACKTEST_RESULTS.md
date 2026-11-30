# Backtest results

**Verdict for the tested large-cap profiles — NOT VIABLE.** Both profiles lost money on the authenticated 2024–2026 SIP holdout and in every calendar-year slice. The 2016–2023 native study and wider-universe experiment continue. The published full-market claim remains unresolved.

## Authenticated SIP holdout

The two-stage native acquisition applied the frozen five-minute rules to dated S&P 500 opening histories. It then acquired full-session SIP minute bars for the selected symbols and their prior-session carry candidates. The ledger spans every scheduled session from January 2, 2024 through November 27, 2026. Starting capital was $25,000 per profile. All 21,939 completed trades and 1,460 portfolio-day rows reconciled. Both portfolios closed every session flat. [Frozen outcome and metrics](../evidence/selected_holdout.json) · [Data and ledger verification](../evidence/holdout_verification.json)

| Profile | Sessions | Trades | Net return | Annualized return | Sharpe | Max drawdown |
|---|---:|---:|---:|---:|---:|---:|
| Academic approximation | 730 | 11,533 | −67.66% | −32.28% | −4.37 | −67.71% |
| Broker-constrained | 730 | 10,406 | −32.36% | −12.63% | −3.15 | −33.08% |
| Adjusted SPY buy and hold | 730 | | +58.25% | | | |

| Period | Academic approximation | Broker-constrained |
|---|---:|---:|
| 2024 | −32.67% | −17.30% |
| 2025 | −31.71% | −14.83% |
| 2026 through Nov. 27 | −29.67% | −3.97% |

The academic ledger lost $6,237 on longs and $10,679 on shorts. The broker ledger lost $8,091 taking longs only, with one-times gross leverage and no trades flagged as ambiguous at entry. The paired profiles differ on multiple controls, so this contrast cannot attribute the outcome to leverage or borrowing alone. [Direction attribution and metrics](../evidence/selected_holdout.json)

## Independent public archive results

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

## Expanded native study through 2018

The 754-session checkpoint adds the first preregistered annual forward slice. The academic profile lost 17.38% in 2018 and the broker profile lost 20.09%. Adjusted SPY lost 4.96%. The academic daily mean was negative on both sides of the volatility cutoff estimated from the preceding 503 sessions. Over 2016–2018, academic returned −10.51%, broker returned −36.65%, and adjusted SPY returned +31.09%. Academic with 2 bp per side of additional slippage returned −71.22%. [Expanded checkpoint, annual slices and paired tests](../evidence/expanded_checkpoint.json)

The long-only academic variant returned +2.34% and the one-times-leverage academic variant returned −0.82% over the three years. Both mean daily confidence intervals included zero. The favorable same-minute path still strongly outperformed the conservative path. The direction of performance in the wider universe and the remaining 2019–2023 native sessions is pending. [Stress and ablation output](../evidence/expanded_checkpoint.json)
