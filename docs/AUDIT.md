# Independent implementation audit

The corrected 21-session SIP pilot passed independent checks of portfolio accounting, minute-level participation limits and the three trade reconstructions below. The original pilot contained 20 constrained execution legs whose pre-cost reference price fell outside the observed minute. Correcting the execution rule removed all 20 violations. This audit used January 4 through February 2, 2016. The reviewer kept the return evaluation from 2024 onward sealed.

## Ledger checks

The audit read the SIP Parquet pages and the emitted ledgers directly. Its implementation imports no strategy, simulation, sizing or reporting functions. Across 32 configurations, each of the 672 session-end equity balances agreed with starting capital plus cumulative net earnings from the 4,545 completed trades. All portfolios finished every pilot day flat. The sample therefore exercises same-day accounting. Overnight liquidation and delisting require separate coverage.

For the constrained configuration, the audit reversed the configured 5 bp one-way friction and compared the resulting reference price with that minute's observed range. In the original pilot, 19 entries and one exit fell outside the range across 94 trades and 189 legs. On February 2, the PGR breakout triggered at $30.50. Its delayed execution minute had a high of $30.47, yet the simulator still charged $30.50 before friction. An already-triggered market order now uses the arrival minute's open. Unfilled stop-liquidation slices use subsequent opens. The audit also summed all entry and exit volume in each symbol-minute and checked the combined usage against the 1% participation cap. The corrected pilot recorded zero out-of-range reference prices and zero cap breaches.

## Three reconciled trades

The examples cover both directions, an ambiguous entry minute, a subsequent stop and a closing-bar liquidation. All took place on February 2, 2016. Opening equity was $25,069.5550, and the model allocated 20 sleeves. Reconstructing the opening range from five SIP bars, relative volume from the preceding 14 sessions, and true range from 15 daily observations reproduced each direction, trigger, stop, share count, exit and net result. Commissions were $0.0035 per share each way. Numbers in the table are rounded.

| Symbol | Direction | Opening volume / prior mean | RVOL | ATR | Shares | Entry | Exit | Net P&L |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| D | Short | 295,547 / 111,248.79 | 2.6566 | $1.34777 | 72 | $68.750 | $68.88478 | −$10.21 |
| GS | Short | 289,867 / 207,965.86 | 1.3938 | $5.40823 | 23 | $154.760 | $151.79000 | +$68.15 |
| OXY | Long | 426,214 / 255,077.14 | 1.6709 | $3.04171 | 41 | $64.740 | $64.43583 | −$12.76 |

Alpaca returned 1,189 SIP trades and 1,861 SIP quotes across the three symbols for the first minute after signal formation. The quote immediately preceding the first observed trade of at least 100 shares through the GS short trigger was $154.71 bid and $154.85 ask. The simulated sale at $154.76 was $0.05 above that bid. For OXY the preceding quote was $64.73 bid and $64.76 ask, $0.02 above the simulated purchase at $64.74. These observations illustrate execution uncertainty. Exchange print order, quote publication time, queue position and order routing affect fills.

For D, the last print at or above its modeled stop preceded the first print below the entry level. From the first crossing at 14:35:50.582 UTC through the remainder of that minute, the highest observed trade was $68.75. The adverse bar-ordering assumption closed the position at $68.88478 within that minute. The observed sequence demonstrates that adverse same-minute resolution can overstate stop losses. It cannot reconstruct the response of an actual broker to the strategy's orders.

## Data and time ordering

The pilot used the constituents effective on each date, UTC bar-start timestamps mapped into exchange sessions, an opening slice ending before entry evaluation, lagged daily ATR and ADV, and an opening-volume average formed before appending the current observation. The initial and corrected pilot use the same pinned native minute-page receipts. Universe omissions and the volume contribution of later trade corrections still limit live equivalence.

