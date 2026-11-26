# How the forward record is scored

`evaluate.py` implements [PREREGISTRATION.md](../PREREGISTRATION.md) and its [addendum](../PREREGISTRATION_ADDENDUM.md). This file settles the points those two leave open and lists, under "Departures", where it is stricter or adds a rule. It was written, and the code timestamped, before any horizon of the record had ended (stamp: `stamps/EVALUATION.json`). After that stamp the scoring does not change; a fix would be logged under "Changes after the stamp" with its date and kept apart from the stamped version.

## Records scored

A record is scored only if `stamps/<run day>.json` names it, carries its SHA-256, and at least one timestamp authority granted a matching timestamp. Records that fail are counted as `unstamped` or `hash_mismatch` and not scored.

## Data

KRX OPEN API daily trading data, KOSPI (`stk_bydd_trd`) and KOSDAQ (`ksq_bydd_trd`), the same source as the record.

- A day is a KRX session when both answers have rows; both empty is a holiday. One empty and one not is treated as an error, not as a session: KRX publishes the two boards separately, so it usually means a board was not yet published.
- An empty answer is kept on disk only once a later weekday has data for the same board. Otherwise a day asked before KRX published it would be stored as a holiday for good. The download cache is shared with `study/`, whose downloader keeps every empty answer, so cached empty answers from the first `as_of` on are asked again on each run.
- The data stop at the first weekday not yet downloaded, so no day is skipped. A record whose `as_of` falls inside the data but is not a session stops the run.
- A stock **trades** on a session when open, high, low and close are all above zero (when the app stores a bar). Halted stocks appear with open 0 and the previous close.

## One observation

For each record, each group (below) and each stock in it, at horizons h = 5, 10 and 20 sessions:

