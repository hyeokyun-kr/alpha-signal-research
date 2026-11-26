"""Score the forward record (rules: EVALUATION.md, PREREGISTRATION.md and its addendum).

  python3 evaluation/evaluate.py              # fetch missing KRX days, score, write evaluation/results/
  python3 evaluation/evaluate.py --no-fetch   # use only KRX days already on this computer

KRX answers are cached with study/fetch_krx.py's layout (DATA/raw/<board>/<year>/<yyyymmdd>.json.gz).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import sys
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'study'))
from fetch_krx import BOARDS, DATA, PAUSE, get, path_for  # noqa: E402

HORIZONS = (5, 10, 20)
PRIMARY_HORIZON = 5
COST = 0.006                      # round trip, 0.3% each way (policy cost_rate)
MAX_UP = 0.301                    # above KRX's +30% limit: the base price was not adjusted
LIQUIDITY_KRW = 1e9               # benchmark: 20-session average traded value
LIQUIDITY_DAYS = 20
LOOKBACK_DAYS = 400               # calendar days searched for those 20 sessions (the app keeps about a year)
MODELS = ('claude-opus-5-5', 'gpt-6.1-sol')
DECISIONS = ('keep', 'review', 'avoid')
DRAWS, SEED, LEVEL = 10_000, 0, 0.90
MIN_BLOCKS = 3                    # an interval needs at least 3h record days in the group
KST = ZoneInfo('Asia/Seoul')
OPEN = time(9, 0)
SCORED = ('ok', 'no_trade_at_exit')
COLUMNS = {'ISU_CD': 'code', 'TDD_OPNPRC': 'open', 'TDD_HGPRC': 'high', 'TDD_LWPRC': 'low',
           'TDD_CLSPRC': 'close', 'CMPPREVDD_PRC': 'change', 'ACC_TRDVOL': 'volume'}


# ---------- inputs ----------

def aware(ts: str) -> datetime:
    """ISO 8601 with a time zone, or openssl's 'Nov 23 07:37:49 2026 GMT' (the first record's stamps)."""
    if ts.endswith(' GMT'):
        return datetime.strptime(' '.join(ts.split()), '%b %d %H:%M:%S %Y GMT').replace(tzinfo=ZoneInfo('UTC'))
    t = datetime.fromisoformat(ts.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError(f'time without a time zone: {ts}')
    return t


def judged_at(record: dict, stamp: dict | None) -> datetime:
    """The latest moment the record can claim: its start, its news, each LLM answer, its timestamps."""
    times = [record['created_at'], (record.get('news') or {}).get('created_at')]
    times += [v.get('created_at') for v in (record.get('llm_reviews') or {}).values() if isinstance(v, dict)]
    times += [s.get('time') for s in ((stamp or {}).get('stamped') or {}).values() if isinstance(s, dict)]
    return max(aware(t) for t in times if t)


def stamp_status(record_file: Path, stamp: dict | None) -> str:
    """'ok' when stamps/<run day>.json names this file, carries its SHA-256 and at least one authority
    granted a matching timestamp."""
    if not stamp:
        return 'unstamped'
    if stamp.get('record') != record_file.name or stamp.get('sha256') != hashlib.sha256(record_file.read_bytes()).hexdigest():
        return 'hash_mismatch'
    ok = [v for v in (stamp.get('stamped') or {}).values()
          if isinstance(v, dict) and v.get('granted') and v.get('imprint_matches')]
    return 'ok' if ok else 'unstamped'


def load_records(folder: Path, stamps: Path | None = None) -> list[dict]:
    """Every record, with `_stamp` (stamp_status) and `_judged_at`. Only `_stamp == 'ok'` records are scored."""
    out = []
    for p in sorted(folder.glob('20*.json')):
        r = json.loads(p.read_text(encoding='utf-8'))
        f = (stamps / p.name) if stamps else None
        stamp = json.loads(f.read_text()) if f and f.exists() else None
        r['_stamp'] = stamp_status(p, stamp)
        r['_judged_at'] = judged_at(r, stamp if r['_stamp'] == 'ok' else None).isoformat()
        out.append(r)
    return out


def weekdays(start: date, end: date):
    return [start + timedelta(n) for n in range((end - start).days + 1) if (start + timedelta(n)).weekday() < 5]


def _empty(raw: bytes) -> bool:
    return not json.loads(raw)['OutBlock_1']


def _cached_empty(board, day) -> bool:
    p = path_for(board, day)
    return p.exists() and _empty(gzip.decompress(p.read_bytes()))


def _save(board, day, raw):
    p = path_for(board, day)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.partial')
    tmp.write_bytes(gzip.compress(raw))
    tmp.rename(p)


def fetch_missing(start: date, end: date, progress=print, fetch=None, recheck_from: date | None = None):
    """Download KRX days not yet cached. An empty answer (holiday, or not yet published) is cached only
    once a later weekday has a non-empty answer for the same board; otherwise it is asked again next run.
    Cached empty answers from `recheck_from` on are asked again too (the cache is shared with study/,
    whose downloader keeps every empty answer). `fetch(board, day) -> raw bytes` replaces KRX in tests."""
    days = weekdays(start, end)
    todo = [(b, d) for d in days for b in BOARDS
            if not path_for(b, d).exists() or (recheck_from and d >= recheck_from and _cached_empty(b, d))]
    if not todo:
        return 0
    if fetch is None:
        sys.path.insert(0, str(ROOT / 'frozen'))
        import providers  # only for the shared key lookup
        key = providers.key('KRX_API_KEY')

        def fetch(board, day):
            raw = get(BOARDS[board], day, key)
            clock.sleep(PAUSE)
            return raw
    got, saved = {}, 0
    for board, day in todo:                     # non-empty answers are kept at once
        got[board, day] = raw = fetch(board, day)
        if not _empty(raw):
            _save(board, day, raw)
            saved += 1

    def later_data(board, day):
        for d in days:
            if d <= day:
                continue
            raw = got.get((board, d))
            if raw is None and path_for(board, d).exists():
                raw = gzip.decompress(path_for(board, d).read_bytes())
            if raw is not None and not _empty(raw):
                return True
        return False
    for (board, day), raw in got.items():
        if not _empty(raw):
            continue
        if later_data(board, day):
            if not path_for(board, day).exists():
                _save(board, day, raw)
                saved += 1
        elif path_for(board, day).exists():     # a cached "holiday" with nothing after it yet: ask again later
            path_for(board, day).unlink()
    progress(f'fetched {len(got)} KRX answers, cached {saved}')
    return saved


def read_days(start: date, end: date) -> tuple[pd.DataFrame, list[str]]:
    """Rows for cached days in [start, end] and the KRX sessions among them. Stops at the first weekday
    without a cached answer, so the data never skip a day; a day with only one board empty is an error."""
    frames, sessions = [], []
    for d in weekdays(start, end):
        paths = {b: path_for(b, d) for b in BOARDS}
        if not all(p.exists() for p in paths.values()):
            break
        day_rows = {b: json.loads(gzip.decompress(p.read_bytes()))['OutBlock_1'] for b, p in paths.items()}
        empty = [b for b, rows in day_rows.items() if not rows]
        if len(empty) == len(BOARDS):
            continue
        if empty:
            raise ValueError(f'{d}: KRX answer empty for {empty[0]} only; delete {paths[empty[0]]} and run again')
        sessions.append(d.isoformat())
        for rows in day_rows.values():
            f = pd.DataFrame(rows)[list(COLUMNS)].rename(columns=COLUMNS)
            f.insert(0, 'date', d.isoformat())
            frames.append(f)
    if not frames:
        return pd.DataFrame(columns=['date', *COLUMNS.values()]), sessions
    df = pd.concat(frames, ignore_index=True)
    for c in ('open', 'high', 'low', 'close', 'change', 'volume'):
        df[c] = pd.to_numeric(df[c].astype(str).str.replace(',', '', regex=False), errors='coerce')
    return df, sessions


# ---------- prices ----------

class Panel:
    """Session x stock tables: open, close, close / base price, traded flag, traded value."""

    def __init__(self, df: pd.DataFrame, sessions: list[str]):
        self.sessions = list(sessions)
        self.index = {s: i for i, s in enumerate(self.sessions)}
        df = df[df['date'].isin(self.index)].drop_duplicates(['date', 'code'], keep='last')
        codes = sorted(df['code'].unique())

        def table(values):
            return (df.assign(v=values).pivot(index='date', columns='code', values='v')
                    .reindex(index=self.sessions, columns=codes))
        base = df['close'] - df['change']
        traded = (df[['open', 'high', 'low', 'close']] > 0).all(axis=1)
        self.open = table(df['open'].where(traded))
        self.close = table(df['close'].where(df['close'] > 0))
        self.rel = table((df['close'] / base).where((df['close'] > 0) & (base > 0))).fillna(1.0)
        self.traded = table(traded.astype(float)).fillna(0).astype(bool)
        self.value = table((df['close'] * df['volume']).where(traded))
        self.col = {c: i for i, c in enumerate(codes)}

    def entry_index(self, judged: str):
        """First session whose 09:00 KST opening is after `judged`."""
        t = aware(judged)
        for i, s in enumerate(self.sessions):
            if datetime.combine(date.fromisoformat(s), OPEN, KST) > t:
                return i
        return None

    def score(self, code: str, e: int | None, h: int):
        """(status, return before costs) for buying at the open of session e and holding h sessions."""
        if e is None:
            return 'pending', None
        j = self.col.get(code)
        if j is None or not self.traded.iat[e, j]:
            return 'no_entry', None
        x = e + h - 1
        if x >= len(self.sessions):
            return 'pending', None
        status, end = 'ok', x
        if not self.traded.iat[x, j]:                      # halted or delisted: its last traded close
            status = 'no_trade_at_exit'
            end = e + int(np.flatnonzero(self.traded.iloc[e:x + 1, j].to_numpy())[-1])
        rel = self.rel.iloc[e + 1:end + 1, j].to_numpy()
        if (rel - 1 > MAX_UP).any():
            return 'data_break', None
        return status, float(self.close.iat[e, j] / self.open.iat[e, j] * np.prod(rel) - 1)

    def liquid(self, as_of: str) -> list[str]:
        """Stocks that traded on as_of with a 20-session average traded value of at least KRW 1bn
        (their last 20 trading sessions within LOOKBACK_DAYS before as_of; nothing after as_of)."""
        i = self.index[as_of]
        first = (date.fromisoformat(as_of) - timedelta(days=LOOKBACK_DAYS)).isoformat()
        v = self.value.iloc[:i + 1]
        v = v[v.index >= first]
        out = []
        for code in v.columns[v.iloc[-1].notna().to_numpy()]:
            last = v[code].dropna().to_numpy()[-LIQUIDITY_DAYS:]
            if len(last) == LIQUIDITY_DAYS and last.mean() >= LIQUIDITY_KRW:
                out.append(code)
        return out


# ---------- record contents ----------

def _symbols(items) -> list[str]:
    out = []
    for s in items or []:
        if isinstance(s, dict) and s.get('market', 'KR') == 'KR' and s.get('symbol') and s['symbol'] not in out:
            out.append(s['symbol'])
    return out


def groups_of(record: dict) -> dict[str, list[str]]:
    """Group name -> symbols, for one record (every group present, possibly empty, no duplicates)."""
    g = {'entries_after_market_rule': _symbols(record.get('entries_after_market_rule')),
         'price_eligible': _symbols(s for s in record.get('price_eligible') or []
                                   if isinstance(s, dict) and s.get('price_eligible'))}
    decisions = {}
    for model in MODELS:
        review = (record.get('llm_reviews') or {}).get(model)
        review = review if isinstance(review, dict) else {}
        cands = review.get('candidates')
        valid = not review.get('error') and isinstance(cands, list)
        decisions[model] = {c['symbol']: c.get('decision') for c in cands
                            if isinstance(c, dict) and c.get('symbol') and c.get('market', 'KR') == 'KR'} if valid else {}
        for d in DECISIONS:
            g[f'{model}/{d}'] = [s for s, x in decisions[model].items() if x == d]
    a, b = decisions[MODELS[0]], decisions[MODELS[1]]
    for d in DECISIONS:
        g[f'both_{d}'] = [s for s in a if a[s] == d and b.get(s) == d]
    return g


def stance(record: dict, model: str):
    review = (record.get('llm_reviews') or {}).get(model)
    review = review if isinstance(review, dict) else {}
    markets = review.get('markets')
    if review.get('error') or not isinstance(markets, list):
        return None
    for m in markets:
        if isinstance(m, dict) and m.get('market') == 'KR':
            return m.get('stance')
    return None


# ---------- scoring ----------

def observations(records: list[dict], panel: Panel) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(one row per record, group, stock and horizon; one row per record and horizon for the benchmark)."""
    rows, bench_rows = [], []
    for r in records:
        e = panel.entry_index(r.get('_judged_at') or r['created_at'])
        members = panel.liquid(r['as_of']) if r['as_of'] in panel.index else []
        common = dict(version=r.get('record_version') or 'unversioned', run_day=r['run_day'], as_of=r['as_of'],
                      entry=panel.sessions[e] if e is not None else None)
        for h in HORIZONS:
            scored = [panel.score(c, e, h) for c in members]
            ok = [g for s, g in scored if s in SCORED]
            if e is None or e + h - 1 >= len(panel.sessions) or r['as_of'] not in panel.index:
                bench_status, bench = 'pending', None
            elif ok:
                bench_status, bench = 'ok', float(np.mean(ok))
            else:
                bench_status, bench = 'no_benchmark', None
            bench_rows.append(dict(common, h=h, status=bench_status, benchmark=bench, members=len(members),
                                   scored_members=len(ok), **{f'stance/{m}': stance(r, m) for m in MODELS}))
            for group, symbols in groups_of(r).items():
                for symbol in symbols:
                    status, gross = panel.score(symbol, e, h)
                    if status in SCORED and bench is None:
                        status, gross = bench_status, None
                    rows.append(dict(common, h=h, group=group, symbol=symbol, status=status, gross=gross,
                                     net=None if gross is None else gross - COST,
                                     excess=None if gross is None else gross - bench))
    cols = ['version', 'run_day', 'as_of', 'entry', 'h', 'group', 'symbol', 'status', 'gross', 'net', 'excess']
    return pd.DataFrame(rows, columns=cols), pd.DataFrame(bench_rows)


