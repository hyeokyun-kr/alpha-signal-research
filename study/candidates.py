"""Candidates, benchmarks and the selection rule of study/PROTOCOL.md.

  python3 study/candidates.py selection     # all candidates, 2011-02-01 .. 2019-12-30; writes the pick
  python3 study/candidates.py holdout       # needs the pick; 2020-01-02 .. 2025-09-30
  python3 study/candidates.py design        # 2025-10-01 .. 2026-10-30, reported only

Everything here was fixed before any candidate was run on real data (see PROTOCOL.md and its timestamp).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest as bt  # noqa: E402
import rules  # noqa: E402

OUT = Path(__file__).resolve().parent / 'results'
STAMPS = Path(__file__).resolve().parent / 'stamps'
PERIODS = {
    'selection': ('2011-02-01', '2019-12-30'),   # 2010 and Jan 2011 are warm-up: 12-1 momentum needs 252 rows
    'holdout': ('2020-01-02', '2025-09-30'),
    'design': ('2025-10-01', '2026-10-30'),
}
N_BOOT = 2000
SEED = 20261124


# ---------- universe and signals ----------

def prepare(panel: pd.DataFrame):
    p = panel.sort_values(['code', 'date']).copy()
    g = p.groupby('code', sort=False)
    p['mom12_1'] = g['adj_close'].shift(21) / g['adj_close'].shift(252) - 1   # 12-month return skipping the last month
    p['rev1'] = p['adj_close'] / g['adj_close'].shift(21) - 1                 # last month's return
    p['vol60'] = g['ret'].transform(lambda s: s.rolling(60).std())            # 60-day volatility of daily returns
    # The pool: traded that day, 61+ rows, liquid, no price break in 60 sessions (the app's market-filter pool).
    p['pool'] = (p['n'] >= rules.MIN_HISTORY) & (p['avg_value20'] >= rules.LIQUIDITY_KRW) & ~p['gap_break60']
    return p


def month_ends(dates: pd.DatetimeIndex):
    s = pd.Series(dates, index=dates)
    return set(s.groupby([dates.year, dates.month]).max())


def decile(day: pd.DataFrame, column: str, top: bool):
    x = day.dropna(subset=[column])
    n = max(1, int(round(len(x) * bt.DECILE)))
    x = x.nlargest(n, column) if top else x.nsmallest(n, column)
    return {c: 1 / len(x) for c in x['code']}


def build(panel: pd.DataFrame, cost=bt.COST, dead_zero=False, only=None):
    """Daily returns of every candidate and benchmark over the whole data range (only: one candidate)."""
    p = prepare(panel)
    ctx = rules.market_context(panel)
    open_px, close_px = bt.wide(p, 'adj_open'), bt.wide(p, 'adj_close')
    dates = close_px.index
    ends = month_ends(dates)
    by_day = {d: x for d, x in p[p['pool']].groupby('date')}
    allow = ctx['allow_entries'].reindex(dates).astype('boolean').fillna(False).astype(bool)

    elig = p[p['price_eligible']].sort_values(['date', 'rank_value'], ascending=[True, False])
    top5 = {d: list(x['code'][:bt.TOP_N]) for d, x in elig.groupby('date')}
    c1 = {d: v for d, v in top5.items() if allow.get(d, False)}

    def ew(d):
        x = by_day.get(d)
        return {} if x is None or x.empty else {c: 1 / len(x) for c in x['code']}

    c3, prev = {}, False
    for d in dates:
        a = bool(allow[d])
        if a and (not prev or d in ends):
            c3[d] = ew(d)
        elif prev and not a:
            c3[d] = {}
        prev = a

    monthly = lambda f: {d: f(by_day[d]) for d in dates if d in ends and d in by_day}  # noqa: E731
    kw = dict(cost=cost, dead_zero=dead_zero)
    specs = {
        'C1_rules_with_market_filter': lambda: bt.sleeves(c1, open_px, close_px, gap_limit=rules.MAX_OPEN_GAP, **kw),
        'C2_rules_without_market_filter': lambda: bt.sleeves(top5, open_px, close_px, gap_limit=rules.MAX_OPEN_GAP, **kw),
        'C3_market_filter_on_equal_weight': lambda: bt.weights(c3, open_px, close_px, **kw),
        'C4_momentum_12_1': lambda: bt.weights(monthly(lambda x: decile(x, 'mom12_1', True)), open_px, close_px, **kw),
        'C5_reversal_1m': lambda: bt.weights(monthly(lambda x: decile(x, 'rev1', False)), open_px, close_px, **kw),
        'C6_low_volatility': lambda: bt.weights(monthly(lambda x: decile(x, 'vol60', False)), open_px, close_px, **kw),
    }
    returns = {name: f() for name, f in specs.items() if only in (None, name)}
    if only is not None:
        return pd.DataFrame(returns), None
    bench = {
        'B1_equal_weight_pool': bt.weights(monthly(lambda x: {c: 1 / len(x) for c in x['code']}), open_px, close_px, **kw),
        'B2_cap_weight_all_gross': cap_weighted(p, dates, None),       # index-like: no costs, all stocks
        'B3_cap_weight_kospi_gross': cap_weighted(p, dates, 'KOSPI'),
    }
    return pd.DataFrame(returns), pd.DataFrame(bench)


def cap_weighted(p, dates, board):
    """Price return weighted by the previous day's market cap (no costs): an index-like benchmark."""
    x = p if board is None else p[p['board'] == board]
    x = x.assign(prev_cap=x.groupby('code')['mktcap'].shift()).dropna(subset=['prev_cap', 'ret'])
    r = (x['ret'] * x['prev_cap']).groupby(x['date']).sum() / x['prev_cap'].groupby(x['date']).sum()
    return r.reindex(dates).fillna(0.0)


