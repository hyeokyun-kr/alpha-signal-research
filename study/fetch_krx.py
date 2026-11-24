"""Download raw KRX daily trading data for every stock, every weekday, from 2010 on.

  python3 study/fetch_krx.py [--start 2010-01-04] [--end YYYY-MM-DD]

One KRX OPEN API call per board (KOSPI `stk_bydd_trd`, KOSDAQ `ksq_bydd_trd`) per weekday. Each answer is
saved unchanged as gzip JSON under DATA/raw/<board>/<year>/<yyyymmdd>.json.gz, including empty answers
(holidays), so a finished day is never requested again and the run can stop and resume at any point.
The lists are per date, so delisted companies are included: no survivorship bias.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'frozen'))
import providers  # noqa: E402  (only for the shared key lookup)

DATA = Path.home() / 'Library' / 'Application Support' / 'alpha-signal-study'
BOARDS = {'KOSPI': 'stk_bydd_trd', 'KOSDAQ': 'ksq_bydd_trd'}
URL = 'https://data-dbg.krx.co.kr/svc/apis/sto/{api}?basDd={day}'
PAUSE = 0.25        # seconds between calls
TRIES = 4           # per call, with growing waits
LOG = DATA / 'fetch.log'


def log(msg):
    DATA.mkdir(parents=True, exist_ok=True)
    line = f'{datetime.now().isoformat(timespec="seconds")} {msg}'
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def path_for(board, day: date) -> Path:
    return DATA / 'raw' / board / str(day.year) / f'{day:%Y%m%d}.json.gz'


def get(api, day: date, key):
    req = urllib.request.Request(URL.format(api=api, day=f'{day:%Y%m%d}'), headers={'AUTH_KEY': key})
    last = None
    for i in range(TRIES):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
            data = json.loads(raw)
            if not isinstance(data, dict) or 'OutBlock_1' not in data:
                raise ValueError(f'unexpected answer: {str(data)[:200]}')
            return raw
        except urllib.error.HTTPError as exc:  # never log the URL or headers: the key is in a header
            last = f'HTTP {exc.code}'
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last = type(exc).__name__ + ': ' + str(exc)[:200]
        time.sleep(5 * 2 ** i)
    raise RuntimeError(f'{api} {day}: {last}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--start', default='2010-01-04')
    ap.add_argument('--end', default=(date.today() - timedelta(days=1)).isoformat())
    args = ap.parse_args()
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    key = providers.key('KRX_API_KEY')
    days = [start + timedelta(n) for n in range((end - start).days + 1)]
    days = [d for d in days if d.weekday() < 5]
    todo = [(b, d) for d in days for b in BOARDS if not path_for(b, d).exists()]
    log(f'{len(days)} weekdays {start}..{end}; {len(todo)} calls to make')
    done = 0
    for board, day in todo:
        raw = get(BOARDS[board], day, key)
        p = path_for(board, day)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.partial')
        tmp.write_bytes(gzip.compress(raw))
        tmp.replace(p)
        done += 1
        if done % 200 == 0:
            log(f'{done}/{len(todo)} calls, at {board} {day}')
        time.sleep(PAUSE)
    log(f'finished: {done} calls')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        log(f'stopped: {exc}')
        sys.exit(1)
