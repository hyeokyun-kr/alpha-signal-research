"""Which app-backtest trades spanned a corporate action (the frozen engine uses unadjusted prices).

  python3 study/app_corporate_actions.py study/results/app_corporate_action_trades.json
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pandas as pd, app_backtest as ab
prices = pd.read_parquet(ab.DATA / 'prices.parquet')
ev = prices.loc[(prices['event_factor'] - 1).abs() > 1e-6, ['code', 'date', 'event_factor', 'name']]
out = {}
for period in ('selection', 'holdout'):
    a, b = ab.WINDOWS[period]
    rows = ab.rows_for(a, b, prices)
    for name, nh in (('as_built', False), ('no_halt', True)):
        r = ab.run(rows, nh)
        lst = []
        for t in r['trades']:
            e = ev[(ev['code'] == t['symbol']) & (ev['date'] > t['entry_date']) & (ev['date'] <= t['exit_date'])]
            if len(e):
                lst.append(dict(symbol=t['symbol'], name=e['name'].iloc[0], entry=t['entry_date'], exit=t['exit_date'],
                                entry_px=t['entry_price'], exit_px=t['exit_price'], qty=t['qty'], pnl=round(t['pnl']),
                                factors=[round(x, 4) for x in e['event_factor']]))
        net = r['attribution']['net_pnl']
        out[f'{period}/{name}'] = dict(net=round(net), ca_trades=lst, net_without=round(net - sum(x['pnl'] for x in lst)),
                                       total_return_without=(net - sum(x['pnl'] for x in lst)) / 20_000_000)
        print(period, name, json.dumps(out[f'{period}/{name}'], ensure_ascii=False), flush=True)
json.dump(out, open(sys.argv[1], 'w'), ensure_ascii=False, indent=1)