# ---------- statistics ----------

def deflated_sharpe(r: pd.Series, trial_srs: list[float]):
    """Bailey and Lopez de Prado (2014). Sharpe ratios per day; returns the probability that the true
    Sharpe exceeds what the best of len(trial_srs) unskilled trials would show."""
    nd, gamma = NormalDist(), 0.5772156649
    sr, n, t = r.mean() / r.std(), len(trial_srs), len(r)
    var = np.var(trial_srs, ddof=1) if n > 1 else 0.0
    sr0 = np.sqrt(var) * ((1 - gamma) * nd.inv_cdf(1 - 1 / n) + gamma * nd.inv_cdf(1 - 1 / (n * np.e))) if n > 1 else 0
    skew, kurt = r.skew(), r.kurt() + 3
    z = (sr - sr0) * np.sqrt(t - 1) / np.sqrt(1 - skew * sr + (kurt - 1) / 4 * sr ** 2)
    return float(nd.cdf(z)), float(sr0 * np.sqrt(252))


def bootstrap(r: pd.Series, b: pd.Series, seed=SEED):
    """Block bootstrap by calendar month: 90% intervals for annualized Sharpe and excess return."""
    rng = np.random.default_rng(seed)
    months = [(x.to_numpy(), b.reindex(x.index).fillna(0).to_numpy()) for _, x in r.groupby([r.index.year, r.index.month])]
    srs, excess = [], []
    for _ in range(N_BOOT):
        pick = rng.integers(0, len(months), len(months))
        x = np.concatenate([months[i][0] for i in pick])
        y = np.concatenate([months[i][1] for i in pick])
        srs.append(x.mean() / x.std(ddof=1) * np.sqrt(252) if x.std(ddof=1) > 0 else 0)
        years = len(x) / 252
        excess.append(np.prod(1 + x) ** (1 / years) - np.prod(1 + y) ** (1 / years))
    q = lambda v: [float(np.quantile(v, 0.05)), float(np.quantile(v, 0.95))]  # noqa: E731
    return dict(sharpe_90=q(srs), excess_vs_B1_90=q(excess))


# ---------- runs ----------

def sensitivity(pick, panel, a, b, bench):
    """The pick again with 0.5% cost each way, and with stocks written off after their last traded day."""
    out = {}
    for name, kw in (('cost_0.5pct', dict(cost=0.005)), ('delisted_at_zero', dict(dead_zero=True))):
        cand, _ = build(panel, only=pick, **kw)
        out[name] = bt.stats(cand[pick].loc[a:b], {'B1_equal_weight_pool': bench['B1_equal_weight_pool'].loc[a:b]})
    return out


def report(name, period, cand, bench):
    a, b = PERIODS[period]
    cand, bench = cand.loc[a:b], bench.loc[a:b]
    rows = {c: bt.stats(cand[c], {k: bench[k] for k in bench}) for c in cand}
    rows.update({k: bt.stats(bench[k]) for k in bench})
    out = dict(period=period, dates=[a, b], computed_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
               cost_each_way=bt.COST, results=rows)
    return out


def main(period):
    OUT.mkdir(exist_ok=True)
    pick_file = OUT / 'pick.json'
    if (OUT / f'{period}.json').exists():
        raise SystemExit(f'results/{period}.json exists: each period is run once')
    if period in ('holdout', 'design') and not (STAMPS / 'PICK.json').exists():
        raise SystemExit('run the selection period and stamp the pick first (study/stamp.py PICK)')
    if period == 'selection' and not (STAMPS / 'PROTOCOL.json').exists():
        raise SystemExit('stamp the protocol first (study/stamp.py PROTOCOL)')
    panel = bt.load()
    cand, bench = build(panel)
    out = report('all', period, cand, bench)
    a, b = PERIODS[period]
    if period == 'selection':
        sr = {c: out['results'][c]['sharpe'] for c in cand}
        pick = max(sr, key=lambda c: sr[c])
        dsr, sr0 = deflated_sharpe(cand[pick].loc[a:b], [s / np.sqrt(252) for s in sr.values()])
        out['pick'] = dict(candidate=pick, rule='highest annualized Sharpe of daily net returns',
                           deflated_sharpe=dsr, sharpe_expected_max_of_unskilled=sr0)
        pick_file.write_text(json.dumps(out['pick'], indent=1) + '\n')
    else:
        pick = json.loads(pick_file.read_text())['candidate']
        out['pick'] = dict(candidate=pick)
    out['pick']['bootstrap'] = bootstrap(cand[pick].loc[a:b], bench['B1_equal_weight_pool'].loc[a:b])
    out['pick']['sensitivity'] = sensitivity(pick, panel, a, b, bench)
    (OUT / f'{period}.json').write_text(json.dumps(out, indent=1, default=float) + '\n')
    pd.concat([cand, bench], axis=1).loc[a:b].to_parquet(OUT / f'{period}_daily.parquet')
    print(json.dumps(out, indent=1, default=float)[:4000])


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'selection')
