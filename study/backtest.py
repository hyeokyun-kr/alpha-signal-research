"""Backtests for the candidates in study/PROTOCOL.md, all under the same assumptions.

Signals use data up to the close of day t; trades happen at the open of day t+1. Returns use adjusted
prices (build_prices.py). Costs: COST of the traded value on every buy and every sell. Long only, no
leverage, cash earns nothing. A stock that stops trading keeps its last close until it is sold.

Two engines:
- sleeves(): daily signals held for H sessions. Capital is split into H sleeves; sleeve k trades every H
  sessions (staggered), buys its stocks at the next open in equal amounts and sells them at the close H
  sessions later. This is the overlapping-cohort method of Jegadeesh and Titman (1993).
- weights(): target weights set on chosen dates (e.g. month ends) and traded at the next open; costs on
  the value actually bought and sold.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rules  # noqa: E402
from fetch_krx import DATA  # noqa: E402

COST = 0.003
TOP_N = 5
HOLD = 20
DECILE = 0.10


# ---------- data ----------

def load(cache=True):
    """Return (panel, wide) where wide has date x code matrices of adjusted open/close and rule columns."""
    feats = DATA / 'features.parquet'
    prices_file = DATA / 'prices.parquet'
    meta = DATA / 'features.meta.json'
    key = dict(prices_mtime=prices_file.stat().st_mtime,
               rules_sha256=hashlib.sha256(Path(rules.__file__).read_bytes()).hexdigest())
    if cache and feats.exists() and meta.exists() and json.loads(meta.read_text()) == key:
        panel = pd.read_parquet(feats)
    else:
        prices = pd.read_parquet(prices_file)
        traded = prices[(prices[['open', 'high', 'low', 'close']] > 0).all(axis=1)]   # as the app imports bars
        panel = rules.stock_rules(rules.features(traded[['date', 'code', 'open', 'high', 'low', 'close', 'volume']]))
        panel = panel.merge(prices[['date', 'code', 'board', 'adj_open', 'adj_close', 'ret', 'mktcap']], on=['date', 'code'],
                            how='left')
        panel.to_parquet(feats, index=False)
        meta.write_text(json.dumps(key))
    return panel


def wide(panel, column):
    return panel.pivot(index='date', columns='code', values=column).sort_index()


# ---------- engines ----------

def _matrices(open_px, close_px):
    o = open_px.to_numpy()
    traded_close = close_px.to_numpy()                      # NaN on days the stock did not trade
    c = close_px.ffill().to_numpy()                         # last traded close, for valuation
    idx = np.arange(len(close_px))[:, None]
    last = np.where(np.isfinite(traded_close), idx, -1).max(axis=0)   # last traded row of each stock
    return o, traded_close, c, last


def _value(c, last, i, cols, dead_zero):
    v = c[i, cols]
    return np.where(i > last[cols], 0.0, v) if dead_zero else v


def sleeves(picks: dict, open_px: pd.DataFrame, close_px: pd.DataFrame, hold=HOLD, gap_limit=None, slots=TOP_N,
            cost=COST, dead_zero=False):
    """picks: {date: [codes]} chosen at that date's close. Returns daily portfolio returns.

    Within day i: buys at the open, then sales of stuck positions, then planned sales at the close, then
    valuation, then the sleeve whose turn it is (i mod hold) picks for the next open if it is empty.
    Each pick gets 1/slots of the sleeve's cash; unused slots stay in cash. A stock that does not trade on
    its exit day cannot be sold: it is held and sold at its first traded close, the money going back to
    its sleeve. dead_zero: value a stock at 0 after its last traded day (sensitivity for delistings).
    """
    dates = close_px.index
    o, tc, c, last = _matrices(open_px, close_px)
    col = {code: j for j, code in enumerate(close_px.columns)}
    cash = np.full(hold, 1.0 / hold)
    plan = [None] * hold        # (cols, entry index, exit index)
    pos = [None] * hold         # (cols, shares, exit index)
    stuck = []                  # [sleeve, col, shares]
    nav = np.empty(len(dates))
    for i in range(len(dates)):
        for k in range(hold):
            if plan[k] is not None and plan[k][1] == i:
                cols, _, exit_i = plan[k]
                px = o[i, cols]
                ok = np.isfinite(px) & (px > 0)
                if ok.any():
                    amount = cash[k] / slots
                    pos[k] = (cols[ok], amount * (1 - cost) / px[ok], exit_i)
                    cash[k] -= amount * ok.sum()
                plan[k] = None
        keep = []
        for k, j, sh in stuck:
            if np.isfinite(tc[i, j]):
                cash[k] += sh * tc[i, j] * (1 - cost)
            else:
                keep.append([k, j, sh])
        stuck = keep
        for k in range(hold):
            if pos[k] is not None and pos[k][2] == i:
                cols, shares, _ = pos[k]
                px = tc[i, cols]
                ok = np.isfinite(px)
                cash[k] += np.sum(shares[ok] * px[ok]) * (1 - cost)
                stuck += [[k, j, sh] for j, sh in zip(cols[~ok], shares[~ok])]
                pos[k] = None
        held = sum(np.sum(p[1] * _value(c, last, i, p[0], dead_zero)) for p in pos if p is not None)
        held += sum(sh * _value(c, last, i, np.array([j]), dead_zero)[0] for _, j, sh in stuck)
        nav[i] = cash.sum() + held
        k = i % hold
        if i + 1 < len(dates) and pos[k] is None and plan[k] is None:
            chosen = [col[x] for x in picks.get(dates[i], []) if x in col][:slots]
            if gap_limit is not None and chosen:
                gap = o[i + 1, chosen] / c[i, chosen] - 1
                chosen = [j for j, g in zip(chosen, gap) if np.isfinite(g) and abs(g) <= gap_limit]
            if chosen:
                plan[k] = (np.array(chosen), i + 1, i + hold)   # past the data end: still held at the end
    return pd.Series(nav, index=dates).pct_change().fillna(0.0)


def weights(targets: dict, open_px: pd.DataFrame, close_px: pd.DataFrame, cost=COST, dead_zero=False):
    """targets: {date: {code: weight}} decided at that date's close (empty dict = all cash), traded at the
    next open. A holding without an open that day cannot be traded: it is kept, and sold at its first
    traded open if it is no longer a target. A target without an open that day stays in cash.
    Returns daily portfolio returns."""
    dates = close_px.index
    o, tc, c, last = _matrices(open_px, close_px)
    col = {code: j for j, code in enumerate(close_px.columns)}
    shares = np.zeros(c.shape[1])
    cash, nav = 1.0, np.empty(len(dates))
    pending, wanted = None, np.zeros(c.shape[1], dtype=bool)
    for i in range(len(dates)):
        tradable = np.isfinite(o[i]) & (o[i] > 0)
        px = np.where(tradable, o[i], 0.0)
        if pending is not None:
            base = cash + np.sum(shares[tradable] * px[tradable])
            new = np.where(tradable, 0.0, shares)              # untradable holdings stay as they are
            wanted = np.zeros(c.shape[1], dtype=bool)
            for code, w in pending.items():
                j = col.get(code)
                if j is not None:
                    wanted[j] = True
                    if tradable[j]:
                        new[j] = base * w / px[j]
            traded = np.sum(np.abs(new - shares)[tradable] * px[tradable])
            fee = traded * cost
            invested = np.sum(new[tradable] * px[tradable])
            scale = (base - fee) / invested if invested > base - fee and invested > 0 else 1.0
            new[tradable] *= scale
            cash = base - fee - np.sum(new[tradable] * px[tradable])
            shares, pending = new, None
        else:
            sell = tradable & (shares > 0) & ~wanted              # leftovers that can finally be sold
            if sell.any():
                cash += np.sum(shares[sell] * px[sell]) * (1 - cost)
                shares[sell] = 0.0
        held = shares > 0
        nav[i] = cash + np.sum(shares[held] * _value(c, last, i, np.flatnonzero(held), dead_zero))
        if dates[i] in targets:
            pending = targets[dates[i]]
    return pd.Series(nav, index=dates).pct_change().fillna(0.0)


# ---------- metrics ----------

def stats(r: pd.Series, bench: dict | None = None):
    r = r.dropna()
    years = len(r) / 252
    growth = (1 + r).prod()
    curve = (1 + r).cumprod()
    out = dict(cagr=growth ** (1 / years) - 1 if years > 0 else np.nan,
               vol=r.std() * np.sqrt(252),
               sharpe=r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else np.nan,
               max_drawdown=(curve / curve.cummax() - 1).min(),
               days=len(r))
    for name, b in (bench or {}).items():
        b = b.reindex(r.index).fillna(0)
        x = r - b
        out[f'excess_vs_{name}'] = (1 + r).prod() ** (1 / years) - (1 + b).prod() ** (1 / years)
        out[f'ir_vs_{name}'] = x.mean() / x.std() * np.sqrt(252) if x.std() > 0 else np.nan
    return out
