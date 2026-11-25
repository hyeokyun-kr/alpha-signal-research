"""The app's complete trading rules on adjusted prices: frozen engine, same as app_backtest.py, but the
bars are adjusted for corporate actions first (the fix made in the app on 2026-11-25, `core.adjust_rows`).

  python3 study/app_backtest_adjusted.py selection
  python3 study/app_backtest_adjusted.py holdout

Adjusting changes more than the profit of the trades that spanned an event: signals, the 20-day trend exit
and the trailing stop all see continuous prices, so the trades themselves change. This replaces the
approximate "corrected" figures of app_corporate_actions.py.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app_backtest as ab  # noqa: E402  (frozen engine, windows, summary)
import core  # noqa: E402  (frozen)


def adjust_rows(rows, bases):
    """Same logic as the app's core.adjust_rows (2026-11-25): earlier bars in today's share units."""
    groups = defaultdict(list)
    for row in rows:
        groups[(row['market'], row['symbol'])].append(row)
    out = []
    for (market, symbol), hist in groups.items():
        hist = sorted(hist, key=lambda r: r['date'])
        cum, factors = 1.0, []
        for i, r in enumerate(hist):
            b = bases.get((market, symbol, r['date']))
            prev = hist[i - 1]['close'] if i else None
            f = b / prev if b and prev else 1.0
            if abs(f - 1) > 1e-6 and .01 <= f <= 100:
                cum *= f
            factors.append(cum)
        last = factors[-1] if factors else 1.0
        for r, c in zip(hist, factors):
            k = last / c
            out.append(r if k == 1.0 else {**r, 'open': r['open'] * k, 'high': r['high'] * k, 'low': r['low'] * k,
                                           'close': r['close'] * k, 'volume': r['volume'] / k})
    out.sort(key=lambda r: (r['date'], r['market'], r['symbol']))
    return out


def main(period):
    out_file = ab.OUT / f'app_adjusted_{period}.json'
    if out_file.exists():
        raise SystemExit(f'{out_file.name} exists')
    prices = pd.read_parquet(ab.DATA / 'prices.parquet')
    a, b = ab.WINDOWS[period]
    rows = ab.rows_for(a, b, prices)
    x = prices[prices['date'].between(a, b)]
    base = x['close'] - x['change']
    bases = {('KR', s, d.strftime('%Y-%m-%d')): v for s, d, v in zip(x['code'], x['date'], base) if v > 0}
    rows = adjust_rows(rows, bases)
    initial = core.policy()['initial_capital']
    out = dict(period=period, data=[a, b], rows=len(rows), adjusted=True)
    for name, no_halt in (('as_built', False), ('no_halt', True)):
        out[name] = ab.summary(ab.run(rows, no_halt), prices, initial)
        print(name, json.dumps({k: out[name][k] for k in ('total_return', 'closed_trades', 'halted', 'first_day_loss_reached_1m')},
                               default=str), flush=True)
    out_file.write_text(json.dumps(out, indent=1, default=str) + '\n')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'selection')
