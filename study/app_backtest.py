"""The app's complete trading rules on the long history, with the frozen engine (frozen/core.backtest).

  python3 study/app_backtest.py selection    # data 2010-01-04 .. 2019-12-30
  python3 study/app_backtest.py holdout      # needs the pick stamp; data from 61 sessions before 2020-01-02

Reported next to the candidates, not a candidate (PROTOCOL.md). The engine, rules and policy are the frozen
app's: next-open entries, stops, trailing stops, 20-session limit, position sizing, KRW 20m paper account.
Two runs per period:
- as_built: the app's account rule halts new entries for good once the loss from the start or from the
  peak reaches KRW 1m (5%). On a long history that rule decides the outcome, so the halt date is reported.
- no_halt: the same with that rule switched off, to see the trading rules themselves.
Prices are as traded, as in the app; trades that span a corporate action are counted and reported.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'frozen'))
sys.path.insert(0, str(ROOT / 'study'))
import core  # noqa: E402  (frozen)
import research  # noqa: E402  (frozen)
from fetch_krx import DATA  # noqa: E402

OUT = ROOT / 'study' / 'results'
STAMPS = ROOT / 'study' / 'stamps'
WINDOWS = {'selection': ('2010-01-04', '2019-12-30'), 'holdout': ('2019-09-25', '2025-09-30')}


def rows_for(a, b, prices):
    x = prices[prices['date'].between(a, b) & (prices[['open', 'high', 'low', 'close']] > 0).all(axis=1)]
    x = x.assign(date=x['date'].dt.strftime('%Y-%m-%d'), market='KR', symbol=x['code'], fx_krw=1.0,
                 source='KRX OPEN API')
    return x[['date', 'market', 'symbol', 'name', 'open', 'high', 'low', 'close', 'volume', 'fx_krw',
              'source']].sort_values(['date', 'symbol']).to_dict('records')


def run(rows, no_halt):
    contexts = research.market_contexts(rows)
    p = {**core.policy(), 'strategy_version': research.VERSION}
    if no_halt:
        p.update(pause_loss=math.inf, stop_loss=math.inf, loss_tolerance=math.inf)
    return core.backtest(rows, p, entry_rule=lambda **kw: research.v2_rule(contexts, **kw),
                         ranker=lambda s: s['rank_value'] / max(s['atr14'] / s['close'], .000001))


def summary(r, prices, initial):
    curve = pd.DataFrame(r['curve'])
    peak = curve['equity'].cummax()
    hit = curve[(initial - curve['equity'] >= 1_000_000) | (peak - curve['equity'] >= 1_000_000)]
    events = prices.loc[(prices['event_factor'] - 1).abs() > 1e-6, ['code', 'date']]
    spans = 0
    pnl_spans = 0.0
    for t in r['trades']:
        e = events[(events['code'] == t['symbol']) & (events['date'] > t['entry_date']) & (events['date'] <= t['exit_date'])]
        if len(e):
            spans += 1
            pnl_spans += t['pnl']
    years = len(curve) / 252
    return dict(start=r['start'], end=r['end'], days=len(curve), total_return=r['total_return'],
                cagr=(1 + r['total_return']) ** (1 / years) - 1 if years else None,
                max_drawdown=r['max_drawdown'], closed_trades=r['closed_trades'], win_rate=r['win_rate'],
                profit_factor=r['profit_factor'], attribution=r['attribution'], halted=r['halted'],
                first_day_loss_reached_1m=None if hit.empty else hit['date'].iloc[0],
                trades_spanning_corporate_action=spans, pnl_of_those_trades=pnl_spans)


def main(period):
    if period == 'holdout' and not (STAMPS / 'PICK.json').exists():
        raise SystemExit('stamp the pick first')
    out_file = OUT / f'app_{period}.json'
    if out_file.exists():
        raise SystemExit(f'{out_file.name} exists: each period is run once')
    prices = pd.read_parquet(DATA / 'prices.parquet')
    a, b = WINDOWS[period]
    rows = rows_for(a, b, prices)
    initial = core.policy()['initial_capital']
    out = dict(period=period, data=[a, b], rows=len(rows))
    for name, no_halt in (('as_built', False), ('no_halt', True)):
        out[name] = summary(run(rows, no_halt), prices, initial)
        print(name, json.dumps(out[name], default=str)[:600], flush=True)
    OUT.mkdir(exist_ok=True)
    out_file.write_text(json.dumps(out, indent=1, default=str) + '\n')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'selection')
