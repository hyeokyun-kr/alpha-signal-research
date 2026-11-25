# Historical study: protocol

Fixed before any candidate was run on 2010-2025 data. This file and the SHA-256 of every code file are listed in `study/stamps/PROTOCOL.json`, which is timestamped by FreeTSA and DigiCert (RFC 3161) before the selection run. Any later change is listed under Changes with its reason; the holdout is run once.

## What had been seen before this protocol

- The current rules were written in October 2026 after looking at KRX data from 2025-10-17 to 2026-10-26 (the app's own backtests and its losing stretch of 2026-10-14 to 10-26).
- The market filter over 2026-01 to 2026-11 (README figure).
- KRX data for 2010-01 to 2011-02, used only to check that the code runs: row counts, missing values and corporate-action flags. No return, Sharpe or other performance figure was printed for any period.
- No candidate results for 2011-2025.

Before the stamp, a separate reviewer read the code for look-ahead, accounting and statistical errors. Fixed as a result: halted and delisted holdings were being sold at their last pre-halt price; a sleeve put all its cash into the survivors when some picks could not be bought; cached features did not follow rule changes; nothing stopped a period from being re-run; a zero final close could zero a price history; the gross benchmarks were not labelled as such.

## Data

KRX OPEN API daily trading data for all KOSPI and KOSDAQ stocks, 2010-01-04 to 2026-11-23 (`fetch_krx.py`), delisted companies included. Adjusted prices from KRX's change-from-base-price field (`build_prices.py`). Price returns only, no dividends.

## Periods

| Period | Dates | Use |
| --- | --- | --- |
| Warm-up | 2010-01-04 to 2011-01-31 | history for the first signals (12-1 momentum needs 252 trading days); not evaluated |
| Selection | 2011-02-01 to 2019-12-30 | all candidates; the pick |
| Holdout | 2020-01-02 to 2025-09-30 | run once after the pick is recorded and timestamped |
| Design | 2025-10-01 to 2026-10-30 | reported only; the rules were written on this data |

## Common assumptions

- Signal at the close of day t, trade at the open of day t+1. Long only, no leverage, idle cash earns 0.
- Cost 0.3% of traded value on every buy and every sell (the app's `cost_rate`).
- Pool of eligible stocks on day t: traded that day, at least 61 traded days of history, 20-day average traded value ≥ KRW 1 billion, no open-to-previous-close gap above 30% in the last 60 sessions (the app's market-filter pool).
- A stock can be bought or sold only on a day it trades. A holding that cannot be sold on its planned day is kept and sold at its first traded price after that (the close for 20-day sleeves, the open for rebalanced portfolios). Until then it is valued at its last traded close; a stock that never trades again keeps that value (see the sensitivity below).
- A code that reappears after more than 365 days without rows is treated as a new listing.

## Candidates

| ID | Rule | Construction |
| --- | --- | --- |
| C1 | App rules: top 5 `price_eligible` stocks by rank, only when the market filter is on; skip a stock whose next open is more than 3% from the signal close (the app's rule; the open is seen before buying) | 20 overlapping sleeves; each pick gets 1/5 of its sleeve, unused slots stay in cash; held 20 sessions (open of day 1 to close of day 20) |
| C2 | Same without the market filter | same |
| C3 | Market filter alone: equal weight of the pool while the filter is on, cash while off | rebalanced when the filter turns on and at month ends; a target without an open that day stays in cash |
| C4 | 12-1 month momentum (return from 252 to 21 trading days ago): top decile of the pool | month-end rebalance |
| C5 | 1-month reversal (last 21 trading days): bottom decile of the pool | month-end rebalance |
| C6 | Low volatility (std of daily returns, last 60 days): lowest decile of the pool | month-end rebalance |

Benchmarks: B1 equal weight of the pool, month-end rebalance, same costs and trading rules as the candidates (the main benchmark); B2 market-cap weighted, all KOSPI and KOSDAQ stocks, gross of costs, daily (index-like, for context); B3 the same for KOSPI only (an approximation of the KOSPI price index, checked against official KOSPI levels on sample dates).

Also reported, not a candidate: the app's complete trading rules (stops, take-profits, position sizing) with `frozen/core.backtest`.

## Selection and holdout

1. Run all candidates over the selection period. The pick is the candidate with the highest annualized Sharpe ratio of daily net returns. No other criterion and no parameter changes.
2. Record the pick with its Deflated Sharpe Ratio (Bailey and López de Prado 2014, 6 trials) in `study/results/pick.json` and timestamp it.
3. Run the holdout once. Report every candidate and benchmark; claims are made about the pick only.
4. Uncertainty: block bootstrap by calendar month (2,000 draws, seed 20261124), 90% intervals for Sharpe and for annual excess return over B1.
5. Sensitivity, for the pick in each period: cost 0.5% each way; stocks valued at 0 after their last traded day (delistings written off).
6. Outcomes are reported whatever they are. If the pick does not beat B1 after costs in the holdout, that is the result.
7. The code refuses to run a period twice, to run the selection before the protocol stamp, or the holdout before the pick stamp.

## Known limits

- Sharpe ratios use a zero risk-free rate, so time in cash (C1, C3) is not charged.
- The Deflated Sharpe Ratio assumes independent daily returns; overlapping 20-day sleeves (C1, C2) make returns autocorrelated, which overstates its confidence. Six trials understate the search, since the app's rules were tuned on the design period.
- A flat 0.3% cost is optimistic for the smallest stocks in the pool (hence the 0.5% sensitivity).
- Price returns only; dividends ignored for every series.
- C1 and C2 skip a stock whose next open is more than 3% from the signal close (the app's rule). Buying at that open assumes the order goes in right after the opening auction at its price.

## Changes

- 2026-11-24, after the stamp, before any 2011-2025 result: added `check_data.py` (data checks: coverage, KRX FLUC_RT, Samsung split, overlap with the ledger DB, B3 against official KOSPI) and `app_backtest.py` (driver for the app's complete trading rules with the frozen engine). Neither changes a candidate, the pick rule or the periods. The app's engine halts new entries for good after a KRW 1m loss; `app_backtest.py` therefore reports the run as built (with the halt date) and the same run with that account rule switched off. The holdout run of `app_backtest.py` also waits for the pick stamp.
- 2026-11-24, after the first selection run, before any holdout result: the first selection run used price data with a defect. Its cap-weighted KOSPI benchmark showed 98% annual volatility and 17.9% a year over 2011-2019, against roughly 15% and close to 0% for the real KOSPI. Cause: on 217 rows KRX's base price was not adjusted after a consolidation or re-listing (or was a placeholder, e.g. 1 KRW), giving daily returns far above the +30% limit (largest +6,699,900%). Fix in `build_prices.py`: a rise above +30.1% (above the limit plus tick rounding; normal days never exceed +30.05%) cuts the series and the stock continues as a new code; large falls are kept as real losses. `check_data.py` now reports the largest daily returns. The selection was run again on the corrected data. The first run is kept unchanged in `results/selection_run1.json` and `results/pick_run1.json` (it picked C2, Sharpe 0.36); the pick is the one from the corrected run.
- 2026-11-24: the PICK stamp also covers the first run's files, the data checks, the corrected `build_prices.py`, `check_data.py` and this file (`stamp.py` list extended).
- 2026-11-24, after the holdout: `app_corporate_actions.py` lists the app-engine trades that spanned a corporate action and recomputes them with adjusted exit prices, because one 10-for-1 consolidation produced most of the app's as-built holdout profit. It explains a reported result; it changes no candidate, pick or period.
- 2026-11-24, correction: the defect count above is 218 rows, not 217 (one row is also a code re-use, already cut by the 365-day rule); recounted from the raw data in `results/data_defect.json`. The PICK stamp covers this file as it stood before this entry and the one above (`stamps/PICK_PROTOCOL.md`).
- 2026-11-25, after the holdout: the app's engine was fixed to use adjusted prices (in the app, outside this study). `app_backtest_adjusted.py` runs the frozen engine on bars adjusted the same way (KRX base price; earlier bars in today's share units) and supersedes the approximate figures of `app_corporate_actions.py`, which re-priced only the exits of trades that spanned an event. `app_adjustment_diff.py` compares the raw and adjusted holdout trades, grouped by where each stock's corporate actions fall. Both explain a reported result; they change no candidate, pick or period.
