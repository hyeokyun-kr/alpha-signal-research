"""Daily forward record for the frozen alpha_signal strategy.

One run per Korean trading day, after KRX publishes the previous session's bars:
  1. append new KRX daily bars to a local price DB (outside the repo),
  2. compute the frozen rules (frozen/) on bars up to the last completed session,
  3. collect news and ask two LLMs for a judgment on the same watch list,
  4. write records/<run date>.json, get RFC 3161 timestamps for its SHA-256,
  5. commit and push (private repo until release).

Nothing here places orders. Outcomes are NOT computed here: they are measured later
from public KRX prices, starting at the open of the trading day AFTER the record time.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import traceback
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'frozen'))
import core  # noqa: E402  (frozen copy)
import daily_sync  # noqa: E402
import market_analysis  # noqa: E402
import providers  # noqa: E402
import research  # noqa: E402
import trade_planner  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
STATE = Path.home() / 'Library' / 'Application Support' / 'alpha-signal-forward'
DB_PATH = STATE / 'prices.sqlite3'
LOG = STATE / 'record.log'
APP_DB = Path('/Volumes/SAMSUMG_128/bkl/99_Extra/03_개인/01_주식/alpha_signal/data/real.sqlite3')
RECORD_VERSION = 'forward-record-v1-2026-11-23'
LLM_TARGETS = 5
MODELS = [providers.CLAUDE_MODEL, providers.OPENAI_MODEL]
TSAS = {'freetsa': 'https://freetsa.org/tsr', 'digicert': 'http://timestamp.digicert.com'}
NOREPLY = '25317564+hyeokyun-kr@users.noreply.github.com'
KEEP = ('market', 'symbol', 'name', 'date', 'close', 'ma20', 'ma60', 'momentum20', 'momentum60',
        'atr14', 'stop_pct', 'avg_value20', 'rank_value', 'eligible', 'price_eligible', 'reasons')


def log(message):
    STATE.mkdir(parents=True, exist_ok=True)
    line = f'{datetime.now(KST).isoformat(timespec="seconds")} {message}'
    print(line)
    with LOG.open('a', encoding='utf-8') as f:
        f.write(line + '\n')


def bootstrap_db():
    """First run only: copy bars from the app's DB (read-only) so 60-day signals exist."""
    if DB_PATH.exists():
        return
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = DB_PATH.with_suffix('.tmp')
    if tmp.exists():
        tmp.unlink()
    cols = 'date,market,symbol,name,open,high,low,close,volume,fx_krw,source'
    src = sqlite3.connect(f'file:{APP_DB}?mode=ro', uri=True)
    try:
        with core.connect(tmp) as db:
            db.executemany(f'INSERT INTO bars({cols}) VALUES ({",".join("?" * 11)})',
                           src.execute(f'SELECT {cols} FROM bars'))
    finally:
        src.close()
    tmp.rename(DB_PATH)
    log(f'bootstrap: copied bars from {APP_DB.name}')


def round_floats(value):
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {k: round_floats(v) for k, v in value.items()}
    if isinstance(value, list):
        return [round_floats(v) for v in value]
    return value


def compact(s):
    return round_floats({k: s.get(k) for k in KEEP if k in s})


def message_hex(reply_text):
    """The hashed message inside `openssl ts -reply -text` (hex dump lines after 'Message data:')."""
    import re
    out, inside = [], False
    for line in reply_text.splitlines():
        if line.strip().startswith('Message data:'):
            inside = True
            continue
        if inside:
            m = re.match(r'\s+[0-9a-f]{4} - (.*?)\s{2,}', line + '  ')
            if not m:
                break
            out.extend(re.findall(r'[0-9a-f]{2}', m.group(1)))
    return ''.join(out)


