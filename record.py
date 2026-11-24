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
import platform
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
# Per-computer state (the price DB is rebuilt from KRX on a new computer; records live in this repo on the USB).
STATE = Path.home() / 'Library' / 'Application Support' / 'alpha-signal-forward'
DB_PATH = STATE / 'prices.sqlite3'
LOG = STATE / 'record.log'
BOOTSTRAP_WEEKDAYS = 100  # signals need 61 sessions; ~100 weekdays covers holidays with room to spare
RECORD_VERSION = 'forward-record-v1-2026-11-23'
LLM_TARGETS = 5
# Recorder only (2026-11-24): one more try on the same input when an LLM answer fails; every attempt is recorded.
LLM_RETRIES = 1
RAW_TEXT_LIMIT = 30000  # characters of a failed answer kept in the record (past answers: ~2-8k)
MODELS = [providers.CLAUDE_MODEL, providers.OPENAI_MODEL]
# system_ca: the TSA chains to a root in macOS's /etc/ssl/cert.pem, so openssl can verify it with no download.
TSAS = {'freetsa': dict(url='https://freetsa.org/tsr', system_ca=False),
        'digicert': dict(url='http://timestamp.digicert.com', system_ca=True)}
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
    """First run on a computer: fetch the last BOOTSTRAP_WEEKDAYS weekdays of KRX bars into a new local DB.

    Signals use only the last 61 sessions, so a computer with 100 weekdays of history computes the same
    record as one with a year of history. Built in a temp file and renamed, so an interrupted run restarts cleanly.
    """
    if DB_PATH.exists():
        return
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = DB_PATH.with_name('prices.building.sqlite3')
    if tmp.exists():
        tmp.unlink()
    day, days = date.today() - timedelta(days=1), []
    while len(days) < BOOTSTRAP_WEEKDAYS:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= timedelta(days=1)
    log(f'bootstrap: fetching {len(days)} weekdays of KRX bars (first run on this computer, a few minutes)')
    added = 0
    for d in sorted(days):
        try:
            text, _ = providers.krx_csv(d)
        except ValueError as exc:
            if daily_sync.NO_DATA in str(exc):
                continue  # holiday
            raise
        with core.connect(tmp) as db:
            core.import_csv(db, text, daily_sync.SOURCE)
        added += 1
    tmp.rename(DB_PATH)
    log(f'bootstrap: {added} sessions stored')


def sync_until_current():
    """Fetch every due KRX day (daily_sync does at most 60 per call). Returns (state, message, added, empty)."""
    added, empty = [], []
    for _ in range(20):
        sync = daily_sync._collect(str(DB_PATH))
        if sync.get('state') != 'done':
            return 'error', sync.get('message'), added, empty
        added += sync.get('added') or []
        empty += sync.get('empty') or []
        with core.connect(DB_PATH) as db:
            remaining = [d for d in daily_sync.due_days(db) if d not in empty]
        if not remaining:
            return 'done', None, added, empty
    return 'error', 'too many due days', added, empty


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


def timestamp_query(digest: bytes) -> bytes:
    """DER TimeStampReq (RFC 3161): version 1, SHA-256 imprint, certReq TRUE. Built here so no openssl is needed."""
    algorithm = bytes.fromhex('300d06096086480165030402010500')  # AlgorithmIdentifier sha256, NULL params
    imprint = b'\x30\x31' + algorithm + b'\x04\x20' + digest
    body = b'\x02\x01\x01' + imprint + b'\x01\x01\xff'
    return b'\x30' + bytes([len(body)]) + body


def read_reply(reply: bytes, digest: bytes):
    """Minimal TimeStampResp check: PKIStatus granted, our hash inside the token, and genTime (UTC)."""
    import re

    def header(i):  # -> (value start, value end) for the DER element at i
        n = reply[i + 1]
        if n < 0x80:
            return i + 2, i + 2 + n
        k = n & 0x7f
        size = int.from_bytes(reply[i + 2:i + 2 + k], 'big')
        return i + 2 + k, i + 2 + k + size

    outer, _ = header(0)          # TimeStampResp SEQUENCE
    info, _ = header(outer)       # PKIStatusInfo SEQUENCE
    v0, v1 = header(info)         # status INTEGER
    status = int.from_bytes(reply[v0:v1], 'big')
    at = reply.find(digest)
    gen = re.search(rb'\x18[\x0f-\x20](\d{14}(?:\.\d{1,6})?Z)', reply[at:]) if at >= 0 else None
    time = None
    if gen:
        g = gen.group(1).decode()
        time = f'{g[0:4]}-{g[4:6]}-{g[6:8]}T{g[8:10]}:{g[10:12]}:{g[12:]}'
    return dict(granted=status in (0, 1), imprint_matches=at >= 0, time=time)


def timestamp(data: bytes, base: Path):
    """RFC 3161 timestamps of SHA-256(data) from two independent TSAs. Only the hash leaves this computer."""
    digest = hashlib.sha256(data).digest()
    query = timestamp_query(digest)
    base.with_suffix('.tsq').write_bytes(query)
    openssl = shutil.which('openssl')
    results = {}
    for name, tsa in TSAS.items():
        try:
            req = urllib.request.Request(tsa['url'], data=query, headers={'Content-Type': 'application/timestamp-query'})
            with urllib.request.urlopen(req, timeout=30) as r:
                reply = r.read(200_000)
            path = base.parent / f'{base.name}.{name}.tsr'
            path.write_bytes(reply)
            result = dict(file=path.name, **read_reply(reply, digest))
            if tsa['system_ca'] and openssl and Path('/etc/ssl/cert.pem').exists():
                v = subprocess.run([openssl, 'ts', '-verify', '-digest', digest.hex(), '-in', str(path),
                                    '-CAfile', '/etc/ssl/cert.pem'], capture_output=True, text=True)
                result['chain_verified'] = 'Verification: OK' in (v.stdout + v.stderr)
            results[name] = result
        except Exception as exc:  # one TSA failing must not stop the record
            results[name] = dict(error=type(exc).__name__ + ': ' + str(exc)[:200])
    return digest.hex(), results


