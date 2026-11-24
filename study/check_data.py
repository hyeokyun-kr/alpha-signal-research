"""Checks on the price table before any backtest.

  python3 study/check_data.py

1. Coverage: trading days per year, stocks per day, no duplicate (date, code).
2. Adjustment: daily return equals KRX's FLUC_RT (rounded to 0.01%) on every row.
3. Known event: Samsung Electronics 50:1 split (last pre-split trade 2018-04-27, first after 2018-05-04).
4. Overlap: raw OHLCV equal to the ledger's own price DB on every shared (date, code).
5. Benchmark: the cap-weighted KOSPI series (B3) against official KOSPI closes on the first trading day of
   each year (KRX index API, one call per date).
Writes study/results/data_checks.json.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'frozen'))
from fetch_krx import DATA  # noqa: E402
import providers  # noqa: E402

FORWARD_DB = Path.home() / 'Library' / 'Application Support' / 'alpha-signal-forward' / 'prices.sqlite3'
OUT = Path(__file__).resolve().parent / 'results' / 'data_checks.json'


def kospi_official(day: pd.Timestamp, key: str):
    req = urllib.request.Request(f'https://data-dbg.krx.co.kr/svc/apis/idx/kospi_dd_trd?basDd={day:%Y%m%d}',
                                 headers={'AUTH_KEY': key})
    rows = json.load(urllib.request.urlopen(req, timeout=30))['OutBlock_1']
    row = next((r for r in rows if r.get('IDX_NM') == '코스피'), None)
    return float(row['CLSPRC_IDX'].replace(',', '')) if row else None


def main():
    df = pd.read_parquet(DATA / 'prices.parquet')
    out = {}

    per_year = df.groupby(df['date'].dt.year)['date'].nunique()
    per_day = df.groupby('date')['code'].nunique()
    out['coverage'] = dict(rows=int(len(df)), codes=int(df['code'].nunique()), days=int(df['date'].nunique()),
                           first=str(df['date'].min().date()), last=str(df['date'].max().date()),
                           days_per_year={int(k): int(v) for k, v in per_year.items()},
                           stocks_per_day_min=int(per_day.min()), stocks_per_day_max=int(per_day.max()),
                           duplicates=int(df.duplicated(['date', 'code']).sum()),
                           reused_codes=int(df['code'].str.contains('#').sum()))

    ok = df['ret'].notna() & df['fluc_rt'].notna() & (df['code'] == df['code'].shift())
    diff = (100 * df.loc[ok, 'ret'] - df.loc[ok, 'fluc_rt']).abs()
    out['largest_daily_returns'] = dict(max=float(df['ret'].max()), min=float(df['ret'].min()),
                                        above_limit=int((df['ret'] > 0.301).sum()), below_minus_31pct=int((df['ret'] < -0.31).sum()))
    out['fluc_rt'] = dict(rows=int(ok.sum()), max_abs_diff_pp=float(diff.max()), over_0_006pp=int((diff > 0.006).sum()))

    s = df[(df['code'] == '005930') & df['date'].between('2018-04-20', '2018-05-10')]
    s = s[['date', 'close', 'change', 'ret', 'event_factor', 'adj_close']]
    out['samsung_split'] = dict(table=json.loads(s.assign(date=s['date'].dt.strftime('%Y-%m-%d')).to_json(orient='records')),
                                adj_close_jump=float(s['adj_close'].pct_change().abs().max()))

    con = sqlite3.connect(f'file:{FORWARD_DB}?mode=ro', uri=True)
    fwd = pd.read_sql("SELECT date, symbol AS code, open, high, low, close, volume FROM bars WHERE market='KR'", con,
                      parse_dates=['date'])
    con.close()
    m = fwd.merge(df[['date', 'code', 'open', 'high', 'low', 'close', 'volume']], on=['date', 'code'], suffixes=('_f', '_s'))
    bad = sum(int((m[c + '_f'] != m[c + '_s']).sum()) for c in ('open', 'high', 'low', 'close', 'volume'))
    out['overlap_with_ledger_db'] = dict(shared_rows=int(len(m)), ledger_rows=int(len(fwd)), mismatched_values=bad)

    kospi = df[df['board'] == 'KOSPI'].sort_values(['code', 'date'])
    kospi = kospi.assign(prev_cap=kospi.groupby('code')['mktcap'].shift()).dropna(subset=['prev_cap', 'ret'])
    b3 = (kospi['ret'] * kospi['prev_cap']).groupby(kospi['date']).sum() / kospi['prev_cap'].groupby(kospi['date']).sum()
    level = (1 + b3).cumprod()
    firsts = level.groupby(level.index.year).apply(lambda x: x.index[0])
    key = providers.key('KRX_API_KEY')
    rows = []
    for day in firsts:
        rows.append(dict(date=str(day.date()), official=kospi_official(day, key), b3=float(level[day])))
    for a, b in zip(rows, rows[1:]):
        if a['official'] and b['official']:
            b['official_return'] = b['official'] / a['official'] - 1
            b['b3_return'] = b['b3'] / a['b3'] - 1
    diffs = [abs(r['official_return'] - r['b3_return']) for r in rows if 'b3_return' in r]
    out['b3_vs_official_kospi'] = dict(years=rows, max_abs_annual_diff=max(diffs) if diffs else None)

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n')
    summary = {k: ({kk: vv for kk, vv in v.items() if kk not in ('table', 'years', 'days_per_year')} if isinstance(v, dict) else v)
               for k, v in out.items()}
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
