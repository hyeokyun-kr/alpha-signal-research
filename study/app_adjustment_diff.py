"""Why the full adjusted rerun differs from the approximate correction: trade lists of the frozen engine on
raw and on adjusted prices, holdout period, compared trade by trade.

  python3 study/app_adjustment_diff.py raw        # writes results/app_trades_holdout_raw.json
  python3 study/app_adjustment_diff.py adjusted   # writes results/app_trades_holdout_adjusted.json
  python3 study/app_adjustment_diff.py compare    # writes results/app_adjustment_diff.json

Explanatory, after the holdout: it changes no candidate, pick or period.
"""
from __future__ import annotations

import bisect
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app_backtest as ab  # noqa: E402
import app_backtest_adjusted as aa  # noqa: E402

KEEP = ('symbol', 'entry_date', 'exit_date', 'entry_price', 'exit_price', 'qty', 'pnl', 'reason')


def trades(variant):
    prices = pd.read_parquet(ab.DATA / 'prices.parquet')
    a, b = ab.WINDOWS['holdout']
    rows = ab.rows_for(a, b, prices)
    if variant == 'adjusted':
        x = prices[prices['date'].between(a, b)]
        base = x['close'] - x['change']
        bases = {('KR', s, d.strftime('%Y-%m-%d')): v for s, d, v in zip(x['code'], x['date'], base) if v > 0}
        rows = aa.adjust_rows(rows, bases)
    out = {}
    for name, no_halt in (('as_built', False), ('no_halt', True)):
        r = ab.run(rows, no_halt)
        out[name] = dict(net_pnl=r['attribution']['net_pnl'],
                         trades=[{k: t.get(k) for k in KEEP} for t in r['trades']])
        print(variant, name, len(r['trades']), round(r['attribution']['net_pnl']), flush=True)
    (ab.OUT / f'app_trades_holdout_{variant}.json').write_text(json.dumps(out, indent=1, default=str) + '\n')


def compare():
    """Each trade is put in one class by where the stock's corporate actions fall relative to it."""
    raw = json.loads((ab.OUT / 'app_trades_holdout_raw.json').read_text())
    adj = json.loads((ab.OUT / 'app_trades_holdout_adjusted.json').read_text())
    approx = json.loads((ab.OUT / 'app_corporate_action_check.json').read_text())
    prices = pd.read_parquet(ab.DATA / 'prices.parquet', columns=['code', 'date', 'event_factor'])
    a, b = ab.WINDOWS['holdout']
    prices = prices[prices['date'].between(a, b)]
    prices = prices.assign(d=prices['date'].dt.strftime('%Y-%m-%d'))
    sessions = {c: list(g['d']) for c, g in prices.groupby('code')}
    events = {}
    for c, d in prices.loc[(prices['event_factor'] - 1).abs() > 1e-6, ['code', 'd']].itertuples(index=False):
        events.setdefault(c, []).append(d)

    def where(t):
        ev = events.get(t['symbol'], [])
        if any(t['entry_date'] < d <= t['exit_date'] for d in ev):
            return 'spans_event'
        days = sessions[t['symbol']]
        i = bisect.bisect_left(days, t['entry_date'])
        first = days[max(0, i - 61)]                    # the rules' 60-session gap look-back
        if any(first < d <= t['entry_date'] for d in ev):
            return 'event_in_60_sessions_before_entry'
        return 'event_elsewhere_in_period' if ev else 'no_event_in_period'

    out = {}
    for name in ('as_built', 'no_halt'):
        res = {}
        for label, run in (('raw', raw), ('adjusted', adj)):
            groups = {}
            for t in run[name]['trades']:
                g = groups.setdefault(where(t), dict(n=0, pnl=0.0))
                g['n'] += 1
                g['pnl'] += t['pnl']
            res[label] = {k: dict(n=v['n'], pnl=round(v['pnl'])) for k, v in sorted(groups.items())}
        r = {(t['symbol'], t['entry_date']) for t in raw[name]['trades']}
        x = {(t['symbol'], t['entry_date']) for t in adj[name]['trades']}
        c = approx[f'holdout/{name}']
        out[name] = dict(raw_net=round(raw[name]['net_pnl']), adjusted_net=round(adj[name]['net_pnl']),
                         approximate_net=c['corrected'], approximate_spans_pnl=sum(t[2] for t in c['trades']),
                         same_entries=len(r & x), only_raw=len(r - x), only_adjusted=len(x - r), by_class=res)
        print(name, json.dumps(out[name]), flush=True)
    (ab.OUT / 'app_adjustment_diff.json').write_text(json.dumps(out, indent=1) + '\n')


if __name__ == '__main__':
    arg = sys.argv[1] if len(sys.argv) > 1 else 'compare'
    compare() if arg == 'compare' else trades(arg)
