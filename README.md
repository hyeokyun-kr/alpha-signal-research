# Alpha Signal Ledger

A forward test of a rule-based Korean equity strategy and two LLM reviewers. Each trading day the ledger saves the rule output and the available model reviews, then requests RFC 3161 timestamps from two independent authorities. The return window starts at the next market open after the judgments and timestamps.

Status: recording since 2026-11-23, public since 2026-12-09. Evaluation results are planned for May 2027. The evaluation was fixed and timestamped before the first record ([PREREGISTRATION.md](PREREGISTRATION.md)).

한국어: [README.ko.md](README.ko.md)

## Record coverage · 23 November to 14 December 2026

| Check | Days out of 16 | Details |
| --- | ---: | --- |
| [Timestamp requirement](evaluation/EVALUATION.md) | 16 | DigiCert matched on 16 days and FreeTSA on 11. FreeTSA issued no matching stamp on 8 December and returned HTTP 500 on the next four record days. |
| Complete GPT review | 16 | Five stocks per day |
| Complete Claude review | 5 | Eight authentication failures and three rejected responses (24 and 25 November, 14 December) |

Five days have paired model reviews. Missing answers remain missing. Run `python3 check_records.py --through 2026-12-14` to reproduce the counts, or omit the date to include later records. The check uses file hashes and stored timestamp summaries. Certificate verification is described below.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/timeline_dark.png">
  <img alt="Timeline of the first record: inputs end before the record is timestamped; returns are measured from the next open over 5, 10 and 20 sessions" src="docs/images/timeline_light.png">
</picture>

## Purpose

Backtesting LLM stock calls on past news is unreliable: the model may already know from its training data what happened next. The ledger tests them forward instead. Each judgment is stored when it is made and scored later against prices that did not exist yet. The trading rules are tested the same way, alongside the models.

## At a glance

| | |
| --- | --- |
| Market | KRX (KOSPI and KOSDAQ), daily bars from the KRX OPEN API |
| Strategy | Trend following with a market-wide filter, frozen from alpha_signal engine `ai-dual-2026-11-02` |
| LLM reviewers | Claude Opus 5.5 and GPT-6.1 Sol, same input, market stance and per-stock decision with cited sources |
| News input | Naver News search, last 7 days, titles and summaries |
| Scoring | Next open to the close after 5, 10 and 20 sessions, 0.6% round-trip cost, against an equal-weight benchmark |
| Proof of time | SHA-256 submitted to FreeTSA and DigiCert. At least one matching timestamp is required. |

## How it works

```mermaid
flowchart LR
  K["KRX OPEN API<br/>daily bars"] --> D[("Price DB")]
  D --> R["Frozen rules<br/>frozen/"]
  R -->|"top 5 price_eligible"| T["LLM targets"]
  N["Naver News<br/>last 7 days"] --> M
  T --> M["Claude Opus 5.5<br/>GPT-6.1 Sol"]
  M --> V{"Answer check<br/>retry once"}
  R --> J["records/YYYY-MM-DD.json"]
  V --> J
  J --> H["SHA-256"]
  H --> S["FreeTSA · DigiCert<br/>RFC 3161"]
  S --> G["stamps/ · git push"]
```

Once per KRX trading day, after the previous session's data is published:

1. **Prices.** Append the previous session's daily bars to the local price database.
2. **Rules.** Run the strategy in `frozen/` on bars up to the last completed session (`as_of`). File hashes are in `frozen/FROZEN.json`.
3. **LLM review.** Collect news for the market and for the LLM targets. Both models get the same input and return a market stance (`allow`, `caution`, `avoid`, `unknown`) and a decision per stock (`keep`, `review`, `avoid`), citing source IDs from the input.
4. **Record.** Write `records/<run day>.json`, timestamp its SHA-256, commit and push.

There is at most one record per trading day. A missed day stays missing; records are never back-filled or rewritten.

**LLM targets.** The models review up to five top-ranked stocks with `price_eligible = True`. The app separately selects up to three stocks from its watch list, which requires 20-day average traded value of at least KRW 10 billion and a stop width of at most 8%. The watch list contained stocks on 11 of the first 16 record days.

