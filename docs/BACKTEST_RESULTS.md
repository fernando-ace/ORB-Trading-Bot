# Backtest results

**Verdict for the tested ORB profiles — NOT VIABLE.** The completed native 2016–2023 study, authenticated 2024–2026 large-cap holdout, and wider-universe comparisons all fail to demonstrate a robust edge after realistic constraints. Historical listing gaps and the wider roster's imperfect point-in-time coverage limit direct comparison to the original paper.

## Completed native constituent study

The authenticated SIP replay covers all 2,012 scheduled sessions from January 4, 2016 through December 29, 2023. It evaluates 32 preregistered configurations with $25,000 starting capital. Independent verification reconciled 64,384 portfolio-day rows and 1,308,054 trade rows across scenarios, found no residual positions at the cutoff, and bound the ledgers to dataset, protocol and source hashes. The primary 2016–2023 academic approximation returned −59.22% (Sharpe −0.84, maximum drawdown −64.40%); the broker-constrained profile returned −65.02% (Sharpe −2.75, maximum drawdown −65.05%). Adjusted SPY returned +170.36%. The primary profiles lost in six of eight years (academic) and all eight years (broker); the only positive academic years were 2016 and 2020, while the broker profile's only positive year was 2020. [Native study result](../evidence/study_result.json) · [Independent ledger and coverage verification](../evidence/native_study_verification.json) · [Reconciliation code](../evidence/verify_study.py) · [Full metrics](../evidence/metrics.json)

The academic mean daily return's 95% interval was −7.52 to −0.53 bp; the broker interval was −6.43 to −3.81 bp. Additional modeled execution cost headroom was already negative for both profiles. The unleveraged academic variant lost 25.80%; long-only lost 35.19%, and a randomized-selection baseline lost 9.42%. Favorable same-minute path assumptions produced a much larger result, illustrating unresolved intrabar execution uncertainty rather than a viable tradeable edge. These are historical simulations, not executable performance. [Open the self-contained report](../reports/orb.html)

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

The post-freeze extension carries the November 27 account balances and original configurations through the November 30 and December 1 sessions. Across the combined 732 sessions, the academic approximation returned −67.71%, the broker-constrained profile returned −32.44%, and adjusted SPY returned +60.58%. The original 730-session holdout receipt remains the basis of the confirmatory evaluation. [Extension inputs and results](../evidence/forward_through_2026-12-01.json)

## Wider exchange-directory universe

The wider roster recovers a different set of relative-volume leaders with the same five-minute profiles. Both portfolios started at $25,000 and reset in January 2024. The subsequent-period comparison is a post hoc test of universe breadth. The dated rosters are incomplete, especially in years with stale directory snapshots. [Universe protocol](BREADTH_PROTOCOL.md) · [Run receipt](../evidence/breadth_results.json)

| Profile | Period | Sessions | Trades | Net return | Sharpe |
|---|---|---:|---:|---:|---:|
| Academic approximation | 2016–2023 | 2,012 | 32,058 | −63.15% | −1.15 |
| Broker-constrained | 2016–2023 | 2,012 | 30,103 | −60.91% | −2.06 |
| Academic approximation | 2024–Nov. 27, 2026 | 730 | 11,777 | −78.13% | −5.93 |
| Broker-constrained | 2024–Nov. 27, 2026 | 730 | 11,589 | −27.76% | −1.81 |

Across the matched 2016–2018 window, the wider academic profile returned +2.69% compared with −10.51% on the constituent panel. The wider constrained profile returned −39.03% compared with −36.65% on constituents. About one-third of selections in that wider checkpoint were outside the dated index after checking the nine historical ticker aliases. The wider academic checkpoint had just 0.06 bp per side of additional cost headroom. [Matched study checkpoint](../evidence/breadth_through_2018-12-31.json) · [Constituent checkpoint](../evidence/expanded_checkpoint.json)

In 2024–2026, 59.8% of wider academic selections and 56.7% of constrained selections were outside the dated index. The wider academic daily return was 5.35 bp below the constituent version, with a paired 95% block-bootstrap interval from −9.51 to −0.95 bp. The wider constrained difference was +0.94 bp per day with an interval from −1.56 to +3.45 bp. Broadening the universe changed the selected names substantially and did not produce a profitable constrained portfolio. [Reconciled ledgers and paired comparison](../evidence/breadth_verification.json)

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