- **Judged at**: the latest of the record's `created_at`, its news `created_at`, each LLM answer's `created_at` and the timestamp-authority times in `stamps/<run day>.json`.
- **Entry session**: the first KRX session whose 09:00 KST opening is after that time.
- **Entry price**: that session's open. A stock that does not trade on the entry session is left out and counted as `no_entry`.
- **Exit session**: the h-th session counting the entry session as the first (h = 20 is the app's 20-session holding limit).
- **Exit price**: the close of the exit session. If the stock does not trade then (halted or delisted), the close of its last trading session before it, counted as `no_trade_at_exit`. Nothing after that session is used.
- **Return**, on adjusted prices (addendum): `(close / open on the entry session) × product, over the later sessions up to the one whose close is used, of (close / KRX base price) − 1`. The base price is close − `CMPPREVDD_PRC`. A split or consolidation resets the base price, so it is not counted as a gain or a loss. A session without a positive close or base price counts as no change.
- **Data break**: if any of those later sessions closes more than 30.1% above its base price, the observation is left out and counted as `data_break`. That is above KRX's ±30% daily limit, so the base was not adjusted. Same rule as `study/build_prices.py`.
- **Pending**: not scored until the data reach the exit session.
- **Net return**: return − 0.6% (0.3% each way).

## Groups

- `entries_after_market_rule`: the strategy's buy list in the record.
- `price_eligible`: stocks with `price_eligible = true` in the record.
- For each model (`claude-opus-5-5`, `gpt-6.1-sol`): its `keep`, `review` and `avoid` decisions on the LLM targets. Only answers that passed the format check (`error` empty) count; a rejected answer contributes nothing, its market stance included.
- `both_keep`, `both_review`, `both_avoid`: targets where both models gave a valid answer and the same decision.
- Only KR symbols count (an item without a `market` field is KR). A symbol listed twice in one group of one record counts once.
- `benchmark`: equal weight of all stocks that traded on the record's `as_of` session with an average traded value of at least KRW 1 billion over their last 20 trading sessions (close × volume, sessions within the 400 calendar days up to `as_of`, nothing after it). Its return for a record is the plain mean over the members that can be scored. If none can, the record's stocks are counted as `no_benchmark`.

**Excess return** = the stock's return − the benchmark's return for the same record and horizon. The benchmark is bought and sold on the same days, so both sides pay the same 0.6% and it cancels; net returns are reported separately. Groups average over stock-days, the benchmark over days.

**Days** are entry sessions. A record made on a weekday holiday has the same entry session as the next record: the two count as one day, and a stock that is in the same group in both counts once (from the earlier record).

## Statistics

For each group and horizon: days, stock-days, blocks (days / h), mean and median net return, mean and median excess return, hit rate (share with excess above zero), the counts left out or pending, and a 90% interval for the mean excess.

**Interval**: moving-block bootstrap over all days with a scored benchmark, in order. A block is h consecutive days, wrapping around at the end, because observations within h sessions of each other overlap in time. 10,000 draws, seed 0, 5th and 95th percentiles of the resampled pooled mean. Draws in which the group has no observation are dropped, and the share of usable draws is reported.

- An interval is given only when the group itself has at least 3h days (3 blocks): 15, 30 and 60 days for h = 5, 10 and 20. With fewer blocks the bootstrap interval is too narrow or collapses to a point.
- For a difference between two sets (questions 2 and 3), each side needs at least 3h days.

**Primary horizon: 5 sessions.** With few blocks, percentile intervals are too narrow. `calibrate.py` makes records on 2026 KRX data (116 days, five random liquid stocks a day) and draws keep/review/avoid at random 300 times, 2,000 bootstrap draws each. A correct 90% interval would exclude zero about 10% of the time. It excluded zero in 12.3%, 13.7% and 17.7% of trials at h = 5, 10 and 20. With 300 trials one standard error is about 1.7 points: the shortfall is clear at 20 sessions, likely at 10, and cannot be told apart from 10% at 5. The 5-session results are therefore the main finding. The 10- and 20-session results are reported in full but read as supporting, with intervals that are too narrow. The check uses no outcome from the record: its last 20-session exit is 2026-11-20, before the record's first entry (2026-11-24).

**The three questions**

1. Does `price_eligible` beat the benchmark? Its mean excess and interval.
2. Within the LLM targets, do `keep` stocks beat `avoid` stocks? Mean excess of `keep` minus mean excess of `avoid`, per model and for `both_`. Each bootstrap draw recomputes both sides; draws with no `keep` or no `avoid` are dropped.
3. Does a market stance of `avoid` precede weaker benchmark returns? Per model, the mean benchmark return on records with stance `avoid` minus that on records with `allow` or `caution`, one value per record; `unknown` and rejected answers are left out. Same bootstrap, over the days of those records.

Every group is reported, including empty ones. Records of different `record_version` are reported separately; a record without one is reported as `unversioned`.

## Departures from PREREGISTRATION.md

All were fixed before any horizon ended.

| Rule here | Preregistration | Effect |
| --- | --- | --- |
| Entry after the latest of the record's times, LLM answers and timestamps | after `created_at` | Stricter. The LLM answers arrive a minute or two after `created_at`, so no entry comes before a judgment or the stamped record existed. No effect on records made after 09:00. |
| Entry after the 09:00 KST opening, also on days KRX opens late (first session of the year, national exam day) | "the open of the first session after `created_at`" | Stricter. A record made between 09:00 and a late opening waits for the next session. |
| Only records with a matching timestamp are scored | not stated | Stricter. |
| Primary horizon of 5 sessions; 10 and 20 supporting | three horizons, no primary | Added, from `calibrate.py` above. |
| No interval with fewer than 3h days | "block-bootstrap interval by date" | Added. Below that the interval is not meaningful. |
| Data breaks left out | not stated | As in the addendum's method (`study/build_prices.py`). |

## Verify

```sh
shasum -a 256 evaluation/EVALUATION.md evaluation/evaluate.py evaluation/test_evaluate.py evaluation/calibrate.py study/fetch_krx.py
# compare with "sha256" in stamps/EVALUATION.json; then the manifest itself:
shasum -a 256 stamps/EVALUATION.json   # equals the hash inside stamps/EVALUATION.*.tsr (openssl ts -reply -text)
python3 evaluation/test_evaluate.py
```

## Changes after the stamp

None yet.
