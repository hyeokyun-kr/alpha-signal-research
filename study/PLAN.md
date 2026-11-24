# Historical study: plan

Goal: answer, in a way that holds up to a quant interviewer, whether the alpha_signal rules (or a simple, standard alternative) earn money on Korean equities after costs, without fooling ourselves through look-ahead, survivorship, overfitting or multiple testing.

Started 2026-11-24. The forward ledger (`record.py`, `frozen/`) is not touched by this work.

## Periods

| Period | Dates | Use |
| --- | --- | --- |
| Selection | 2011-02-01 to 2019-12-30 | compare the candidates, pick one (2010 to 2011-01 is warm-up) |
| Holdout | 2020-01-02 to 2025-09-30 | test the picked candidate once; report all candidates, claim only on the pick |
| Design period | 2025-10-01 to 2026-10-30 | the current rules were written after looking at this data; reported, never used for claims |
| Forward | 2026-11-23 on | the ledger |

The current rules were built on data from 2025-10-17 on, so 2010 to 2025-09 is data they have never seen.

## Data (step 1)

- KRX OPEN API `sto/stk_bydd_trd` and `sto/ksq_bydd_trd`, every weekday from 2010-01-04: all listed stocks on each date, delisted companies included. Raw answers kept unchanged (`fetch_krx.py`).
- Prices are not adjusted for splits and other corporate actions. Adjustment factor on day t: `(close_t − change_t) / close_{t−1}`, where `change_t` is KRX's `CMPPREVDD_PRC` (change from the base price). A factor ≠ 1 marks a corporate action; adjusted prices are built backwards from it. Check against known events (e.g. Samsung Electronics 50:1 split, 2018-05-04).
- Checks: rows per day, no duplicate codes, overlap 2025-11-14 to 2026-11-23 equal to the forward price DB.
- Benchmarks: equal-weight liquid universe (same liquidity filter as the strategies); official KOSPI and KOSDAQ index levels (`idx/kospi_dd_trd`, `idx/kosdaq_dd_trd`).
- Price returns only (no dividends) for every strategy and benchmark; stated as a limitation.

## Readable rules (step 2)

Re-implement the current rules in `study/rules.py` as plain functions, one comment per rule saying why the number is what it is. Test: on every record date of the ledger, the re-implementation gives the same `price_eligible` list, ranks and market context as `frozen/`.

## Candidates (step 3, fixed before running)

Each candidate is fixed in advance with one parameter set. No tuning.

| ID | Candidate | Source of the rule |
| --- | --- | --- |
| C1 | Current rules: `price_eligible` + market filter, top 5 by rank | alpha_signal engine `ai-dual-2026-11-02` |
| C2 | Current stock rules without the market filter | same, filter removed |
| C3 | Market filter alone: equal-weight liquid universe when the filter is on, cash when off | same filter |
| C4 | 12-1 month momentum, top decile, monthly | Jegadeesh and Titman (1993) |
| C5 | 1-month reversal, bottom decile, monthly | Jegadeesh (1990), Lehmann (1990) |
| C6 | Low volatility (60-day), lowest decile, monthly | Ang et al. (2006) |

Common construction so the candidates are comparable: signal at the close of day t, trade at the open of t+1, equal weight, long only, 0.3% cost each way (the app's `cost_rate`), liquidity filter 20-day average traded value ≥ KRW 1 billion. Daily candidates (C1, C2) hold 20 sessions with overlapping cohorts (1/20 of capital per day); monthly candidates rebalance at month end.

Also run the app's full trading rules (stops, targets, position sizing) with `frozen/core.backtest` over 2010 to 2025-09, to answer "would the app as built have made money".

## Selection and holdout (step 4)

- Selection metric: annualized Sharpe ratio of daily net returns over 2010 to 2019. Also reported: CAGR, maximum drawdown, excess return over both benchmarks, turnover, hit rate.
- Multiple testing: 6 candidates tried. Report the Deflated Sharpe Ratio (Bailey and López de Prado 2014) for the pick.
- The pick is run once on the holdout. The protocol file (`study/PROTOCOL.md`) is timestamped with RFC 3161 before the holdout is computed, like the ledger's pre-registration.
- Uncertainty: block bootstrap by month for Sharpe and excess return.
- If nothing beats the benchmarks after costs, that is the result.

## Report (step 5)

`study/REPORT.md` with figures (equity curves by period, drawdowns, results table, the Samsung split check), and a short section in the main README. Plain statements; every number traceable to a script.

## Known limits (to state in the report)

- No dividends; no borrow or shorting; costs are a flat assumption, not order-book based.
- Delisted stocks exit at their last traded price.
- 16 years of one market; regimes change.