def _draws(n: int, block: int, rng) -> np.ndarray:
    """DRAWS x n day indices: circular moving blocks of length `block`."""
    block = max(1, min(block, n))
    k = math.ceil(n / block)
    starts = rng.integers(0, n, size=(DRAWS, k))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % n
    return idx.reshape(DRAWS, -1)[:, :n]


def _per_day(days, x, column):
    pos = {d: i for i, d in enumerate(days)}
    s, n = np.zeros(len(days)), np.zeros(len(days))
    for d, v in zip(x['entry'], x[column]):
        s[pos[d]] += v
        n[pos[d]] += 1
    return s, n


def _percentiles(values):
    lo, hi = np.percentile(values, [(1 - LEVEL) / 2 * 100, (1 + LEVEL) / 2 * 100])
    return [float(lo), float(hi)]


def enough(x: pd.DataFrame, h: int) -> bool:
    return x['entry'].nunique() >= MIN_BLOCKS * h


def mean_interval(days: list[str], x: pd.DataFrame, h: int, column='excess'):
    """(interval, share of usable draws) for the pooled mean of `column`, resampling the entry sessions
    `days` (all with a scored benchmark, in order) in blocks of h. None unless the group has >= 3h of them."""
    if not enough(x, h):
        return None, None
    s, n = _per_day(days, x, column)
    idx = _draws(len(days), h, np.random.default_rng(SEED))
    c = n[idx].sum(axis=1)
    usable = c > 0
    means = s[idx].sum(axis=1)[usable] / c[usable]
    return _percentiles(means), float(usable.mean())