def timestamp(data: bytes, base: Path):
    """RFC 3161 timestamps of SHA-256(data) from two independent TSAs. Only the hash leaves this Mac."""
    openssl = shutil.which('openssl') or '/usr/local/bin/openssl'
    digest = hashlib.sha256(data).hexdigest()
    query = base.with_suffix('.tsq')
    subprocess.run([openssl, 'ts', '-query', '-digest', digest, '-sha256', '-cert', '-out', str(query)],
                   check=True, capture_output=True)
    results = {}
    for name, url in TSAS.items():
        try:
            req = urllib.request.Request(url, data=query.read_bytes(),
                                         headers={'Content-Type': 'application/timestamp-query'})
            with urllib.request.urlopen(req, timeout=30) as r:
                reply = r.read(200_000)
            path = base.parent / f'{base.name}.{name}.tsr'
            path.write_bytes(reply)
            text = subprocess.run([openssl, 'ts', '-reply', '-in', str(path), '-text'],
                                  check=True, capture_output=True, text=True).stdout
            granted = 'Status: Granted' in text
            stamped = next((l.split(':', 1)[1].strip() for l in text.splitlines() if l.startswith('Time stamp:')), None)
            results[name] = dict(file=path.name, granted=granted, time=stamped,
                                 imprint_matches=message_hex(text) == digest)
        except Exception as exc:  # one TSA failing must not stop the record
            results[name] = dict(error=type(exc).__name__ + ': ' + str(exc)[:200])
    return digest, results


