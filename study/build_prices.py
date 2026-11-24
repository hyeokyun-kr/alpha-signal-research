"""Turn the raw KRX answers into one adjusted daily price table.

  python3 study/build_prices.py

Reads DATA/raw/<board>/<year>/*.json.gz (see fetch_krx.py) and writes DATA/prices.parquet with one row per
stock and trading day.

Adjustment. KRX prices are as traded. On a split or other corporate action KRX resets the base price, and
CMPPREVDD_PRC is the change from that base, so the day's return is
    ret = close / (close - change) - 1
whether or not there was an event. Adjusted prices are the cumulative product of (1 + ret), scaled so the
latest adjusted close equals the latest traded close; open, high and low get the same daily factor.
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_krx import DATA  # noqa: E402

FIELDS = {'ISU_CD': 'code', 'ISU_NM': 'name', 'TDD_OPNPRC': 'open', 'TDD_HGPRC': 'high', 'TDD_LWPRC': 'low',
          'TDD_CLSPRC': 'close', 'CMPPREVDD_PRC': 'change', 'FLUC_RT': 'fluc_rt', 'ACC_TRDVOL': 'volume',
          'ACC_TRDVAL': 'value', 'MKTCAP': 'mktcap', 'LIST_SHRS': 'shares', 'SECT_TP_NM': 'section'}
NUMERIC = ['open', 'high', 'low', 'close', 'change', 'fluc_rt', 'volume', 'value', 'mktcap', 'shares']


def read_raw() -> pd.DataFrame:
    frames = []
    for board in ('KOSPI', 'KOSDAQ'):
        for f in sorted((DATA / 'raw' / board).glob('*/*.json.gz')):
            rows = json.loads(gzip.decompress(f.read_bytes()))['OutBlock_1']
            if not rows:
                continue
            df = pd.DataFrame(rows)[list(FIELDS)].rename(columns=FIELDS)
            df.insert(0, 'board', board)
            df.insert(0, 'date', pd.Timestamp(f.name[:8]))
            frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    for c in NUMERIC:
        df[c] = pd.to_numeric(df[c].astype(str).str.replace(',', '', regex=False).replace({'-': None, '': None}),
                              errors='coerce')
    return df


REUSE_GAP_DAYS = 365   # a code that reappears after a year without rows is treated as a new listing
# KRX's daily limit is +30% of the base price; with tick rounding no normal day closes above +30.05%.
# A larger rise (217 rows in 2010-2026: re-listings after consolidations, placeholder prices) means the base
# was not adjusted, so it is not a return anyone earned: the series is cut there and starts again as a new
# code. Large falls are kept as real losses (e.g. liquidation trading before a delisting).
MAX_UP = 0.301


def adjust(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values(['code', 'date'], kind='mergesort').reset_index(drop=True)
    same = df['code'] == df['code'].shift()
    gap = df['date'].diff().dt.days.where(same)
    base0 = df['close'] - df['change']
    up = (base0 > 0) & (df['close'] / base0 - 1 > MAX_UP) & same
    era = ((gap > REUSE_GAP_DAYS) | up).groupby(df['code']).cumsum()
    df['code'] = df['code'].where(era == 0, df['code'] + '#' + (era + 1).astype(str))
    base = df['close'] - df['change']
    ret = np.where((base > 0) & (df['close'] > 0), df['close'] / base - 1, np.nan)
    first = df['code'] != df['code'].shift()
    ret[first.to_numpy()] = 0.0                    # first row of a code: no previous price
    df['ret'] = ret
    # Corporate-action factor: base price vs previous traded close (1 when nothing happened).
    prev_close = df['close'].shift().where(~first)
    df['event_factor'] = (base / prev_close).where(~first & (prev_close > 0))
    growth = (1 + df['ret'].fillna(0)).groupby(df['code']).cumprod()
    # Scale so the adjusted close equals the traded close on the code's last row with a positive close.
    valid = df['close'] > 0
    anchor_close = df['close'].where(valid).groupby(df['code']).transform('last')
    anchor_growth = growth.where(valid).groupby(df['code']).transform('last')
    df['adj_close'] = (growth / anchor_growth * anchor_close).where(valid)
    k = (df['adj_close'] / df['close']).where(df['close'] > 0)
    for c in ('open', 'high', 'low'):
        df['adj_' + c] = (df[c] * k).where(df[c] > 0)
    df['traded'] = (df['volume'] > 0) & (df['open'] > 0)
    return df


def main():
    df = adjust(read_raw())
    out = DATA / 'prices.parquet'
    (DATA / 'features.parquet').unlink(missing_ok=True)   # derived from the old prices: rebuild
    df.to_parquet(out, index=False)
    days = df['date'].nunique()
    print(f'{len(df):,} rows, {df["code"].nunique():,} codes, {days:,} trading days '
          f'{df["date"].min():%Y-%m-%d}..{df["date"].max():%Y-%m-%d} -> {out}')


if __name__ == '__main__':
    main()
