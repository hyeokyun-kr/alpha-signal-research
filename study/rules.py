"""The alpha_signal rules (engine ai-dual-2026-11-02), rewritten as plain vectorised functions.

Same results as frozen/core.signal, frozen/research.stock_rule and frozen/research.market_snapshot
(tested in test_rules.py against the ledger records). Like the app, signals are computed on prices as
traded (not adjusted) and on the days a stock actually traded; returns are measured elsewhere on
adjusted prices.

Input: one row per stock and traded day with columns date, code, open, high, low, close, volume.
Every window below counts the stock's own traded rows, not calendar days, exactly as the app does.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Values from the app. Comments say what each one does and why it is there.
MIN_HISTORY = 61            # 60-day average and 60-day return need 61 closes
LIQUIDITY_KRW = 1e9         # 20-day average traded value; below this, costs and price impact dominate
MAX_STOP = 0.12             # stop width above 12% means one trade risks too much of its position
MIN_STOP = 0.04             # stop is never tighter than 4%: tighter stops are hit by ordinary noise
STOP_ATR = 2.0              # stop at 2 average true ranges: the usual volatility-scaled stop
MAX_EXTENSION_ATR = 2.0     # skip stocks more than 2 ATR above their 20-day average: chasing a spike
GAP_BREAK = 0.30            # KRX daily limit is ±30%, so a larger open gap means a split or a data break
MAX_OPEN_GAP = 0.03         # at entry, skip if the next open is >3% from the signal close: the signal is stale
MARKET_MIN_SAMPLE = 100     # market breadth needs enough liquid stocks to mean anything
MARKET_MIN_BREADTH = 0.5    # at least half of liquid stocks above their 60-day average: an up-trending market
MARKET_MIN_MOMENTUM = 0.0   # and their median 20-day return positive


def features(bars: pd.DataFrame) -> pd.DataFrame:
    """Per stock and day: averages, returns, ATR, stop width, liquidity, gap flag, rank."""
    df = bars.sort_values(['code', 'date'], kind='mergesort').reset_index(drop=True)
    g = df.groupby('code', sort=False)
    close, prev_close = df['close'], g['close'].shift()
    df['n'] = g.cumcount() + 1
    df['ma20'] = g['close'].transform(lambda s: s.rolling(20).mean())
    df['ma60'] = g['close'].transform(lambda s: s.rolling(60).mean())
    df['mom20'] = close / g['close'].shift(20) - 1
    df['mom60'] = close / g['close'].shift(60) - 1
    true_range = pd.concat([df['high'] - df['low'], (df['high'] - prev_close).abs(),
                            (df['low'] - prev_close).abs()], axis=1).max(axis=1, skipna=False)
    df['atr14'] = true_range.groupby(df['code'], sort=False).transform(lambda s: s.rolling(14).mean())
    df['stop_pct'] = np.maximum(MIN_STOP, STOP_ATR * df['atr14'] / close)
    df['avg_value20'] = (close * df['volume']).groupby(df['code'], sort=False).transform(lambda s: s.rolling(20).mean())
    gap = ((df['open'] / prev_close - 1).abs() > GAP_BREAK).astype(float)
    df['gap_break60'] = gap.groupby(df['code'], sort=False).transform(lambda s: s.rolling(60).max()) > 0
    # Rank only: 60-day return weighted more than 20-day, per unit of daily range (ATR / price).
    df['rank_value'] = (0.6 * df['mom60'] + 0.4 * df['mom20']) / np.maximum(df['atr14'] / close, 1e-6)
    return df


def stock_rules(df: pd.DataFrame) -> pd.DataFrame:
    """`signal_ok`: core.signal's conditions. `price_eligible`: plus the v2 stock checks."""
    full = df['n'] >= MIN_HISTORY
    trend = (df['close'] > df['ma20']) & (df['ma20'] > df['ma60'])     # price above a rising average stack
    momentum = (df['mom20'] > 0) & (df['mom60'] > 0)                   # positive over one and three months
    risk = df['stop_pct'] <= MAX_STOP
    liquid = df['avg_value20'] >= LIQUIDITY_KRW
    df['signal_ok'] = full & trend & momentum & risk & liquid
    not_extended = (df['close'] - df['ma20']) <= MAX_EXTENSION_ATR * df['atr14']
    df['price_eligible'] = df['signal_ok'] & (df['atr14'] > 0) & ~df['gap_break60'] & not_extended
    return df


def market_context(df: pd.DataFrame) -> pd.DataFrame:
    """Per date, from stocks that traded that day with a full window, liquid and without gap breaks."""
    pool = df[(df['n'] >= MIN_HISTORY) & (df['avg_value20'] >= LIQUIDITY_KRW) & ~df['gap_break60']]
    out = pool.groupby('date').agg(sample=('code', 'size'),
                                   breadth=('close', lambda s: (s > pool.loc[s.index, 'ma60']).mean()),
                                   momentum=('mom20', 'median'))
    out['allow_entries'] = ((out['sample'] >= MARKET_MIN_SAMPLE) & (out['breadth'] >= MARKET_MIN_BREADTH)
                            & (out['momentum'] > MARKET_MIN_MOMENTUM))
    return out


def run(bars: pd.DataFrame):
    """Bars as traded -> (per-stock frame with rules, per-date market context)."""
    df = stock_rules(features(bars))
    return df, market_context(df)
