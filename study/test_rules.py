"""study/rules.py must reproduce the frozen app code.

  python3 study/test_rules.py

1. Ledger records: for each records/*.json, the rules on the local forward price DB up to the record's
   `as_of` give the same price_eligible stocks, rank values and market context as the record.
2. Market filter on every date in the forward price DB: same as frozen research.market_snapshot.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'frozen'))
sys.path.insert(0, str(ROOT / 'study'))
import research  # noqa: E402  (frozen)
import rules  # noqa: E402

DB = Path.home() / 'Library' / 'Application Support' / 'alpha-signal-forward' / 'prices.sqlite3'


def forward_bars() -> pd.DataFrame:
    con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True)
    df = pd.read_sql("SELECT date, symbol AS code, open, high, low, close, volume FROM bars WHERE market='KR'", con,
                     parse_dates=['date'])
    con.close()
    return df


def check_records(bars):
    failures = []
    for path in sorted((ROOT / 'records').glob('20*.json')):
        rec = json.loads(path.read_text(encoding='utf-8'))
        as_of, run_day = pd.Timestamp(rec['as_of']), date.fromisoformat(rec['run_day'])
        df, ctx = rules.run(bars[bars['date'] <= as_of])
        last = df.groupby('code').tail(1)
        last = last[[(run_day - d.date()).days <= 7 for d in last['date']]]  # the app's 7-day staleness rule
        mine = last[last['price_eligible']].set_index('code')['rank_value']
        theirs = {s['symbol']: s['rank_value'] for s in rec['price_eligible']}
        if set(mine.index) != set(theirs):
            failures.append(f'{path.name}: price_eligible differs: only mine {sorted(set(mine.index) - set(theirs))}, '
                            f'only record {sorted(set(theirs) - set(mine.index))}')
        for code, value in theirs.items():
            if code in mine.index and abs(mine[code] - value) > 1e-5 * max(1, abs(value)):
                failures.append(f'{path.name}: rank_value {code} {mine[code]} vs {value}')
        order = list(mine.sort_values(ascending=False).index[:5])
        if order != rec['llm_targets']['symbols']:
            failures.append(f'{path.name}: top 5 {order} vs record {rec["llm_targets"]["symbols"]}')
        m = rec['market_context'][rec['run_day']]['KR']
        c = ctx.loc[as_of]
        if (int(c['sample']) != m['sample'] or abs(c['breadth'] - m['above_ma60_fraction']) > 1e-6
                or abs(c['momentum'] - m['median_momentum20']) > 1e-6 or bool(c['allow_entries']) != m['allow_entries']):
            failures.append(f'{path.name}: market context {dict(c)} vs {m}')
        print(f'{path.name}: {len(theirs)} price_eligible, top 5 {order}')
    return failures


def check_market_series(bars):
    _, ctx = rules.run(bars)
    rows = bars.sort_values(['date', 'code']).to_dict('records')
    days = defaultdict(list)
    for r in rows:
        r.update(market='KR', fx_krw=1, date=r['date'].strftime('%Y-%m-%d'))  # the app keeps dates as text
        days[r['date']].append(r)
    history, failures, n = defaultdict(lambda: deque(maxlen=61)), [], 0
    for day in sorted(days):
        for r in days[day]:
            history[('KR', r['code'])].append(r)
        snap = research.market_snapshot(history).get('KR')
        if not snap or pd.Timestamp(day) not in ctx.index:
            continue
        c = ctx.loc[pd.Timestamp(day)]
        n += 1
        if (int(c['sample']) != snap['sample'] or abs(c['breadth'] - snap['above_ma60_fraction']) > 1e-9
                or abs(c['momentum'] - snap['median_momentum20']) > 1e-9 or bool(c['allow_entries']) != snap['allow_entries']):
            failures.append(f'{day}: {dict(c)} vs {snap}')
    print(f'market filter: {n} dates compared')
    return failures


if __name__ == '__main__':
    bars = forward_bars()
    failures = check_records(bars) + check_market_series(bars)
    print('FAIL\n' + '\n'.join(failures[:20]) if failures else 'all checks passed')
    sys.exit(1 if failures else 0)
