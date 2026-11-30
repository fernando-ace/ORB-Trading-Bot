# Reproducing the published rule

The academic profile follows sections 2.1 and 4. Measure the first five scheduled exchange minutes beginning at 09:30 New York time. Require every opening minute. Use the high and low of that interval, the first open, final close and summed volume. A doji has no direction. The first possible crossing occurs in the following minute. [Published specification](https://concretumgroup.com/wp-content/uploads/2026/02/A-Profitable-Day-Trading-Strategy-For-The-U.S.-Equity-Market.pdf)

| Item | Academic implementation |
|---|---|
| Universe | Dated S&P 500 members with SIP data, a restricted replication of the NYSE/Nasdaq study |
| Price and liquidity | Today's first price > $5 and preceding 14-session mean daily volume ≥ 1,000,000 |
| Volatility | Preceding 14-session arithmetic mean true range > $0.50. True range is the maximum of high−low and the two absolute gaps from the prior close |
| Relative volume | Today's opening volume divided by the mean of the preceding 14 scheduled openings of the same length. Missing history invalidates the ratio |
| Ranking | Ratio ≥ 1.0, descending. Take at most 20, with ticker order breaking ties |
| Direction | Positive opening candle permits a buy stop at the range high. Negative permits a sell stop at the range low |
| Risk | Protective stop 0.1 ATR from executed entry. Initial capital $25,000, 1% sleeve risk, 4× portfolio gross limit, $0.0035 per share per side |
| Exit | Protective stop or scheduled liquidation. The last regular minute's close proxies for academic closing execution |
| Frequency | At most one submitted entry per selected name per session |

The paper specifies risk on capital allocated to a position and a leverage ceiling. Allocation among concurrently eligible names and the ATR smoothing convention are implementation choices. We divide opening equity equally across the smaller of selected names and allowed simultaneous positions, use simple mean ATR, and size integer orders at submission. Earlier filled positions consume marked buying power. Existing positions with exits in the same minute still consume a slot when processing entries, because minute bars cannot establish which event occurred first. Published parameters can be inspected through `Strategy.model_dump()`. Both profiles accept validated overrides. [Parameter schema](../orb/strategy.py) · [Portfolio engine](../orb/engine.py)

The academic entry proxy requires a strict breach. A gap fills at the adverse opening price. A protective stop touched in the entry minute triggers in the adverse path. The favorable-path diagnostic postpones ambiguous protective activation by one minute. These two paths bracket one ordering choice. They do not bound all possible trade prices.

The constrained profile uses 1× leverage, one minute of entry latency, 2 bp half-spread, 3 bp one-way slippage and a 1% limit on modeled minute participation. Entry and exit share the minute budget. An unfilled entry remainder expires. Stop-sale remainders continue at later available opens. Scheduled liquidation starts five minutes before the exchange close, including on half days. Residual shares are marked and retried next session, during which new entries are suspended. A halt and a quiet market can both produce an absent bar. No liquidity is assigned to the absent interval. No historical positive borrow inventory is supplied, so the constrained portfolio can open longs only. Regulatory charges and borrow APR in the configuration are stress assumptions. The account's historical invoice schedule is unavailable. [Constrained configuration](../configs/broker.json) · [Event replay and carry accounting](../orb/replay.py)

The halt model derives availability from eligible observed bars. The primary exchanges' public halt searches document a one-year window, leaving gaps for the study period. Stops that remain pending across an absent interval may fill at a worse price after activity resumes. The model cannot reliably resolve a halt that starts and ends inside an observed minute or classify which earlier gaps represent a halt. Section 31 assessments can also change during a backtest. For instance, the SEC switched from $0 to $20.60 per million of covered sales on April 4, 2026. The fixed fee stress isolates strategy behavior from these schedule changes. [NYSE halt history](https://www.nyse.com/trade/trading-halts) · [Nasdaq halt history](https://nasdaqtrader.com/Trader.aspx?id=TradingHaltSearch) · [SEC fee advisory](https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2)
