# alpha_signal research — forward record

Daily, time-stamped record of what a frozen Korean-equity trading rule and two LLMs said **before** prices moved. Private until release (planned May 2027); evaluation rules below were fixed before the first record.

한국어: [README.ko.md](README.ko.md)

## Why

A backtest of an LLM's stock judgments on past news is contaminated: the model may already know what happened next. The only clean test is forward: record the judgment now, measure the outcome later. Git commit dates can be edited, so every record also gets RFC 3161 timestamps from two independent timestamp authorities.

## What runs each Korean trading day

1. Append the previous session's KRX daily bars (KRX OPEN API) to a local price DB (not in this repo).
2. Run the frozen rules in `frozen/` (copied from the alpha_signal app, engine `ai-dual-2026-11-02`; SHA-256 of every file in `frozen/FROZEN.json`) on bars up to the last completed session (`as_of`).
3. Collect Naver news (last 7 days, title + summary) for the market and for the LLM targets, and ask Claude Opus 5.5 and GPT-6.1 Sol for a market stance (`allow / caution / avoid / unknown`) and a per-stock decision (`keep / review / avoid`) with cited sources. Same input to both.
4. Write `records/<run day>.json`, timestamp its SHA-256 (`stamps/<run day>.*.tsr`, summary in `stamps/<run day>.json`), commit, push.

A day with no record (Mac off, drive unplugged, KRX not yet published) stays missing. Records are never back-filled.

**LLM targets.** The app alone sends news only for its liquid watch list, which is empty while the market switch is off. For research, the LLMs judge the top 5 stocks with `price_eligible = True` (passes the stock-level rules) in the frozen rank order. This rule was set before the first record.

**Failed answers.** The frozen code checks each answer (same markets and stocks as the input, cited sources exist in the input, and so on) and drops it if a check fails. From 2026-11-24 the recorder then asks once more with the same input; if both tries fail, that model has no judgment that day. Every try is kept under `attempts`, with the model's raw answer for a failed one.

## Evaluation (fixed in advance)

- **Entry:** the OPEN of the first KRX session after the record's `created_at` (not the `as_of` close). News published on the run day and the run day's own price moves are therefore excluded.
- **Horizons:** 5, 10 and 20 sessions, close-to-entry return; round-trip cost 0.6% (policy `cost_rate` 0.3% each way).
- **Groups compared:**
  1. `entries_after_market_rule` (the strategy's buy list),
  2. `price_eligible` (stock rules only, market switch ignored),
  3. LLM targets by decision — `keep` vs `review` vs `avoid`, separately for each model, and where both models agree,
  4. benchmark: equal-weight all KRX stocks passing the liquidity filter (20-day average traded value ≥ 1 billion KRW) on the same entry day.
- **Main questions:** (a) does `price_eligible` beat the benchmark? (b) within the same targets, do LLM `keep` stocks beat `avoid` stocks? (c) does the market stance (`avoid`) precede weaker benchmark returns?
- **Reporting:** mean and median excess return, hit rate, number of stock-days, and a block-bootstrap interval by date (stocks on the same day are not independent). Every group is reported, including null results. No parameter is changed during the record; a change starts a new record version and is reported separately.
- **Limits stated up front:** small sample (~5 LLM targets per day), news is search summaries not full text, one market (KR), the period is a weak market so far.

## Verify a timestamp

```sh
shasum -a 256 records/2026-11-23.json            # must equal stamps/2026-11-23.json "sha256"
openssl ts -reply -in stamps/2026-11-23.freetsa.tsr -text   # shows the time and the same hash
# full chain check: openssl ts -verify -digest <sha256> -sha256 -in <tsr> -CAfile <TSA CA cert> -untrusted <TSA cert>
# (certificates: freetsa.org/files/cacert.pem + tsa.crt; DigiCert's public timestamp chain)
```

## Running on any Mac

The repo lives on a USB drive used by more than one Mac. `설치.command` (double-click) installs the weekday schedule on the current Mac and runs `record.py --check`. The schedule runs at 9:10, 11:10, 13:10, 15:10 and 17:10 KST on weekdays; the first run that finds the previous session's KRX data writes the day's record. A Mac without a local price DB rebuilds it from KRX (about 100 weekdays, ~5 minutes); signals use only the last 61 sessions, so the record is identical (tested 2026-11-23: same `as_of`, market context, all 17 `price_eligible` stocks and LLM targets). Only the Mac with the drive plugged in runs; an existing `records/<day>.json` stops any second run. `runner` in each record is a short hash of the computer name.

## Changelog

- 2026-11-23 first record (`records/2026-11-23.json`).
- 2026-11-23 recorder only, after the first record — no change to the frozen strategy, LLM targets or evaluation: portable setup (`설치.command`, KRX bootstrap, catch-up sync), timestamps requested in pure Python (openssl optional; time now stored as ISO 8601 UTC), `runner` field, atomic record write.
- 2026-11-24 recorder only, same as above: one more try with the same input when an LLM answer fails, and every try kept under `attempts` (raw answer for a failed one). Reason: on 2026-11-24 Claude's answer failed the frozen check (`시장 분석 대상이 입력과 다릅니다`: its market list did not match the input), so that day has no Claude judgment, and the raw answer was not kept to see why. The 2026-11-24 record is left as it is.

## Files

| Path | What |
| --- | --- |
| `record.py` | the daily run (also `--dry-run`, `--no-llm` for testing) |
| `frozen/` | strategy code exactly as recorded, with hashes |
| `records/` | one JSON per run day |
| `stamps/` | RFC 3161 query/replies and a summary per day |
| `PREREGISTRATION.md` / `.json` | the README exactly as stamped before the first record, with its SHA-256 and timestamps |
| `README.ko.md` | this README in Korean (the stamped English text above is the reference) |
| `설치.command` / `제거.command` | install / remove the weekday schedule on this Mac |

Not investment advice. No orders are placed.