def difference_interval(days: list[str], a: pd.DataFrame, b: pd.DataFrame, h: int, column='excess'):
    """(interval, share of usable draws) for mean(a) - mean(b). None unless each side has >= 3h days."""
    if not (enough(a, h) and enough(b, h)):
        return None, None
    (sa, na), (sb, nb) = _per_day(days, a, column), _per_day(days, b, column)
    idx = _draws(len(days), h, np.random.default_rng(SEED))
    ca, cb = na[idx].sum(axis=1), nb[idx].sum(axis=1)
    usable = (ca > 0) & (cb > 0)
    diff = sa[idx].sum(axis=1)[usable] / ca[usable] - sb[idx].sum(axis=1)[usable] / cb[usable]
    return _percentiles(diff), float(usable.mean())


def summary(x: pd.DataFrame, days: list[str], h: int, statuses: pd.Series):
    out = dict(record_days=int(x['entry'].nunique()), stock_days=len(x),
               blocks=round(x['entry'].nunique() / h, 2),
               status={k: int(v) for k, v in statuses.value_counts().items()})
    if len(x):
        iv, usable = mean_interval(days, x, h)
        out.update(mean_net=float(x['net'].mean()), median_net=float(x['net'].median()),
                   mean_excess=float(x['excess'].mean()), median_excess=float(x['excess'].median()),
                   hit_rate=float((x['excess'] > 0).mean()), interval_mean_excess=iv, usable_draws=usable)
    return out