**Answer check.** The frozen code rejects an answer whose markets or stocks differ from the input, or that cites sources not in the input. If an answer is rejected or the call fails, the recorder asks once more with the same input; if that fails too, the model has no judgment that day. Every attempt is stored in `attempts`, with the raw text of rejected answers.

**Reproducibility.** The rules read only the last 61 sessions, so the rule output of any record can be recomputed from public KRX daily bars with the code in `frozen/`.

### Strategy rules

| Rule | Condition |
| --- | --- |
| Trend | close > 20-day average > 60-day average |
| Momentum | 20-day and 60-day returns > 0 |
| Liquidity | 20-day average traded value ≥ KRW 1 billion |
| Volatility | stop width max(4%, 2 × ATR14 / close) ≤ 12% |
| Extension | close − 20-day average ≤ 2 × ATR14 |
| Price continuity | no open-to-previous-close gap above 30% in the last 60 sessions |
| Rank | (0.6 × 60-day return + 0.4 × 20-day return) ÷ (ATR14 / close) |
| Market filter | at least 100 liquid stocks, at least 50% of them above their 60-day average, and their median 20-day return > 0 |

A stock that passes every rule except the market filter is `price_eligible`. A stock that also passes the market filter enters the strategy's buy list (`entries_after_market_rule`).

### Market filter

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/market_filter_dark.png">
  <img alt="Market filter in 2026: share of liquid KRX stocks above their 60-day average and their median 20-day return, with periods where entries were allowed shaded" src="docs/images/market_filter_light.png">
</picture>

The chart shows the historical period printed below it. The first nonempty buy list appeared in the [11 December record](records/2026-12-11.json) using the 10 December close. It contained 49 candidates. The [14 December record](records/2026-12-14.json) had none. These counts describe signals before position sizing or execution.

## Evaluation

Summary of [PREREGISTRATION.md](PREREGISTRATION.md), fixed before the first record, and its [addendum](PREREGISTRATION_ADDENDUM.md). The scoring code and its exact rules are in [evaluation/](evaluation/EVALUATION.md), timestamped before any horizon ended.

| Item | Rule |
| --- | --- |
| Entry | Open of the first KRX session after the record's `created_at` (not the `as_of` close) |
| Horizons | 5, 10 and 20 sessions, close vs. entry; 5 is the primary horizon |
| Prices | Adjusted for splits, bonus issues and consolidations (addendum, stamped 2026-11-25 before any horizon ended); signals stay as the frozen rule computed them |
| Costs | 0.6% round trip (0.3% each way) |
| Benchmark | Equal-weight KRX stocks with 20-day average traded value ≥ KRW 1 billion, same entry day |
| Statistics | Mean and median excess return, hit rate, stock-days, block bootstrap by date |

```mermaid
flowchart TD
  U["KRX stocks with a signal<br/>2,746"] --> P["price_eligible<br/>8"]
  U --> B["Benchmark<br/>liquid KRX stocks, equal weight"]
  P -->|"market filter on"| E["Strategy buy list<br/>0 (filter off)"]
  P -->|"top 5 by rank"| T["LLM targets<br/>5"]
  T --> C["Claude<br/>keep · review · avoid"]
  T --> G["GPT<br/>keep · review · avoid"]
```

<sub>Counts from the 2026-11-24 record.</sub>

Questions:

1. Does `price_eligible` beat the benchmark?
2. Among LLM targets, do `keep` stocks beat `avoid` stocks? (per model, and where both models agree)
3. Does a market stance of `avoid` precede weaker benchmark returns?

Every group is reported, including null results. Parameters stay fixed for the whole record; a change starts a new record version, reported separately.

## Historical test (2010-2025)

