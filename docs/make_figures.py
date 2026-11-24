"""Draw the README figures (light and dark) into docs/images/.

  python3 docs/make_figures.py

- timeline: when a record is written and which prices score it (first record, 2026-11-23).
- market_filter: the frozen market rule over the price history in the local price DB.
  Values come from frozen research.market_snapshot, the same function the records use.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import record  # noqa: E402  (also puts frozen/ on the path)
import core  # noqa: E402
import research  # noqa: E402

OUT = ROOT / 'docs' / 'images'
THEMES = {
    'light': dict(surface='#fcfcfb', ink='#0b0b0b', ink2='#52514e', muted='#898781', grid='#e1e0d9',
                  axis='#c3c2b7', s1='#2a78d6', s2='#eb6834', wash='#f0efec'),
    'dark': dict(surface='#1a1a19', ink='#f0efec', ink2='#c3c2b7', muted='#898781', grid='#2c2c2a',
                 axis='#383835', s1='#3987e5', s2='#d95926', wash='#2c2c2a'),
}
plt.rcParams.update({'font.family': ['Helvetica Neue', 'Arial', 'DejaVu Sans'], 'font.size': 10,
                     'axes.titlesize': 11, 'savefig.dpi': 200})


def style(ax, t, grid_axis='y'):
    ax.set_facecolor(t['surface'])
    for side in ('top', 'right', 'left'):
        ax.spines[side].set_visible(False)
    ax.spines['bottom'].set_color(t['axis'])
    ax.tick_params(colors=t['muted'], length=0, labelsize=9)
    if grid_axis:
        ax.grid(axis=grid_axis, color=t['grid'], linewidth=0.8)
    ax.set_axisbelow(True)


# ---------- market filter ----------

def market_series():
    """Frozen market snapshot after each session's close (what a record made the next day would see)."""
    with core.connect(record.DB_PATH) as db:
        rows = [r for r in core.all_bars(db) if r['market'] == 'KR']
    days = defaultdict(list)
    for r in rows:
        days[r['date']].append(r)
    history, out = defaultdict(lambda: deque(maxlen=61)), []
    for day in sorted(days):
        for r in days[day]:
            history[(r['market'], r['symbol'])].append(r)
        snap = research.market_snapshot(history).get('KR')
        if snap and snap['as_of'] == day and snap['sample'] >= research.RULES['minimum_market_sample']:
            out.append(dict(date=day, breadth=snap['above_ma60_fraction'], momentum=snap['median_momentum20'],
                            allow=snap['allow_entries'], sample=snap['sample']))
    return out


def check_against_records(series):
    by_day = {s['date']: s for s in series}
    checked = []
    for path in sorted((ROOT / 'records').glob('20*.json')):
        rec = json.loads(path.read_text(encoding='utf-8'))
        ctx = rec['market_context'][rec['run_day']]['KR']
        s = by_day[ctx['as_of']]
        same = (abs(s['breadth'] - ctx['above_ma60_fraction']) < 1e-6 and abs(s['momentum'] - ctx['median_momentum20']) < 1e-6
                and s['sample'] == ctx['sample'] and s['allow'] == ctx['allow_entries'])
        checked.append((path.name, same))
        if not same:
            raise SystemExit(f'market series differs from {path.name}: {s} vs {ctx}')
    return checked


def allowed_spans(dates, flags):
    spans, start = [], None
    for d, f in zip(dates + [None], flags + [False]):
        if f and start is None:
            start = d
        if not f and start is not None:
            spans.append((start, prev))
            start = None
        prev = d
    return spans


def draw_market(series, theme):
    t = THEMES[theme]
    dates = [datetime.fromisoformat(s['date']) for s in series]
    first_as_of = datetime(2026, 11, 20)
    fig, axes = plt.subplots(2, 1, figsize=(8, 4.6), sharex=True, facecolor=t['surface'],
                             gridspec_kw=dict(hspace=0.45))
    panels = [
        ('Share of liquid KRX stocks above their 60-day average', [100 * s['breadth'] for s in series], 50, '50%', '%'),
        ('Median 20-day return of the same stocks', [100 * s['momentum'] for s in series], 0, '0%', '%'),
    ]
    spans = allowed_spans(dates, [s['allow'] for s in series])
    for ax, (title, values, threshold, tlabel, unit) in zip(axes, panels):
        style(ax, t)
        for a, b in spans:
            ax.axvspan(a - timedelta(hours=12), b + timedelta(hours=12), color=t['wash'], linewidth=0, zorder=0)
        ax.axhline(threshold, color=t['ink2'], linewidth=1, linestyle=(0, (4, 3)), zorder=1)
        ax.plot(dates, values, color=t['s1'], linewidth=2, zorder=3, solid_capstyle='round')
        ax.axvline(first_as_of, color=t['ink'], linewidth=1, zorder=2)
        ax.set_title(title, loc='left', color=t['ink'], pad=8)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:.0f}{unit}'))
        ax.annotate(f'threshold {tlabel}', xy=(datetime(2026, 7, 1), threshold), xytext=(0, 3),
                    textcoords='offset points', ha='center', va='bottom', color=t['ink2'], fontsize=8)
    top = axes[0]
    top.annotate('first record', xy=(first_as_of, top.get_ylim()[1]), xytext=(-6, -2), textcoords='offset points',
                 ha='right', va='top', color=t['ink'], fontsize=8)
    if spans:
        a, b = max(spans, key=lambda s: s[1] - s[0])
        top.text(a + (b - a) / 2, top.get_ylim()[0], 'entries allowed', ha='center', va='bottom',
                 color=t['ink2'], fontsize=8)
    axes[1].xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter('%b %Y'))
    last = series[-1]
    fig.text(0.125, 0.005, f"Frozen market rule: new entries only when both lines are above their thresholds "
             f"(shaded). KRX daily bars to {last['date']}.", color=t['muted'], fontsize=8)
    fig.savefig(OUT / f'market_filter_{theme}.png', facecolor=t['surface'], bbox_inches='tight', pad_inches=0.2)
    plt.close(fig)