The daily input contained 19,801 zero-volume observations among 1,760,646 rows. Some were repeated closing prices with zero reported trades, including ADT from May 2, 2016. The corrected loader rejects zero-volume or zero-trade observations for reference features. The original lifecycle lookup also missed the actual provider fields for 233 distinct merger records. The corrected lookup recognizes acquirer, acquiree, source and alternate symbols and consults effective dates. Eleven noncash records had a process date later than their ex-date. The archive describes events retrospectively and lacks a contemporaneous receipt history for the research account.

The amended simulator sizes a submitted stop order from its trigger and applies buying-power and volume constraints at execution. Entry and exit slices share the same symbol-minute capacity. The reader verifies the referenced daily, benchmark and action input hashes and the hashes of completed ledger files on resume. Account feed probes and sampled history used the market-data host exclusively.

## Limits on interpretation

The academic portfolio assumes short availability. The constrained portfolio has no dated positive borrow evidence, so it admits longs. A minute's total traded volume bounds a simulated fill after the fact. Its allocation across the minute and the liquidity available at a particular quote remain unknown. Missing prints cannot distinguish a halt from a quiet interval. Corporate actions, continued borrow and the final economic value of unresolved overnight positions need individual examination wherever the full study records carried positions. The audit establishes arithmetic and source consistency on the stated sample. Deployment readiness and statistical significance require separate evidence.

## Quote comparison across 60 breakouts

A separate check selected 30 long and 30 short academic entries from the 2016–2017 ledger by hashing the date and symbol with the fixed seed. It found a strictly preceding, usable SIP quote for the first qualifying round-lot print beyond the breakout in all 60 cases. Of these, 51 quotes were at most one second old. The median quoted spread was 3.64 bp, and the median signed difference between the execution-side quote and the simulated entry was +2.35 bp. The quote was worse in 44 cases and exceeded the simulated price by more than 5 bp in 9. This measures the prevailing quoted price near the crossing. Queue position, route latency, quote changes and available displayed quantity determine the fill an actual order could obtain. [Sample and source manifests](../evidence/execution_check.json) · [Reproduction](../orb/execution_check.py)

The 2016–2017 academic ledger flags 2,251 ambiguous entry-minute paths. A separate sample drew 40 of these long entries and 40 shorts before retrieving trades. For 64 of the 80, SIP showed no print at or through the protective stop after the first strict entry crossing and before the minute ended. Restricting to prints of at least 100 shares produced 65 such cases. The adverse-ordering assumption is therefore materially pessimistic for the sampled ambiguous paths. This conditional sample cannot estimate what an order would have filled at, or justify delaying protective activation on the whole portfolio. [Sequence evidence](../evidence/stop_sequence.json) · [Reproduction](../orb/stop_sequence.py)

The two-stage constituent acquisition was compared against full intraday acquisition on seven sessions from January 25 to February 2, 2016. It reproduced 197 trades and all 14 shared daily ledger rows, including entry, exit, fees and returns, to the recorded numerical tolerance. Both models remained flat at every close in these sessions. The sample does not test parity of residual valuation across sessions. [Parity receipt](../evidence/selected_parity.json) · [Comparator](../evidence/selected_parity.py)

## Reproduction

Use the same project environment and native input cache. The original and corrected receipts include dataset, source-page, protocol and trade-ledger hashes. The script fixes the examples and time period before calculating their outputs. The original pilot can be audited in its preserved directory. The following commands regenerate the corrected audit.

```powershell
.venv/Scripts/python -m orb.alpaca trades --symbols D,OXY,GS --start 2016-02-02T14:35:00Z --end 2016-02-02T14:36:00Z --feed sip
.venv/Scripts/python -m orb.alpaca quotes --symbols D,OXY,GS --start 2016-02-02T14:35:00Z --end 2016-02-02T14:36:00Z --feed sip
.venv/Scripts/python -m orb.replay --start 2016-01-04 --end 2016-02-02 --out data/audit_corrected_pilot
.venv/Scripts/python evidence/audit_reconcile.py --pilot data/audit_corrected_pilot --out evidence/audit_corrected_pilot.json
```

[Original pilot audit](../evidence/audit_pilot.json) · [Corrected pilot audit](../evidence/audit_corrected_pilot.json) · [Independent reconstruction](../evidence/audit_reconcile.py)
