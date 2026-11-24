# Alpha Signal Ledger

A forward test of a rule-based Korean equity strategy and two LLM reviewers. Every KRX trading day it records what the rules and the models said before prices move, and timestamps the record with two independent RFC 3161 authorities.

Status: private, public release planned for May 2027. The evaluation was fixed and timestamped before the first record ([PREREGISTRATION.md](PREREGISTRATION.md)).

한국어: [README.ko.md](README.ko.md)

## Purpose

Backtesting LLM stock calls on past news is unreliable: the model may already know from its training data what happened next. This project tests them forward instead. Each judgment is recorded when it is made and scored later against prices that did not exist yet. The trading rules are tested the same way, alongside the models.

Git history can be rewritten, so each record is also timestamped by two independent time-stamping authorities.

## How it works

Once per KRX trading day, after the previous session's data is published:

1. **Prices.** Append the previous session's daily bars from the KRX OPEN API to a local price database.
2. **Rules.** Run the strategy in `frozen/` on bars up to the last completed session (`as_of`). The code is a fixed copy of the alpha_signal engine `ai-dual-2026-11-02`; file hashes are in `frozen/FROZEN.json`.
3. **LLM review.** Collect Naver News results from the last 7 days (titles and summaries) for the market and for the LLM targets. Claude Opus 5.5 and GPT-6.1 Sol get the same input and return a market stance (`allow`, `caution`, `avoid`, `unknown`) and a decision per stock (`keep`, `review`, `avoid`), citing source IDs from the input.
4. **Record.** Write `records/<run day>.json`, timestamp its SHA-256 (`stamps/`), commit and push.

There is at most one record per trading day. A missed day stays missing; records are never back-filled or rewritten.

**LLM targets.** The top 5 stocks with `price_eligible = True` (passes the stock-level rules) in the strategy's rank order. The strategy's own news review covers only its watch list, which is empty while the market filter blocks entries. Selecting by the stock-level rules gives the models a sample every day.

**Answer validation.** The frozen code rejects an answer whose markets or stocks differ from the input, or that cites sources not in the input. If an answer is rejected or the call fails, the recorder asks once more with the same input; if that fails too, the model has no judgment that day. Every attempt is stored in `attempts`, with the raw text of rejected answers.

**Reproducibility.** The rules read only the last 61 sessions, so the rule output of any record can be recomputed from public KRX daily bars with the code in `frozen/`.

## Evaluation

Summary of [PREREGISTRATION.md](PREREGISTRATION.md), fixed before the first record.

| Item | Rule |
| --- | --- |
| Entry | Open of the first KRX session after the record's `created_at` (not the `as_of` close) |
| Horizons | 5, 10 and 20 sessions, close vs. entry |
| Costs | 0.6% round trip (0.3% each way) |
| Benchmark | Equal-weight KRX stocks with 20-day average traded value ≥ KRW 1 billion, same entry day |
| Statistics | Mean and median excess return, hit rate, stock-days, block bootstrap by date |

Groups: the strategy's buy list (`entries_after_market_rule`), stocks passing the stock rules only (`price_eligible`), LLM targets by decision (per model and where both models agree), and the benchmark.

Questions:

1. Does `price_eligible` beat the benchmark?
2. Among LLM targets, do `keep` stocks beat `avoid` stocks?
3. Does a market stance of `avoid` precede weaker benchmark returns?

Every group is reported, including null results. Parameters stay fixed for the whole record; a change starts a new record version, reported separately.

## Limitations

- About 5 LLM targets per day, so the sample grows slowly.
- The news input is search-result titles and summaries, not full articles.
- One market (KRX).
- The record started in a weak market.

## Verification

Each record's SHA-256 is timestamped by FreeTSA and DigiCert (`stamps/<day>.freetsa.tsr`, `stamps/<day>.digicert.tsr`, summary in `stamps/<day>.json`). `PREREGISTRATION.md` is stamped the same way (`stamps/PREREGISTRATION.*`).

```sh
shasum -a 256 records/2026-11-23.json                      # compare with "sha256" in stamps/2026-11-23.json
openssl ts -reply -in stamps/2026-11-23.freetsa.tsr -text  # "Message data" is the same hash, "Time stamp" the time
```

For a full chain check, use `openssl ts -verify -digest <sha256> -sha256 -in <tsr> -CAfile <CA cert> -untrusted <TSA cert>` with FreeTSA's `cacert.pem` and `tsa.crt`, or DigiCert's public timestamping chain.

## Changelog

Only the recorder has changed since the first record. The strategy, LLM targets and evaluation have not.

### 2026-11-24

- Retry a rejected or failed LLM answer once with the same input; store every attempt in `attempts`, with the raw text of rejected answers. Prompted by this day's record, in which Claude's answer was rejected (market list did not match the input) and discarded. That record is unchanged.
- Reworded README; added Korean README.

### 2026-11-23

- Timestamps requested without openssl; times stored as ISO 8601 UTC.
- Price database can be rebuilt from KRX; missed sessions are synced on the next run; atomic record writes; `runner` field (hashed host name).
- First record.

## Files

| Path | Contents |
| --- | --- |
| `record.py` | daily recorder (`--dry-run`, `--no-llm`, `--check`) |
| `frozen/` | strategy code used for the record, with hashes |
| `records/` | one JSON per trading day |
| `stamps/` | RFC 3161 queries, replies and per-day summaries |
| `PREREGISTRATION.md`, `.json` | evaluation as stamped before the first record; its hash and timestamps |
| `README.ko.md` | Korean README |
| `설치.command`, `제거.command` | install / remove the macOS schedule |

Not investment advice. No orders are placed.