# ---------- timeline ----------

def sessions_after(start: date, n: int, holidays=()):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        d += timedelta(days=1)
    return out


def stamp_time(day):
    """FreeTSA time of a record, in KST (older summaries store 'Nov 23 07:37:49 2026 GMT')."""
    raw = json.loads((ROOT / 'stamps' / f'{day}.json').read_text(encoding='utf-8'))['stamped']['freetsa']['time']
    try:
        utc = datetime.fromisoformat(raw.replace('Z', '+00:00')).replace(tzinfo=None)
    except ValueError:
        utc = datetime.strptime(raw, '%b %d %H:%M:%S %Y GMT')
    return utc + timedelta(hours=9)


def draw_timeline(theme):
    t = THEMES[theme]
    rec = json.loads((ROOT / 'records' / '2026-11-23.json').read_text(encoding='utf-8'))
    created = datetime.fromisoformat(rec['created_at']).replace(tzinfo=None)
    stamped = stamp_time(rec['run_day'])
    as_of = datetime.fromisoformat(rec['as_of']) + timedelta(hours=15, minutes=30)
    entry_day = sessions_after(created.date() + timedelta(days=1), 1)[0]
    entry = datetime.combine(entry_day, datetime.min.time()) + timedelta(hours=9)
    sessions = sessions_after(entry_day, 20)
    ends = {n: datetime.combine(sessions[n - 1], datetime.min.time()) + timedelta(hours=15, minutes=30) for n in (5, 10, 20)}
    news_from = created - timedelta(days=7)

    fig, ax = plt.subplots(figsize=(8, 3.4), facecolor=t['surface'])
    style(ax, t, grid_axis='x')
    left, right = datetime(2026, 11, 2), datetime(2026, 12, 31)
    num = mdates.date2num
    inputs = [(4, left, as_of, f'61 sessions to the {as_of:%b %d} close'), (3, news_from, created, 'last 7 days')]
    for y, a, b, text in inputs:
        ax.barh(y, num(b) - num(a), left=num(a), height=0.56, color=t['s1'], linewidth=0, zorder=3)
        ax.text(num(b) - 0.5, y, text, ha='right', va='center', color='white', fontsize=8, zorder=4)
    ax.text(num(left) + 0.4, 4, '\u2190', ha='left', va='center', color='white', fontsize=9, zorder=4)
    for y, n in ((1.5, 5), (0.75, 10), (0, 20)):
        ax.barh(y, num(ends[n]) - num(entry), left=num(entry), height=0.5, color=t['s2'], linewidth=0, zorder=3)
        ax.text(num(ends[n]) + 0.5, y, f'to {ends[n]:%b %d} close', va='center', color=t['ink2'], fontsize=8)
    ax.axvspan(created, entry, color=t['wash'], linewidth=0, zorder=0)
    for x, text, ha, dx in ((stamped, f'Record written and timestamped\n{stamped:%a %b %d, %H:%M} KST', 'right', -0.5),
                            (entry, f'Entry at the next open\n{entry:%a %b %d, %H:%M} KST', 'left', 0.5)):
        ax.axvline(x, color=t['ink'], linewidth=1, zorder=2)
        ax.text(num(x) + dx, 1.03, text, ha=ha, va='bottom', color=t['ink'], fontsize=8.5, linespacing=1.3,
                transform=ax.get_xaxis_transform())
    ax.set_yticks([4, 3, 1.5, 0.75, 0], ['Price bars', 'News', 'Return, 5 sessions', '10 sessions', '20 sessions'])
    ax.tick_params(axis='y', colors=t['ink2'], labelsize=9)
    ax.set_ylim(-0.5, 4.5)
    ax.set_xlim(left, right)
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %d'))
    fig.text(0.0, -0.02, f"First record ({rec['run_day']}). Inputs end before the record; returns use only "
             "prices after it. KRX sessions (no holidays in this window).", color=t['muted'], fontsize=8,
             transform=fig.transFigure)
    fig.savefig(OUT / f'timeline_{theme}.png', facecolor=t['surface'], bbox_inches='tight', pad_inches=0.2)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    series = market_series()
    checked = check_against_records(series)
    print(f"market series: {len(series)} sessions {series[0]['date']}..{series[-1]['date']}; "
          f"matches records: {checked}")
    for theme in THEMES:
        draw_market(series, theme)
        draw_timeline(theme)
    print('wrote', sorted(p.name for p in OUT.glob('*.png')))


if __name__ == '__main__':
    main()
