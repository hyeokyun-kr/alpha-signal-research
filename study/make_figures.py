"""Figures for study/REPORT.md, light and dark, from study/results/*.

  python3 study/make_figures.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'docs'))
from make_figures import THEMES, style  # noqa: E402  (same look as the README figures)

RES = ROOT / 'study' / 'results'
OUT = ROOT / 'docs' / 'images'
EXTRA = {'light': dict(s3='#1baf7a', s4='#eda100'), 'dark': dict(s3='#199e70', s4='#c98500')}
LINES = [('C2_rules_without_market_filter', 'C2 pick: app rules, no market filter', 's1', 2.4),
         ('C1_rules_with_market_filter', 'C1 app rules with market filter', 's2', 1.6),
         ('B1_equal_weight_pool', 'B1 equal weight of the pool', 's3', 1.6),
         ('B3_cap_weight_kospi_gross', 'B3 KOSPI-like, before costs', 's4', 1.6)]
NAMES = {'C1_rules_with_market_filter': 'C1 app rules + market filter', 'C2_rules_without_market_filter': 'C2 app rules',
         'C3_market_filter_on_equal_weight': 'C3 market filter only', 'C4_momentum_12_1': 'C4 12-1 momentum',
         'C5_reversal_1m': 'C5 1-month reversal', 'C6_low_volatility': 'C6 low volatility'}


def equity(theme):
    t = {**THEMES[theme], **EXTRA[theme]}
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), facecolor=t['surface'], sharey=True,
                             gridspec_kw=dict(width_ratios=[9, 5.7], wspace=0.06))
    for ax, period, title in zip(axes, ('selection', 'holdout'), ('Selection 2011-02 to 2019-12', 'Holdout 2020-01 to 2025-09')):
        style(ax, t)
        d = pd.read_parquet(RES / f'{period}_daily.parquet')
        ends = []
        for col, label, color, width in reversed(LINES):
            curve = (1 + d[col]).cumprod()
            ax.plot(curve.index, curve, color=t[color], linewidth=width, label=label, zorder=3 if col.startswith('C2') else 2)
            ends.append([curve.iloc[-1], curve.index[-1]])
        ends.sort()
        for k in range(1, len(ends)):                  # keep end labels at least 6% apart on the log axis
            ends[k][0] = max(ends[k][0], ends[k - 1][0] * 1.06)
        for (y, x), true in zip(ends, sorted((1 + d[c]).prod() for c, *_ in LINES)):
            ax.text(x, y, f' {true:.2f}', color=t['ink2'], fontsize=7.5, va='center')
        ax.axhline(1, color=t['axis'], linewidth=0.8, zorder=1)
        ax.set_yscale('log')
        ax.set_title(title, loc='left', color=t['ink'], pad=8)
        ax.yaxis.set_major_locator(matplotlib.ticker.FixedLocator([0.5, 0.7, 1, 1.5, 2, 3]))
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:g}'))
        ax.yaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles[::-1], labels[::-1], loc='lower center', ncol=4, frameon=False, fontsize=8,
               labelcolor=t['ink2'], bbox_to_anchor=(0.5, -0.06))
    fig.text(0.125, -0.13, 'Growth of 1, log scale, after 0.3% cost each way (B3 before costs). Price returns, no dividends.',
             color=t['muted'], fontsize=8)
    fig.savefig(OUT / f'study_equity_{theme}.png', facecolor=t['surface'], bbox_inches='tight', pad_inches=0.2)
    plt.close(fig)


def sharpe_dots(theme):
    t = THEMES[theme]
    sel = json.loads((RES / 'selection.json').read_text())['results']
    hold = json.loads((RES / 'holdout.json').read_text())['results']
    order = list(NAMES)
    fig, ax = plt.subplots(figsize=(7.5, 3.2), facecolor=t['surface'])
    style(ax, t, grid_axis='x')
    ys = range(len(order))[::-1]
    for y, c in zip(ys, order):
        a, b = sel[c]['sharpe'], hold[c]['sharpe']
        ax.plot([a, b], [y, y], color=t['axis'], linewidth=1.5, zorder=1)
        ax.scatter([a], [y], s=60, color=t['s1'], zorder=3, label='Selection 2011-19' if y == ys[0] else None,
                   edgecolors=t['surface'], linewidths=1.5)
        ax.scatter([b], [y], s=60, color=t['s2'], zorder=3, label='Holdout 2020-25' if y == ys[0] else None,
                   edgecolors=t['surface'], linewidths=1.5)
    for name, ls in (('B1_equal_weight_pool', (0, (4, 3))),):
        ax.axvline(sel[name]['sharpe'], color=t['s1'], linewidth=1, linestyle=ls, alpha=0.6)
        ax.axvline(hold[name]['sharpe'], color=t['s2'], linewidth=1, linestyle=ls, alpha=0.6)
    ax.axvline(0, color=t['ink2'], linewidth=1)
    ax.set_yticks(list(ys), [NAMES[c] + ('  (pick)' if c.startswith('C2') else '') for c in order])
    ax.tick_params(axis='y', colors=t['ink2'], labelsize=9)
    ax.set_xlabel('Sharpe ratio, after costs', color=t['muted'], fontsize=8.5)
    ax.legend(loc='lower right', bbox_to_anchor=(1, 1.0), ncol=2, frameon=False, fontsize=8, labelcolor=t['ink2'])
    fig.text(0.0, -0.06, 'Dashed lines: B1 equal weight of the pool in each period. The pick was fixed on the selection period.',
             color=t['muted'], fontsize=8, transform=fig.transFigure)
    fig.savefig(OUT / f'study_sharpe_{theme}.png', facecolor=t['surface'], bbox_inches='tight', pad_inches=0.2)
    plt.close(fig)


if __name__ == '__main__':
    for theme in THEMES:
        equity(theme)
        sharpe_dots(theme)
    print(sorted(p.name for p in OUT.glob('study_*.png')))