def evaluate(records: list[dict], panel: Panel) -> dict:
    records = [r for r in records if r.get('_stamp', 'ok') == 'ok']
    obs, bench = observations(records, panel)
    out = {}
    for version in sorted({r.get('record_version') or 'unversioned' for r in records}):
        o, b = obs[obs['version'] == version], bench[bench['version'] == version]
        res = {}
        for h in HORIZONS:
            bh = b[(b['h'] == h) & (b['status'] == 'ok')].sort_values(['entry', 'run_day'])
            days = list(dict.fromkeys(bh['entry']))
            # Records made on a weekday holiday share the next record's entry: the same stock-day counts once.
            oh = o[o['h'] == h].sort_values(['entry', 'run_day']).drop_duplicates(['entry', 'group', 'symbol'])
            scored = oh[oh['status'].isin(SCORED)]
            groups = {g: summary(scored[scored['group'] == g], days, h, oh.loc[oh['group'] == g, 'status'])
                      for g in groups_of({})}
            bnet = bh['benchmark'] - COST
            groups['benchmark'] = dict(record_days=len(days), mean_net=float(bnet.mean()) if len(bh) else None,
                                       median_net=float(bnet.median()) if len(bh) else None,
                                       mean_members=float(bh['members'].mean()) if len(bh) else None,
                                       status={k: int(v) for k, v in b.loc[b['h'] == h, 'status'].value_counts().items()})
            questions = {}
            pe = scored[scored['group'] == 'price_eligible']
            iv, usable = mean_interval(days, pe, h)
            questions['1_price_eligible_vs_benchmark'] = dict(
                mean_excess=groups['price_eligible'].get('mean_excess'), interval=iv, usable_draws=usable,
                days=int(pe['entry'].nunique()))
            for who in (*MODELS, 'both'):
                pre = f'{who}/' if who != 'both' else 'both_'
                keep, avoid = scored[scored['group'] == pre + 'keep'], scored[scored['group'] == pre + 'avoid']
                diff = (keep['excess'].mean() - avoid['excess'].mean()) if len(keep) and len(avoid) else None
                iv, usable = difference_interval(days, keep, avoid, h)
                questions[f'2_keep_minus_avoid/{who}'] = dict(
                    keep=len(keep), avoid=len(avoid), keep_days=int(keep['entry'].nunique()),
                    avoid_days=int(avoid['entry'].nunique()), difference=None if diff is None else float(diff),
                    interval=iv, usable_draws=usable)
            for m in MODELS:
                s = bh[f'stance/{m}']
                sub = bh[s.isin(['avoid', 'allow', 'caution'])].assign(value=lambda t: t['benchmark'])
                days_m = list(dict.fromkeys(sub['entry']))
                av, other = sub[sub[f'stance/{m}'] == 'avoid'], sub[sub[f'stance/{m}'] != 'avoid']
                diff = (av['value'].mean() - other['value'].mean()) if len(av) and len(other) else None
                iv, usable = difference_interval(days_m, av, other, h, column='value')
                questions[f'3_benchmark_after_avoid_minus_other/{m}'] = dict(
                    avoid_days=int(av['entry'].nunique()), other_days=int(other['entry'].nunique()), difference=None if diff is None else float(diff),
                    interval=iv, usable_draws=usable)
            res[str(h)] = dict(primary=h == PRIMARY_HORIZON, groups=groups, questions=questions)
        out[version] = res
    return out