def git(*args, cwd=ROOT):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def run(dry_run=False, no_llm=False, out_dir=None):
    now = datetime.now(KST)
    run_day = now.date()
    if run_day.weekday() >= 5:
        log('weekend: nothing to do')
        return 'weekend'
    out_dir = Path(out_dir) if out_dir else ROOT / 'records'
    record_path = out_dir / f'{run_day.isoformat()}.json'
    if record_path.exists():
        log(f'{record_path.name} exists: done for today')
        return 'done'

    bootstrap_db()
    sync = daily_sync._collect(str(DB_PATH))
    if sync.get('state') != 'done':
        log(f'KRX sync not ready: {sync.get("message")}')
        return 'not-ready'
    with core.connect(DB_PATH) as db:
        as_of = daily_sync.last_date(db)
    previous = sorted(p for p in (ROOT / 'records').glob('20*.json') if p.name < record_path.name)
    if previous and not dry_run:
        last = json.loads(previous[-1].read_text(encoding='utf-8'))
        if last['as_of'] == as_of:
            log(f'as_of {as_of} unchanged since {previous[-1].name} (holiday?): no new record')
            return 'unchanged'
    expected = run_day - timedelta(days=1)
    while expected.weekday() >= 5:
        expected -= timedelta(days=1)

    with core.connect(DB_PATH) as db:
        rows = core.all_bars(db)
        candidates = research.paper_candidates(db, rows)
        context = research.cached_context(db, rows)
        watch = trade_planner.shortlist(candidates, 6)
        # Research arm (fixed before the first record): the LLMs judge the top LLM_TARGETS stocks that pass the
        # stock-level rules, ranked by the frozen rank_value, even when the market switch blocks entries.
        # The app alone would send 0 stocks while the market is weak, leaving nothing to evaluate.
        targets = [s['symbol'] for s in candidates if s.get('price_eligible')][:LLM_TARGETS]
        news_bundle, reviews = None, {}
        if not no_llm:
            try:
                news_bundle = market_analysis.collect(db, 'KR', targets or None)
            except Exception as exc:
                news_bundle = dict(error=type(exc).__name__ + ': ' + str(exc)[:300])
            for model in MODELS:
                if 'error' in news_bundle:
                    reviews[model] = dict(error='news collection failed')
                    continue
                try:
                    reviews[model] = market_analysis.analyze(news_bundle, model)
                except Exception as exc:
                    reviews[model] = dict(error=type(exc).__name__ + ': ' + str(exc)[:300])

    entries = [s for s in candidates if s['eligible']]
    price_ok = [s for s in candidates if s.get('price_eligible')]
    frozen = json.loads((ROOT / 'frozen' / 'FROZEN.json').read_text(encoding='utf-8'))
    record = dict(
        record_version=RECORD_VERSION,
        created_at=now.isoformat(timespec='seconds'),
        created_at_utc=now.astimezone(timezone.utc).isoformat(timespec='seconds'),
        run_day=run_day.isoformat(),
        as_of=as_of,
        expected_last_session=expected.isoformat(),
        evaluation_rule=('Outcomes start at the OPEN of the first KRX session after created_at '
                         '(not the as_of close), so nothing that moved prices before the record counts.'),
        strategy=dict(engine=core.ENGINE_VERSION, research=research.VERSION, news=market_analysis.VERSION,
                      planner=trade_planner.VERSION, policy=core.policy(), rules=research.RULES,
                      frozen_sha256=frozen['sha256']),
        data=dict(source=daily_sync.SOURCE, bars=len(rows), symbols_with_signal=len(candidates),
                  sync_added=sync.get('added'), sync_empty=sync.get('empty')),
        market_context=round_floats(context),
        counts=dict(price_eligible=len(price_ok), entries_after_market_rule=len(entries), watchlist=len(watch),
                    llm_targets=len(targets)),
        llm_targets=dict(rule=(f'top {LLM_TARGETS} stocks with price_eligible=True by frozen rank order; '
                               'if none, market-only review'), symbols=targets),
        entries_after_market_rule=[compact(s) for s in entries],
        price_eligible=[compact(s) for s in price_ok],
        watchlist=round_floats([{k: v for k, v in w.items() if k != 'chart'} for w in watch]),
        news=None if news_bundle is None else round_floats(
            {k: news_bundle.get(k) for k in ('created_at', 'candidates', 'items', 'queries', 'errors', 'complete',
                                             'coverage', 'error')}),
        llm_reviews={m: round_floats({k: r.get(k) for k in ('provider', 'model', 'requested_model', 'created_at',
                                                           'markets', 'candidates', 'input_sha256', 'usage', 'error')})
                     for m, r in reviews.items()},
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(record, ensure_ascii=False, indent=1, sort_keys=False) + '\n').encode('utf-8')
    record_path.write_bytes(data)
    log(f'wrote {record_path.name}: as_of {as_of}, entries {len(entries)}, watch {len(watch)}, '
        f'llm {[m for m, r in reviews.items() if "error" not in r]}')
    if dry_run:
        return 'dry-run'

    stamp_base = ROOT / 'stamps' / run_day.isoformat()
    digest, stamps = timestamp(data, stamp_base)
    manifest = dict(record=record_path.name, sha256=digest, stamped=stamps)
    (ROOT / 'stamps' / f'{run_day.isoformat()}.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    log(f'timestamps: { {k: v.get("time") or v.get("error") for k, v in stamps.items()} }')

    git('add', f'records/{record_path.name}', f'stamps/{run_day.isoformat()}*')
    git('-c', 'user.name=Hyeok Yun', '-c', f'user.email={NOREPLY}', 'commit', '-q', '-m',
        f'Forward record {run_day.isoformat()} (as of {as_of})')
    try:
        git('push', '-q', 'origin', 'HEAD')
        log('pushed')
    except subprocess.CalledProcessError as exc:
        log(f'push failed (will go with the next push): {exc.stderr.strip()[:200]}')
    return 'recorded'


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dry-run', action='store_true', help='no timestamp, no git; write to --out-dir')
    ap.add_argument('--no-llm', action='store_true', help='skip news and LLM calls (testing only)')
    ap.add_argument('--out-dir', help='record folder (default: records/)')
    args = ap.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / 'run.lock', 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log('another run is in progress')
            return
        try:
            run(args.dry_run, args.no_llm, args.out_dir)
        except Exception:
            log('ERROR ' + traceback.format_exc().replace('\n', ' | ')[:2000])
            raise


if __name__ == '__main__':
    main()