def analyze_with_attempts(news_bundle, model):
    """The frozen market_analysis.analyze, tried up to 1 + LLM_RETRIES times on the same input.

    The frozen code throws the model's answer away when it fails its checks, so each call to the
    model is captured here and every attempt is kept in the record (failed ones with the raw answer).
    """
    attempts, real_ask = [], providers.ask
    for n in range(1, 2 + LLM_RETRIES):
        seen = {}

        def ask(*args, **kwargs):
            seen['response'] = real_ask(*args, **kwargs)
            return seen['response']

        providers.ask = ask  # market_analysis calls providers.ask on this same module
        try:
            result = market_analysis.analyze(news_bundle, model)
        except Exception as exc:
            r = seen.get('response') or {}
            attempts.append(dict(attempt=n, error=type(exc).__name__ + ': ' + str(exc)[:300],
                                 complete=r.get('complete'), refused=r.get('refused'), truncated=r.get('truncated'),
                                 usage=r.get('usage'), raw_text=(r.get('text') or '')[:RAW_TEXT_LIMIT] or None))
            continue
        finally:
            providers.ask = real_ask
        attempts.append(dict(attempt=n, error=None, usage=result.get('usage')))
        return {**result, 'attempts': attempts}
    return dict(error=attempts[-1]['error'], attempts=attempts)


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
    state, message, added, empty = sync_until_current()
    if state != 'done':
        log(f'KRX sync not ready: {message}')
        return 'not-ready'
    sync = dict(added=added, empty=empty)
    with core.connect(DB_PATH) as db:
        as_of = daily_sync.last_date(db)
    previous = sorted(p for p in (ROOT / 'records').glob('20*.json') if p.name < record_path.name)
    if previous and not dry_run:
        last = json.loads(previous[-1].read_text(encoding='utf-8'))
        if as_of < last['as_of']:
            log(f'ERROR local price DB ({as_of}) is behind {previous[-1].name} ({last["as_of"]}): no record')
            return 'stale-db'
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
                reviews[model] = analyze_with_attempts(news_bundle, model)

    entries = [s for s in candidates if s['eligible']]
    price_ok = [s for s in candidates if s.get('price_eligible')]
    frozen = json.loads((ROOT / 'frozen' / 'FROZEN.json').read_text(encoding='utf-8'))
    record = dict(
        record_version=RECORD_VERSION,
        created_at=now.isoformat(timespec='seconds'),
        created_at_utc=now.astimezone(timezone.utc).isoformat(timespec='seconds'),
        run_day=run_day.isoformat(),
        runner=hashlib.sha256(platform.node().encode()).hexdigest()[:8],  # which computer ran it, not its name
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
                                                           'markets', 'candidates', 'input_sha256', 'usage', 'error',
                                                           'attempts')})
                     for m, r in reviews.items()},
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(record, ensure_ascii=False, indent=1, sort_keys=False) + '\n').encode('utf-8')
    partial = record_path.with_name(record_path.name + '.partial')  # not *.json, so a cut-off write is never a record
    partial.write_bytes(data)
    os.replace(partial, record_path)
    log(f'wrote {record_path.name}: as_of {as_of}, entries {len(entries)}, watch {len(watch)}, '
        f'llm {[m for m, r in reviews.items() if "error" not in r]}, '
        f'attempts { {m: len(r.get("attempts") or []) for m, r in reviews.items()} }')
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


def check():
    """Setup check for this computer (used by 설치.command). Prints one line per item; returns True if all OK."""
    ok = True

    def item(name, good, detail=''):
        nonlocal ok
        ok = ok and good
        print(('OK   ' if good else 'FAIL ') + name + (f' — {detail}' if detail else ''))

    item('Python 3.9+', sys.version_info >= (3, 9), sys.version.split()[0])
    try:
        names = set(providers.key_module().available())
    except Exception as exc:
        names = set()
        item('API key file on USB', False, str(exc)[:120])
    for k in ('KRX_API_KEY', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'NAVER_CLIENT_ID', 'NAVER_CLIENT_SECRET',
              'NAVER_SEARCH_PROVIDER'):
        item(k, k in names)
    STATE.mkdir(parents=True, exist_ok=True)
    item('local state folder', os.access(STATE, os.W_OK), str(STATE))
    item('price DB on this computer', DB_PATH.exists(), 'built from KRX on the first run if missing')
    r = subprocess.run(['git', 'ls-remote', 'origin', 'HEAD'], cwd=ROOT, capture_output=True, text=True)
    item('GitHub push access', r.returncode == 0,
         'run: gh auth login --hostname github.com --git-protocol https --web && gh auth setup-git'
         if r.returncode else '')
    print(('OK   ' if shutil.which('openssl') else 'SKIP ') + 'openssl (optional: DigiCert chain check)')
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dry-run', action='store_true', help='no timestamp, no git; write to --out-dir')
    ap.add_argument('--no-llm', action='store_true', help='skip news and LLM calls (testing only)')
    ap.add_argument('--out-dir', help='record folder (default: records/)')
    ap.add_argument('--check', action='store_true', help='check this computer\'s setup and exit')
    args = ap.parse_args()
    if args.check:
        sys.exit(0 if check() else 1)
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