The forward record takes years. A historical test answers part of the question now: the same rules on 15 years of KRX data they have never seen (they were written on 2025-10 to 2026-10), with five alternatives fixed in advance, a selection period and a holdout run once. Full write-up: [study/REPORT.md](study/REPORT.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/study_equity_dark.png">
  <img alt="Growth of 1 for the app rules and benchmarks in the selection and holdout periods" src="docs/images/study_equity_light.png">
</picture>

| After 0.3% cost each way | 2011-2019 (selection) | 2020-2025 (holdout) |
| --- | ---: | ---: |
| App stock rules, no market filter (the pick) | +5.1% a year, Sharpe 0.36 | +3.6% a year, Sharpe 0.28 |
| App stock rules with market filter | +3.1%, Sharpe 0.32 | +7.6%, Sharpe 0.62 |
| Equal weight of the same liquid stocks | −3.1% | +0.4% |
| KOSPI-like index, before costs | +1.0% | +8.3% |

The app's complete trading rules (stops, position sizing, loss halt) on a KRW 20m paper account, on adjusted prices: −2.2% over 2010-2019; over 2020-2025 +4.3% without the loss halt, or +6.7% as built, which stopped new entries in August 2021. Until 2026-11-25 the app's own engine did not adjust for splits and consolidations and showed +18.6% for the same holdout run.

**Verdict: no reliable edge after costs.** The rules beat an equal-weight portfolio of the same stocks, but every 90% interval includes zero, the Deflated Sharpe Ratio is 0.36, the pick trails the KOSPI-like index in the holdout, and at 0.5% cost each way its return falls to +0.7% a year in 2011-2019 and −0.6% in 2020-2025. Standard 12-1 momentum and 1-month reversal lost money in both periods. The protocol and the pick were timestamped before the holdout was computed.

## Example record

From [`records/2026-11-23.json`](records/2026-11-23.json), trimmed to one item per list and a few fields:

```json
{
  "run_day": "2026-11-23",
  "created_at": "2026-11-23T16:36:36+09:00",
  "as_of": "2026-11-20",
  "market_context": {"2026-11-23": {"KR": {"sample": 792, "above_ma60_fraction": 0.195707,
                                            "median_momentum20": -0.121354, "allow_entries": false}}},
  "counts": {"price_eligible": 17, "entries_after_market_rule": 0, "watchlist": 0, "llm_targets": 5},
  "llm_targets": {"symbols": ["093320", "079940", "293490", "000400", "003490"]},
  "price_eligible": [{"symbol": "093320", "name": "케이아이엔엑스", "close": 173000.0, "momentum20": 0.27864,
                      "eligible": false, "reasons": ["시장 추세 약화"]}],
  "news": {"items": [{"id": "N1", "title": "블랙먼데이···코스피 3.31% 폭락",
                      "published_at": "2026-11-23T07:32:00+00:00"}]},
  "llm_reviews": {
    "claude-opus-5-5": {
      "markets": [{"market": "KR", "stance": "avoid", "source_ids": ["N1", "N3", "N6", "N11", "N13", "N14", "N17", "N20"]}]
    },
    "gpt-6.1-sol": {
      "markets": [{"market": "KR", "stance": "caution", "source_ids": ["N3", "N11", "N14", "N20"]}],
      "candidates": [{"symbol": "003490", "decision": "review", "source_ids": ["N43", "N44", "N45", "N49", "N51"],
                      "catalyst": "…", "invalidation": "…", "reason": "…"}]
    }
  }
}
```

## Verification

Anyone can check a record's time:

```sh
shasum -a 256 records/2026-11-23.json                      # compare with "sha256" in stamps/2026-11-23.json
openssl ts -reply -in stamps/2026-11-23.freetsa.tsr -text  # "Message data" is the same hash, "Time stamp" the time
openssl ts -verify -digest <sha256> -sha256 -in stamps/2026-11-23.freetsa.tsr \
  -CAfile cacert.pem -untrusted tsa.crt                    # FreeTSA certificates: freetsa.org/files/
```

Checks run so far (by the author, 2026-11-23 to 11-26; no independent review yet):

| Check | Result |
| --- | --- |
| Record and `PREREGISTRATION.md` hashes vs. the hash inside each timestamp reply | 6 of 6 match (2 records + pre-registration, 2 authorities each) |
| Certificate chains (`openssl ts -verify`) | 6 of 6 OK |
| Pre-registration before the first record | stamped 16:36:25 KST, first record stamped 16:37:49 KST (2026-11-23) |
| `frozen/` files vs. `FROZEN.json` | 9 of 9 match |
| Record rebuilt on a fresh price DB downloaded from KRX | same `as_of`, market context, 17 `price_eligible` stocks and LLM targets |
| Dry run without LLM calls vs. the 2026-11-24 record | same `as_of`, counts and LLM targets |
| Retry logic on 5 simulated answers (rejected then valid, rejected twice, valid, network error, refusal) | all as expected |
| Addendum hash vs. both timestamp replies (2026-11-25) | match; 10:43:50 KST (FreeTSA), 10:43:51 (DigiCert), before any horizon ended |
| Evaluation code: file hashes vs. `stamps/EVALUATION.json`, its hash vs. both replies (2026-11-26) | 5 of 5 files and both replies match; 09:58:34 KST, before the first exit (close of 2026-11-30) |

## Limitations

- About 5 LLM targets per day, so the sample grows slowly.
- The news input is search-result titles and summaries, not full articles.
- One market (KRX).
- Only one of the first 16 records had a nonempty buy list. The 49 candidates share one market date.
- The frozen rule computes its signals on prices as traded, so a split or consolidation inside a stock's look-back window can move its rank. Kept as recorded: the record is of the rule as frozen.
- Intervals come from a block bootstrap over record days. With few blocks they are too narrow (about 12-18% false exclusions of zero instead of 10% in a check on 2026 data, `evaluation/calibrate.py`), so 5 sessions is the primary horizon and 10 and 20 are supporting.

## Changelog

Since the first record the recorder has changed and the evaluation has one clarification (how returns are measured). The strategy and LLM targets have not changed.

### 2026-12-09

- The repository is public (planned for May 2027). Before release the author e-mail of two commits (2026-11-25 and 11-26) was changed to the GitHub noreply address, which rewrote those commits and the ones after them. File contents and commit dates are unchanged, and the timestamps cover each file's SHA-256, not commit ids. The recorder, the strategy, the LLM targets and the evaluation rules are unchanged.

### 2026-12-08

- All Claude calls from 27 November through 8 December failed with HTTP 401. The key was replaced after the 8 December record. The recorder, strategy, targets and previous records were left unchanged. The coverage table above counts all failure types.

### 2026-11-26

- Evaluation code (`evaluation/`): scoring rules, 34 tests and an interval check, reviewed twice and timestamped before any horizon ended. Nothing is scored yet.

### 2026-11-25

- Addendum to the evaluation: horizon returns are measured on prices adjusted for splits, bonus issues and consolidations. Stamped before any horizon ended.
- Historical test: the app's complete trading rules re-run on adjusted prices, after the same defect was fixed in the app.

### 2026-11-24

- Retry a rejected or failed LLM answer once with the same input; store every attempt in `attempts`, with the raw text of rejected answers. Prompted by this day's record, in which Claude's answer was rejected (market list did not match the input) and discarded. That record is unchanged.
- README rewritten, Korean README and figures added (`docs/make_figures.py`).
- Historical test of the rules on KRX data 2010-2025 (`study/`), separate from the forward record.

### 2026-11-23

- Timestamps requested without openssl; times stored as ISO 8601 UTC.
- Price database can be rebuilt from KRX; missed sessions are synced on the next run; atomic record writes; `runner` field (hashed host name).
- First record.

## Files

```
record.py               daily recorder (--dry-run, --no-llm, --check)
frozen/                 strategy code used for the record; SHA-256 per file in FROZEN.json
records/                one JSON per trading day
stamps/                 RFC 3161 queries, replies and per-day summaries
PREREGISTRATION.md      evaluation as stamped before the first record (.json: hash and timestamps)
PREREGISTRATION_ADDENDUM.md   adjusted prices for returns, stamped 2026-11-25 (.json: hash and timestamps)
docs/make_figures.py    README figures, from the records and the local price DB
evaluation/             scoring code, rules (EVALUATION.md), tests; results in evaluation/results/
study/                  historical test 2010-2025: protocol, code, stamps, results (study/REPORT.md)
docs/images/            figures, light and dark
README.ko.md            Korean README
설치.command / 제거.command   install / remove the macOS schedule
```

Not investment advice. No orders are placed.
