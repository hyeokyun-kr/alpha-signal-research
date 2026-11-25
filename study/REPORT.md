# Do the alpha_signal rules work? A 15-year out-of-sample test on KRX data

**Short answer: no reliable edge after costs.** The app's stock-selection rules beat an equal-weight portfolio of the same liquid stocks in both periods, but the margin cannot be told apart from luck, it falls behind a KOSPI-like index in 2020-2025, and at 0.5% cost each way the return shrinks to +0.7% a year (2011-2019) and −0.6% a year, below the equal-weight benchmark (2020-2025). The standard alternatives tested alongside them (12-1 momentum, 1-month reversal) lost money.

Everything below was fixed in advance in [PROTOCOL.md](PROTOCOL.md) and timestamped before the results existed (see [Timeline](#timeline)).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/images/study_equity_dark.png">
  <img alt="Growth of 1 for the pick C2, C1, the equal-weight pool B1 and a KOSPI-like index B3, in the selection and holdout periods" src="../docs/images/study_equity_light.png">
</picture>

## Question and design

The app's rules were written in October 2026 after looking at one year of data (2025-10 to 2026-10). The years before that are data the rules have never seen, so they give an honest test.

| Period | Dates | Use |
| --- | --- | --- |
| Selection | 2011-02-01 to 2019-12-30 | run six candidates; pick the highest Sharpe ratio |
| Holdout | 2020-01-02 to 2025-09-30 | run once, after the pick was recorded and timestamped |
| Design | 2025-10-01 to 2026-10-30 | the data the rules were written on; shown, not used for claims |

| ID | Candidate |
| --- | --- |
| C1 | App rules: top 5 stocks passing the stock rules, by rank, only when the market filter is on; each held 20 sessions |
| C2 | The same without the market filter |
| C3 | Market filter alone: equal weight of all liquid stocks while it is on, cash while off |
| C4 | 12-1 month momentum, top decile, monthly (Jegadeesh and Titman 1993) |
| C5 | 1-month reversal, bottom decile, monthly (Jegadeesh 1990; Lehmann 1990) |
| C6 | Low volatility, lowest decile, monthly (Ang et al. 2006) |

Same assumptions for all: signal at the close, trade at the next open, 0.3% cost on every buy and sell, long only, no leverage, only stocks with 20-day average traded value ≥ KRW 1 billion. Main benchmark **B1**: equal weight of those liquid stocks, rebalanced monthly, same costs. For context, **B3**: market-cap weighted KOSPI stocks before costs (within 0.83 points a year of the official KOSPI in every year 2011-2026).

## Data

All KOSPI and KOSDAQ stocks on every trading day from 2010-01-04 to 2026-11-23, from the KRX OPEN API: 9,375,744 stock-days, 4,157 trading days, delisted companies included (no survivorship bias). Prices are adjusted for splits and other corporate actions with KRX's own change-from-base-price field.

| Check | Result |
| --- | --- |
| Daily return vs. KRX's published change rate | equal within rounding on all 9.37 million rows |
| Samsung Electronics 50:1 split (2018-05-04) | largest adjusted daily move around the split 3.5% |
| Overlap with the forward ledger's price database (2025-10 to 2026-11) | 715,670 rows on the same code identical; the other 837 belong to two codes the study treats as new listings and are identical on the original code |
| B3 vs. official KOSPI, year by year | largest gap 0.83 points |
| Largest daily return after cleaning | +30.0% (the daily limit) |

## Results

**Selection period, 2011-02 to 2019-12** (after costs)

| | Annual return | Volatility | Sharpe | Max drawdown | vs. B1 a year |
| --- | ---: | ---: | ---: | ---: | ---: |
| C1 app rules + market filter | +3.1% | 12.1% | 0.32 | −34% | +6.2 |
| **C2 app rules (pick)** | **+5.1%** | 19.1% | **0.36** | −47% | **+8.2** |
| C3 market filter only | −6.8% | 10.0% | −0.65 | −50% | −3.7 |
| C4 12-1 momentum | −6.3% | 26.2% | −0.12 | −65% | −3.2 |
| C5 1-month reversal | −6.4% | 24.8% | −0.14 | −55% | −3.3 |
| C6 low volatility | −0.4% | 11.5% | 0.02 | −25% | +2.7 |
| B1 equal weight of the pool | −3.1% | 18.7% | −0.07 | −39% | |
| B3 KOSPI-like, before costs | +1.0% | 14.8% | 0.14 | −27% | |

**Holdout, 2020-01 to 2025-09** (run once)

| | Annual return | Volatility | Sharpe | Max drawdown | vs. B1 a year |
| --- | ---: | ---: | ---: | ---: | ---: |
| C1 app rules + market filter | +7.6% | 13.1% | 0.62 | −25% | +7.2 |
| **C2 app rules (pick)** | **+3.6%** | 19.6% | **0.28** | −40% | **+3.2** |
| C3 market filter only | −3.3% | 10.6% | −0.26 | −36% | −3.6 |
| C4 12-1 momentum | −3.6% | 26.8% | −0.00 | −55% | −3.9 |
| C5 1-month reversal | −12.5% | 23.4% | −0.45 | −60% | −12.8 |
| C6 low volatility | +4.5% | 15.3% | 0.36 | −35% | +4.1 |
| B1 equal weight of the pool | +0.4% | 21.8% | 0.13 | −48% | |
| B3 KOSPI-like, before costs | +8.3% | 20.1% | 0.50 | −36% | |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/images/study_sharpe_dark.png">
  <img alt="Sharpe ratio of each candidate in the selection and holdout periods" src="../docs/images/study_sharpe_light.png">
</picture>

## How much to believe it

| Test (pick C2) | Selection | Holdout |
| --- | --- | --- |
| Sharpe, 90% bootstrap interval (monthly blocks) | −0.17 to 0.90 | −0.47 to 1.06 |
| Excess return over B1 a year, 90% interval | −0.7 to +16.9 points | −10.4 to +16.9 points |
| Deflated Sharpe Ratio (6 trials) | 0.36 probability that the true Sharpe beats luck (the best of six no-skill strategies would be expected to show a Sharpe of 0.48; C2 showed 0.36) | |
| Cost 0.5% each way | +0.7% a year, Sharpe 0.13 | −0.6% a year, below B1 |
| Delisted stocks written off at 0 | +5.3% a year | +2.8% a year |

Every interval includes zero. The Deflated Sharpe Ratio puts the chance that C2's true Sharpe exceeds what luck alone would produce at 0.36; its observed Sharpe (0.36) is below the 0.48 expected from the best of six strategies with no skill. The gain over B1 is real in the numbers but small against costs: the rules trade every 20 sessions, so a 0.2-point rise in cost each way removes most of the return (5.1% to 0.7% a year, 3.6% to −0.6%) and about half of the excess over B1 in 2011-2019 (8.2 to 3.8 points).

**What the holdout does not license.** C1 (the rules with the market filter) did better than the pick in the holdout. Switching to C1 now would be choosing on the holdout, which is the mistake the design exists to prevent. Its result counts as one more observation, not as a finding.

## The app's complete trading rules

The app as built is not just a stock-selection rule: it enters at the next open, sets a volatility stop (raised as prices rise), exits after 20 sessions, sizes each position so one trade risks at most KRW 50,000, deploys at most KRW 5m of a KRW 20m paper account, and stops all new entries for good once the account is KRW 1m (5%) below its start or peak. Run with the frozen engine on adjusted prices ([app_backtest_adjusted.py](app_backtest_adjusted.py)):

| KRW 20m paper account, total return | 2010-04-01 to 2019-12-30 | 2019-12-23 to 2025-09-30 (the engine starts 5 sessions before the holdout) |
| --- | ---: | ---: |
| As built | −2.2% (95 trades in ten years) | **+6.7%** (235 trades); the loss limit was reached on 2021-08-10 and new entries stopped |
| Loss halt switched off | −2.2% (the halt was never hit) | **+4.3%** (596 trades), +0.7% a year, maximum drawdown −7.2% |
| Prices as traded (the app's engine before 2026-11-25) | −4.0% | +18.6% as built, +9.0% without the halt |

**A defect in the app's engine, now fixed.** Until 2026-11-25 the engine used prices as traded, not adjusted. Over a 10-for-1 share consolidation (이엔코퍼레이션, March 2021) it saw the price go from 1,225 to 10,598 KRW and booked a KRW 3.17m gain on 339 shares that, after the consolidation, were worth less than they cost. Splits and bonus issues do the opposite (알테오젠 2-for-1, 제우스 3-for-1 booked as large losses). The app now puts earlier bars in today's share units, using KRX's base price, before every backtest. The figures above apply the same adjustment to the same frozen engine.

**Why the first correction was off.** On 2026-11-24 the defect was corrected approximately, by re-pricing only the exits of the trades that spanned an event ([app_corporate_actions.py](app_corporate_actions.py): −3.9% in 2010-2019; +3.5% as built and −4.4% without the halt in 2020-2025). Adjusting changes which trades happen, so the full rerun differs. Without the halt in 2020-2025 the gap is KRW 1.74m ([app_adjustment_diff.py](app_adjustment_diff.py), `results/app_adjustment_diff.json`):

| Where the KRW 1.74m comes from (2020-2025, no halt) | KRW thousand |
| --- | ---: |
| Trades that spanned an event, now held on continuous prices | +135 |
| Trades within 60 sessions after an event. The rules skip a stock for 60 sessions after an open more than 30% away from the previous close, and an unadjusted split or consolidation looks like one | +586 |
| Trades in stocks with an event elsewhere in the period | +258 |
| Trades in stocks with no event at all: different trades fill the six position slots once a few trades change | +760 |

The last line matters most. Stocks with no corporate action in the period moved the result by 3.8 points of the account, only because the slots filled differently. Account-level figures from this engine move by several points on small changes, so +4.3% over six years is best read as close to zero.

With the defect removed, the complete rules lose 2.2% over 2010-2019 and gain 4.3% over 2020-2025 without the halt (+0.7% a year). As built, the halt stopped new entries in August 2021 and the account ended 6.7% up, from about 20 months of trading. The small deployment (at most a quarter of the account) keeps results small in won, not the strategy good.

## Reading the results

- The trend rules add something over buying all liquid stocks equally (both periods, both versions), which is consistent with the equal-weight pool being dragged down by many falling small caps. They do not beat the cap-weighted index in the holdout.
- The market filter lowers volatility and drawdowns (C1 vs. C2 in both periods) but on its own (C3) it loses money: switching in and out of the whole market at this signal costs more than it saves.
- Textbook momentum did not work in Korea over these years, and 1-month reversal lost heavily after costs. Low volatility was close to zero, then positive.
- The app's own trading mechanics (stops, sizing, the loss halt) do not rescue the rules: on adjusted prices they lose 2.2% over 2010-2019 and gain 4.3% over 2020-2025 without the halt (+0.7% a year); as built they stopped new entries in August 2021 and ended at +6.7%.
- Nothing here supports trading the rules with real money.

## What went wrong along the way (kept on record)

- **Before the protocol stamp**, a separate reviewer read the code. Fixed: halted or delisted holdings were being sold at their last pre-halt price; a sleeve put all its cash into the survivors when some picks could not be bought; cached features did not follow rule changes; nothing stopped a period being re-run; a zero final close could zero a price history; gross benchmarks were not labelled.
- **After the first selection run, before the holdout**, the KOSPI-like benchmark showed 98% annual volatility and +17.9% a year, impossible for a flat decade. Cause: 218 rows where KRX's base price was not adjusted after a consolidation or re-listing (one placeholder base of 1 KRW gave +6,699,900% in a day; `results/data_defect.json`). Fix: a rise above the +30% daily limit cuts the series (the stock continues as a new code); falls are kept as real losses. The selection was re-run; the pick did not change and no candidate's return, volatility, Sharpe or drawdown moved by more than 0.00002. The benchmarks changed: B2 and B3 materially, B1 in the fourth decimal. The first run is kept in `results/selection_run1.json`.
- The app's own engine stops all new entries after a KRW 1m (5%) loss; on a long history that rule decides the outcome, so it is reported with and without that rule.
- **The app's engine booked false gains and losses across share consolidations and splits** because it used unadjusted prices; found here when one trade (a 10-for-1 consolidation) produced 85% of the as-built holdout profit. Fixed in the app on 2026-11-25. A first, approximate correction that re-priced only the affected exits was off by 3 to 9 points in 2020-2025; the full rerun on adjusted prices replaces it. The study's own engines use adjusted prices and are not affected.

## Limitations

- Price returns only; no dividends for any series (KOSPI's dividend yield is about 1-2% a year).
- Costs are a flat assumption. For the smallest stocks in the pool 0.3% is optimistic, hence the 0.5% check.
- Sharpe ratios use a zero risk-free rate, so time in cash (C1, C3) is not charged for.
- The Deflated Sharpe Ratio assumes independent daily returns; the overlapping 20-day holdings of C1 and C2 make returns autocorrelated, so it overstates confidence. Six trials understate the search, since the rules themselves were tuned on the design period.
- C1 and C2 skip stocks whose next open is more than 3% from the signal close (the app's rule), which assumes buying right after the opening auction at that price.
- The app-engine figures use prices in today's share units, so before a later split share counts are rounded at the rescaled price, not the price then (in one 2023 trade a share then cost more than the KRW 1.25m position cap).
- One market, 15 years.

## Timeline

| Step | Time (UTC) | Evidence |
| --- | --- | --- |
| Protocol and code fixed | 2026-11-24 06:45:33 | `stamps/PROTOCOL.*` (FreeTSA, DigiCert); the stamped files are in git commit 724ea27 |
| Data downloaded (2010-01 to 2026-11) | 2026-11-24 09:44 | `fetch_krx.py` log (local) |
| First selection run | 2026-11-24 09:47:40 | `results/selection_run1.json` |
| Data fix, selection re-run | 2026-11-24 09:52:53 | `results/selection.json` |
| Pick and selection results fixed | 2026-11-24 09:53:30 | `stamps/PICK.*` (FreeTSA, DigiCert); the protocol text as stamped then is `stamps/PICK_PROTOCOL.md` |
| Holdout computed | 2026-11-24 09:53:50 | `results/holdout.json` (`computed_at`) |
| App rules re-run on adjusted prices (after the app's engine was fixed) | 2026-11-25 01:20 and 01:41 | `results/app_adjusted_selection.json`, `app_adjusted_holdout.json` |

## Reproduce

```sh
python3 study/fetch_krx.py           # KRX OPEN API key needed; ~3 hours, resumable
python3 study/build_prices.py
python3 study/check_data.py
python3 study/test_rules.py && python3 study/test_backtest.py
python3 study/candidates.py selection   # then holdout, design (each runs once)
python3 study/app_backtest.py selection # then holdout (prices as traded)
python3 study/app_backtest_adjusted.py selection # then holdout
python3 study/app_adjustment_diff.py raw && python3 study/app_adjustment_diff.py adjusted && python3 study/app_adjustment_diff.py compare
python3 study/make_figures.py
```