def check_sessions(records: list[dict], sessions: list[str]):
    """Every as_of up to the last session must itself be a session, or the data have a gap."""
    if not sessions:
        return
    have = set(sessions)
    bad = sorted({r['as_of'] for r in records if r['as_of'] <= sessions[-1] and r['as_of'] not in have})
    if bad:
        raise ValueError(f'records with as_of not among the KRX sessions in the data: {bad}')


def markdown(result: dict) -> str:
    skipped = ', '.join(f'{k} {v}' for k, v in result.get('records_not_scored', {}).items()) or 'none'
    lines = [f"# Forward record score, data through {result['data_through']}", '',
             f"{result['records']} records (not scored: {skipped}). Days = entry sessions. Rules: evaluation/EVALUATION.md. Returns on adjusted prices; net = after "
             '0.6% round trip; excess = return minus the benchmark on the same days. Groups average stock-days; '
             'the benchmark averages days. Intervals: 90%, block bootstrap, only with at least 3 blocks '
             f'(3h days). Primary horizon: {PRIMARY_HORIZON} sessions.', '']

    def pct(v):
        return '' if v is None else f'{v * 100:+.2f}%'

    def span(iv):
        return '' if not iv else f'{pct(iv[0])} to {pct(iv[1])}'
    for version, res in result['versions'].items():
        lines += [f'## {version}', '']
        for h, r in res.items():
            lines += [f"### {h} sessions{' (primary)' if r['primary'] else ''}", '',
                      '| Group | Days | Stock-days | Mean net | Mean excess | 90% interval | Usable draws | Median excess | Hit rate | Left out / pending |',
                      '| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |']
            for g, s in r['groups'].items():
                other = ', '.join(f'{k} {v}' for k, v in s.get('status', {}).items() if k not in SCORED)
                if g == 'benchmark':
                    lines.append(f"| benchmark | {s['record_days']} | | {pct(s['mean_net'])} | | | | | | {other} |")
                    continue
                hit = '' if s.get('hit_rate') is None else f"{s['hit_rate']:.0%}"
                use = '' if s.get('usable_draws') is None else f"{s['usable_draws']:.0%}"
                lines.append(f"| {g} | {s['record_days']} | {s['stock_days']} | {pct(s.get('mean_net'))} | "
                             f"{pct(s.get('mean_excess'))} | {span(s.get('interval_mean_excess'))} | {use} | "
                             f"{pct(s.get('median_excess'))} | {hit} | {other} |")
            lines += ['', '| Question | Value | 90% interval | Usable draws | n |', '| --- | ---: | --- | ---: | --- |']
            for q, v in r['questions'].items():
                val = v.get('mean_excess', v.get('difference'))
                n = ', '.join(f'{k} {v[k]}' for k in ('days', 'keep', 'avoid', 'keep_days', 'avoid_days', 'other_days') if k in v)
                use = '' if v.get('usable_draws') is None else f"{v['usable_draws']:.0%}"
                lines.append(f"| {q} | {pct(val)} | {span(v.get('interval'))} | {use} | {n} |")
            lines.append('')
    return '\n'.join(lines) + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--no-fetch', action='store_true')
    ap.add_argument('--records', default=str(ROOT / 'records'))
    ap.add_argument('--stamps', default=str(ROOT / 'stamps'))
    ap.add_argument('--out', default=str(ROOT / 'evaluation' / 'results'))
    args = ap.parse_args()
    records = load_records(Path(args.records), Path(args.stamps))
    if not records:
        raise SystemExit('no records')
    start = min(date.fromisoformat(r['as_of']) for r in records) - timedelta(days=LOOKBACK_DAYS)
    end = datetime.now(KST).date() - timedelta(days=1)
    if not args.no_fetch:
        fetch_missing(start, end, recheck_from=min(date.fromisoformat(r['as_of']) for r in records))
    df, sessions = read_days(start, end)
    check_sessions(records, sessions)
    panel = Panel(df, sessions)
    result = dict(computed_at=datetime.now(KST).isoformat(timespec='seconds'),
                  data_through=sessions[-1] if sessions else None, records=len(records),
                  records_not_scored={k: sum(r['_stamp'] == k for r in records)
                                      for k in ('unstamped', 'hash_mismatch') if any(r['_stamp'] == k for r in records)},
                  versions=evaluate(records, panel))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"score_{result['data_through']}"
    (out / f'{stem}.json').write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    (out / f'{stem}.md').write_text(markdown(result), encoding='utf-8')
    print(f'{stem}.json / .md written', flush=True)


if __name__ == '__main__':
    main()
