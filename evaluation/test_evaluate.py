"""Tests for evaluate.py on small synthetic KRX data.  python3 evaluation/test_evaluate.py"""
import gzip
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402


def sessions(start='2026-11-02', n=40, skip=()):
    out, d = [], date.fromisoformat(start)
    while len(out) < n:
        if d.weekday() < 5 and d.isoformat() not in skip:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def stock(code, days, closes, opens=None, volume=1e6, halted=(), base_override=None):
    """Rows like KRX's: change = close - base, base = previous close unless overridden."""
    rows, prev = [], None
    for i, (d, c) in enumerate(zip(days, closes)):
        if i in halted:
            rows.append(dict(date=d, code=code, open=0.0, high=0.0, low=0.0, close=prev, change=0.0, volume=0.0))
            continue
        base = (base_override or {}).get(i, prev if prev else c)
        o = opens[i] if opens else c
        rows.append(dict(date=d, code=code, open=o, high=max(o, c), low=min(o, c), close=c, change=c - base,
                         volume=volume))
        prev = c
    return rows


def panel(days, *stocks):
    return ev.Panel(pd.DataFrame([r for s in stocks for r in s]), days)


def record(run_day, created_at, as_of, price_eligible=(), llm=None, version='v1'):
    reviews = {}
    for model, (decisions, market) in (llm or {}).items():
        if decisions is None:
            reviews[model] = dict(error='ValueError: rejected', candidates=None,
                                  markets=[dict(market='KR', stance='avoid')])
        else:
            reviews[model] = dict(error=None, candidates=[dict(symbol=s, decision=d) for s, d in decisions.items()],
                                  markets=[dict(market='KR', stance=market)])
    r = dict(run_day=run_day, created_at=created_at, as_of=as_of, entries_after_market_rule=[],
             price_eligible=[dict(symbol=s, price_eligible=True) for s in price_eligible], llm_reviews=reviews)
    if version:
        r['record_version'] = version
    return r


class EntryAndHorizon(unittest.TestCase):
    def test_entry_is_first_open_after_judgment(self):
        days = sessions('2026-11-23', 5)
        p = panel(days, stock('A', days, [100] * 5))
        self.assertEqual(days[p.entry_index('2026-11-23T16:36:36+09:00')], '2026-11-24')
        self.assertEqual(days[p.entry_index('2026-11-24T08:59:00+09:00')], '2026-11-24')
        self.assertEqual(days[p.entry_index('2026-11-24T09:10:05+09:00')], '2026-11-25')
        self.assertEqual(days[p.entry_index('2026-11-24T00:10:05+00:00')], '2026-11-25')   # 09:10 KST in UTC
        self.assertIsNone(p.entry_index('2026-12-31T09:10:00+09:00'))
        with self.assertRaises(ValueError):
            p.entry_index('2026-11-24T09:10:05')                                          # no time zone

    def test_judged_at_is_the_latest_time(self):
        r = dict(created_at='2026-11-24T08:57:00+09:00', news=dict(created_at='2026-11-23T23:58:00+00:00'),
                 llm_reviews={'a': dict(created_at='2026-11-24T00:01:30+00:00'), 'b': dict(created_at=None)})
        stamp = dict(stamped=dict(freetsa=dict(time='2026-11-24T00:02:10Z'), digicert=dict(error='timeout')))
        self.assertEqual(ev.judged_at(r, stamp).isoformat(), '2026-11-24T00:02:10+00:00')
        self.assertEqual(ev.judged_at(r, None).isoformat(), '2026-11-24T00:01:30+00:00')   # after 09:00 KST
        self.assertEqual(ev.aware('Nov  3 07:37:49 2026 GMT').isoformat(), '2026-11-03T07:37:49+00:00')

    def test_holiday_is_skipped(self):
        days = sessions('2026-12-28', 5, skip={'2026-12-31', '2027-01-01'})
        p = panel(days, stock('A', days, [100] * 5))
        self.assertEqual(days[p.entry_index('2026-12-30T10:00:00+09:00')], '2027-01-04')

    def test_horizon_counts_entry_session_as_first(self):
        days = sessions(n=10)
        closes = [100 * 1.01 ** i for i in range(10)]
        p = panel(days, stock('A', days, closes, opens=[c / 1.005 for c in closes]))
        status, gross = p.score('A', 2, 5)
        self.assertEqual(status, 'ok')
        self.assertAlmostEqual(gross, closes[6] / (closes[2] / 1.005) - 1, places=12)
        self.assertEqual(p.score('A', 6, 5)[0], 'pending')     # exit would be session 10, not in the data
        self.assertEqual(p.score('A', None, 5)[0], 'pending')

    def test_split_inside_horizon_is_not_a_loss(self):
        days = sessions(n=8)
        closes = [100, 101, 102, 51.5, 52, 52.5, 53, 53.5]       # 2-for-1 split on session 3
        p = panel(days, stock('A', days, closes, base_override={3: 51.0}))
        status, gross = p.score('A', 1, 5)
        self.assertEqual(status, 'ok')
        self.assertAlmostEqual(gross, (102 / 101) * (51.5 / 51) * (52 / 51.5) * (52.5 / 52) - 1, places=12)
        self.assertGreater(gross, 0)

    def test_data_break_limits(self):
        days = sessions(n=8)
        p = panel(days,
                  stock('BREAK', days, [100, 100, 100, 1000, 1000, 1000, 1000, 1000]),   # base left at 100
                  stock('LIMIT', days, [100, 100, 130, 130, 130, 130, 130, 130]),        # +30%: allowed
                  stock('JUST', days, [100, 100, 130.2, 130.2, 130.2, 130.2, 130.2, 130.2]),
                  stock('ATEXIT', days, [100, 100, 100, 100, 100, 200, 200, 200]),       # exit session 5
                  stock('AFTER', days, [100, 100, 100, 100, 100, 100, 200, 200]))        # after the exit
        self.assertEqual(p.score('BREAK', 1, 5), ('data_break', None))
        self.assertEqual(p.score('LIMIT', 1, 5)[0], 'ok')
        self.assertEqual(p.score('JUST', 1, 5), ('data_break', None))
        self.assertEqual(p.score('ATEXIT', 1, 5), ('data_break', None))
        self.assertEqual(p.score('AFTER', 1, 5), ('ok', 0.0))

    def test_halts(self):
        days = sessions(n=8)
        p = panel(days,
                  stock('EXIT', days, [100, 100, 110, 120, 130, 140, 150, 160], halted={4, 5}),
                  stock('MID', days, [100, 100, 110, 120, 130, 140, 150, 160], halted={2, 3}),
                  stock('ENTRY', days, [100] * 8, halted={1}),
                  stock('GONE', days[:4], [100, 100, 90, 80]))                          # delisted after session 3
        self.assertEqual(p.score('EXIT', 1, 5), ('no_trade_at_exit', 120 / 100 - 1))
        status, gross = p.score('MID', 1, 5)                      # resumes at 130 before the exit (140)
        self.assertEqual(status, 'ok')
        self.assertAlmostEqual(gross, 140 / 100 - 1, places=12)
        self.assertEqual(p.score('ENTRY', 1, 5), ('no_entry', None))
        self.assertEqual(p.score('ZZZ', 1, 5), ('no_entry', None))
        status, gross = p.score('GONE', 1, 5)
        self.assertEqual(status, 'no_trade_at_exit')
        self.assertAlmostEqual(gross, 80 / 100 - 1, places=12)

    def test_quote_only_close_at_exit_is_not_used(self):
        days = sessions(n=8)
        rows = stock('Q', days, [100] * 8)
        rows[5].update(open=0.0, high=0.0, low=0.0, close=90.0, change=-10.0, volume=0.0)   # quote, no trade
        p = panel(days, rows)
        self.assertEqual(p.score('Q', 1, 5), ('no_trade_at_exit', 0.0))


class Universe(unittest.TestCase):
    def test_liquidity_filter(self):
        days = sessions(n=25)
        p = panel(days,
                  stock('LIQ', days, [10_000] * 25, volume=100_000),                   # 1bn a day
                  stock('THIN', days, [10_000] * 25, volume=99_000),                   # 0.99bn
                  stock('SHORT', days[-19:], [10_000] * 19, volume=1e6),               # 19 sessions only
                  stock('HALT', days, [10_000] * 25, volume=1e6, halted={24}),         # not trading on as_of
                  stock('GAPPY', days, [10_000] * 25, volume=100_000, halted={10, 11}))  # halts not counted
        self.assertEqual(sorted(p.liquid(days[-1])), ['GAPPY', 'LIQ'])

    def test_no_look_ahead(self):
        days = sessions(n=30)
        a = panel(days, stock('X', days, [10_000] * 30, volume=100_000))
        later = stock('X', days, [10_000] * 30, volume=100_000)
        for row in later[22:]:
            row['volume'] = 1.0                                   # changes after as_of only
        b = panel(days, later)
        self.assertEqual(a.liquid(days[21]), b.liquid(days[21]))
        self.assertEqual(a.liquid(days[21]), ['X'])

    def test_lookback_window(self):
        days = sessions('2025-01-02', 300)
        p = panel(days, stock('OLD', days[:20] + days[-1:], [10_000] * 21, volume=100_000))   # 20 sessions long ago
        self.assertEqual(p.liquid(days[-1]), [])


class RecordGroups(unittest.TestCase):
    def test_groups(self):
        r = record('d', '2026-11-24T09:10:00+09:00', '2026-11-23', price_eligible=['A', 'B', 'A'],
                   llm={'claude-opus-5-5': ({'A': 'keep', 'B': 'avoid', 'C': 'keep'}, 'avoid'),
                        'gpt-6.1-sol': ({'A': 'keep', 'B': 'review', 'C': 'keep'}, 'caution')})
        g = ev.groups_of(r)
        self.assertEqual(g['price_eligible'], ['A', 'B'])          # duplicate counted once
        self.assertEqual(g['claude-opus-5-5/keep'], ['A', 'C'])
        self.assertEqual(g['both_keep'], ['A', 'C'])
        self.assertEqual(g['both_avoid'], [])
        self.assertEqual(ev.stance(r, 'claude-opus-5-5'), 'avoid')

    def test_rejected_answer_counts_for_nothing(self):
        r = record('d', '2026-11-24T09:10:00+09:00', '2026-11-23',
                   llm={'claude-opus-5-5': (None, None), 'gpt-6.1-sol': ({'A': 'keep'}, 'allow')})
        g = ev.groups_of(r)
        self.assertEqual(g['claude-opus-5-5/keep'], [])
        self.assertEqual(g['both_keep'], [])
        self.assertIsNone(ev.stance(r, 'claude-opus-5-5'))         # its stance is not used either
        self.assertEqual(set(g), set(ev.groups_of({})))           # every group always present

    def test_malformed_parts_are_ignored(self):
        r = dict(price_eligible=[dict(symbol='A', price_eligible=True, market='US'), 'junk'],
                 llm_reviews={'gpt-6.1-sol': dict(error=None, candidates=[None], markets='KR'),
                              'claude-opus-5-5': 'not a dict'})
        self.assertEqual(ev.groups_of(r)['price_eligible'], [])
        self.assertIsNone(ev.stance(r, 'gpt-6.1-sol'))
        self.assertIsNone(ev.stance(r, 'claude-opus-5-5'))


class Scoring(unittest.TestCase):
    def setUp(self):
        self.days = sessions('2026-10-01', 45)     # entries on sessions 26-35: 20-session exits (45-54) not yet
        d = self.days
        up = [10_000 * 1.002 ** i for i in range(45)]
        down = [10_000 * 0.998 ** i for i in range(45)]
        self.panel = panel(d, stock('UP', d, up, volume=200_000), stock('DOWN', d, down, volume=200_000))
        self.up, self.down = up, down
        self.records = [record(d[i], f'{d[i]}T09:10:00+09:00', d[i - 1], price_eligible=['UP'],
                               llm={'claude-opus-5-5': ({'UP': 'keep', 'DOWN': 'avoid'}, 'avoid' if i % 2 else 'allow'),
                                    'gpt-6.1-sol': ({'UP': 'keep', 'DOWN': 'keep'}, 'unknown')})
                        for i in range(25, 35)]

    def test_excess_and_net(self):
        obs, bench = ev.observations(self.records, self.panel)
        row = obs[(obs['group'] == 'price_eligible') & (obs['h'] == 5)].iloc[0]
        e = self.days.index(row['entry'])
        g_up = self.up[e + 4] / self.up[e] - 1
        g_down = self.down[e + 4] / self.down[e] - 1
        self.assertAlmostEqual(row['gross'], g_up, places=12)
        self.assertAlmostEqual(row['net'], g_up - 0.006, places=12)
        self.assertAlmostEqual(row['excess'], g_up - (g_up + g_down) / 2, places=12)
        b = bench[(bench['run_day'] == row['run_day']) & (bench['h'] == 5)].iloc[0]
        self.assertEqual((b['members'], b['scored_members'], b['status']), (2, 2, 'ok'))

    def test_evaluate_questions(self):
        res = ev.evaluate(self.records, self.panel)['v1']
        q = res['5']['questions']
        self.assertTrue(res['5']['primary'])
        self.assertGreater(q['1_price_eligible_vs_benchmark']['mean_excess'], 0)
        self.assertIsNone(q['1_price_eligible_vs_benchmark']['interval'])     # 10 days < 3 x 5
        self.assertGreater(q['2_keep_minus_avoid/claude-opus-5-5']['difference'], 0)
        self.assertIsNone(q['2_keep_minus_avoid/gpt-6.1-sol']['difference'])        # no avoid at all
        self.assertEqual(q['3_benchmark_after_avoid_minus_other/gpt-6.1-sol']['avoid_days'], 0)   # unknown left out
        c = q['3_benchmark_after_avoid_minus_other/claude-opus-5-5']
        self.assertEqual((c['avoid_days'], c['other_days']), (5, 5))
        self.assertEqual(res['5']['groups']['entries_after_market_rule']['stock_days'], 0)   # empty group reported
        self.assertEqual(res['20']['groups']['price_eligible']['status'], {'pending': 10})
        self.assertIn('5 sessions (primary)', ev.markdown(dict(data_through=self.days[-1], records=10,
                                                               versions={'v1': res})))

    def test_benchmark_members_that_cannot_be_scored(self):
        d = self.days
        broken = stock('BRK', d, [10_000] * 33 + [100_000] * 12, volume=200_000)   # data break at session 33
        halted = stock('HLT', d, [10_000] * 45, volume=200_000, halted=set(range(26, 45)))
        p = panel(d, stock('UP', d, self.up, volume=200_000), broken, halted)
        r = record(d[26], f'{d[26]}T09:10:00+09:00', d[25], price_eligible=['UP'])
        obs, bench = ev.observations([r], p)
        b = bench[bench['h'] == 5].iloc[0]
        self.assertEqual((b['members'], b['scored_members']), (3, 2))   # entry 27: HLT never enters; BRK fine to 31
        b = bench[bench['h'] == 10].iloc[0]
        self.assertEqual(b['scored_members'], 1)                        # BRK breaks inside 10 sessions (27-36)
        self.assertAlmostEqual(obs[(obs['h'] == 10)].iloc[0]['excess'], 0.0, places=12)

    def test_no_benchmark(self):
        d = self.days
        p = panel(d, stock('ONLY', d, [10_000] * 45, volume=200_000, halted={28}),   # halted on entry day 28
                  stock('THIN', d, [10_000] * 45, volume=10))                        # trades, but not liquid
        r = record(d[27], f'{d[27]}T09:10:00+09:00', d[26], price_eligible=['ONLY', 'THIN'])
        obs, bench = ev.observations([r], p)
        self.assertEqual(set(bench['status']), {'no_benchmark', 'pending'})            # h=20 exit beyond data
        o5 = obs[obs['h'] == 5].set_index('symbol')['status']
        self.assertEqual((o5['ONLY'], o5['THIN']), ('no_entry', 'no_benchmark'))

    def test_pending_benchmark_makes_stocks_pending(self):
        obs, _ = ev.observations(self.records[-1:], self.panel)
        self.assertTrue((obs[obs['h'] == 20]['status'] == 'pending').all())

    def test_versions(self):
        recs = [dict(r, record_version='v2') if i < 3 else r for i, r in enumerate(self.records)]
        recs[-1] = {k: v for k, v in recs[-1].items() if k != 'record_version'}
        res = ev.evaluate(recs, self.panel)
        self.assertEqual(sorted(res), ['unversioned', 'v1', 'v2'])
        self.assertEqual(res['v2']['5']['groups']['price_eligible']['record_days'], 3)
        self.assertEqual(res['unversioned']['5']['groups']['price_eligible']['record_days'], 1)

    def test_records_sharing_an_entry_count_once(self):
        d = self.days
        a = record(d[25], f'{d[25]}T09:10:00+09:00', d[24], price_eligible=['UP'])
        b = record(d[25] + 'b', f'{d[25]}T12:00:00+09:00', d[24], price_eligible=['UP', 'DOWN'])   # same entry
        g = ev.evaluate([a, b], self.panel)['v1']['5']['groups']
        self.assertEqual((g['price_eligible']['record_days'], g['price_eligible']['stock_days']), (1, 2))
        self.assertEqual(g['benchmark']['record_days'], 1)

    def test_unstamped_records_are_not_scored(self):
        recs = [dict(r, _stamp='ok') for r in self.records]
        recs[0]['_stamp'] = 'hash_mismatch'
        g = ev.evaluate(recs, self.panel)['v1']['5']['groups']
        self.assertEqual(g['price_eligible']['record_days'], 9)

    def test_as_of_must_be_a_session(self):
        with self.assertRaises(ValueError):
            ev.check_sessions([dict(as_of='2026-10-03')], ['2026-10-01', '2026-10-02', '2026-10-05'])
        ev.check_sessions([dict(as_of='2026-10-09')], ['2026-10-01', '2026-10-02'])   # later than the data: fine


class Bootstrap(unittest.TestCase):
    def obs(self, days, values):
        return pd.DataFrame(dict(entry=days, excess=values))

    def test_constant_excess_gives_a_point_interval(self):
        days = [f'd{i:02d}' for i in range(30)]
        iv, usable = ev.mean_interval(days, self.obs(days * 2, [0.01] * 60), 5)
        self.assertEqual([round(x, 12) for x in iv], [0.01, 0.01])
        self.assertEqual(usable, 1.0)

    def test_interval_is_deterministic_and_covers_the_mean(self):
        rng = np.random.default_rng(1)
        days = [f'd{i:02d}' for i in range(40)]
        x = self.obs(days * 5, rng.normal(0.002, 0.03, 200))
        a, b = ev.mean_interval(days, x, 5), ev.mean_interval(days, x, 5)
        self.assertEqual(a, b)
        self.assertLess(a[0][0], x['excess'].mean())
        self.assertGreater(a[0][1], x['excess'].mean())

    def test_minimum_blocks(self):
        days = [f'd{i:02d}' for i in range(59)]
        x = self.obs(days, np.linspace(-0.01, 0.01, 59))
        self.assertIsNone(ev.mean_interval(days, x, 20)[0])        # 59 < 3 x 20
        self.assertIsNotNone(ev.mean_interval(days, x, 19)[0])
        one_day = self.obs(['d00'] * 5, [0.04] * 5)                  # many benchmark days, group on one day
        self.assertEqual(ev.mean_interval(days, one_day, 5), (None, None))

    def test_difference_needs_both_sides(self):
        days = [f'd{i:02d}' for i in range(40)]
        keep = self.obs(days, [0.02] * 40)
        avoid_few = self.obs(days[:10], [0.0] * 10)
        self.assertEqual(ev.difference_interval(days, keep, avoid_few, 5), (None, None))
        iv, usable = ev.difference_interval(days, keep, self.obs(days[:20], [0.0] * 20), 5)
        self.assertEqual([round(v, 12) for v in iv], [0.02, 0.02])
        self.assertGreater(usable, 0.9)

    def test_blocks_wrap_and_have_the_right_shape(self):
        idx = ev._draws(7, 3, np.random.default_rng(0))
        self.assertEqual(idx.shape, (ev.DRAWS, 7))
        self.assertTrue(((idx[:, 1] - idx[:, 0]) % 7 == 1).all())   # first block is consecutive (mod n)


class Stamps(unittest.TestCase):
    def test_load_records_checks_stamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec, st = Path(tmp) / 'records', Path(tmp) / 'stamps'
            rec.mkdir(); st.mkdir()
            base = dict(record_version='v1', as_of='2026-11-20', run_day='x', created_at='2026-11-23T16:36:36+09:00',
                        llm_reviews={'gpt-6.1-sol': dict(created_at='2026-11-23T07:37:49+00:00')})
            files = {}
            for name in ('2026-11-23', '2026-11-24', '2026-11-25', '2026-11-26'):
                files[name] = rec / f'{name}.json'
                files[name].write_text(json.dumps(dict(base, run_day=name)))
            import hashlib
            sha = lambda n: hashlib.sha256(files[n].read_bytes()).hexdigest()  # noqa: E731
            good = lambda n, t: dict(record=f'{n}.json', sha256=sha(n), stamped=dict(  # noqa: E731
                freetsa=dict(granted=True, imprint_matches=True, time=t), digicert=dict(error='timeout')))
            (st / '2026-11-23.json').write_text(json.dumps(good('2026-11-23', 'Nov 23 07:37:50 2026 GMT')))
            (st / '2026-11-24.json').write_text(json.dumps(dict(good('2026-11-24', '2026-11-24T00:13:07Z'), sha256='0' * 64)))
            (st / '2026-11-25.json').write_text(json.dumps(dict(good('2026-11-25', '2026-11-25T00:14:13Z'),
                                                                stamped=dict(freetsa=dict(granted=False)))))
            out = {r['run_day']: r for r in ev.load_records(rec, st)}
        self.assertEqual([out[n]['_stamp'] for n in sorted(out)], ['ok', 'hash_mismatch', 'unstamped', 'unstamped'])
        self.assertEqual(out['2026-11-23']['_judged_at'], '2026-11-23T07:37:50+00:00')    # old openssl format


class Files(unittest.TestCase):
    """read_days and fetch_missing on a temporary cache."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.path_for = lambda board, day: root / board / f'{day:%Y%m%d}.json.gz'
        self.patch = patch.object(ev, 'path_for', self.path_for)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def answer(self, rows):
        return json.dumps({'OutBlock_1': rows}).encode()

    def row(self, code, close='1,000', opn='990'):
        return dict(ISU_CD=code, TDD_OPNPRC=opn, TDD_HGPRC='1,010', TDD_LWPRC='980', TDD_CLSPRC=close,
                    CMPPREVDD_PRC='10', ACC_TRDVOL='5,000')

    def write(self, board, day, rows):
        p = self.path_for(board, date.fromisoformat(day))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(self.answer(rows)))

    def test_read_days(self):
        self.write('KOSPI', '2026-11-02', [self.row('A')])
        self.write('KOSDAQ', '2026-11-02', [self.row('B', opn='-')])
        self.write('KOSPI', '2026-11-03', [])                        # holiday
        self.write('KOSDAQ', '2026-11-03', [])
        self.write('KOSPI', '2026-11-04', [self.row('A')])
        self.write('KOSDAQ', '2026-11-04', [self.row('B')])
        self.write('KOSPI', '2026-11-06', [self.row('A')])          # 11-05 missing: stop before it
        self.write('KOSDAQ', '2026-11-06', [self.row('B')])
        df, s = ev.read_days(date(2026, 11, 2), date(2026, 11, 6))
        self.assertEqual(s, ['2026-11-02', '2026-11-04'])
        self.assertEqual(df.loc[df['code'] == 'A', 'close'].tolist(), [1000.0, 1000.0])
        self.assertTrue(np.isnan(df.loc[(df['code'] == 'B') & (df['date'] == '2026-11-02'), 'open'].iloc[0]))

    def test_one_board_empty_is_an_error(self):
        self.write('KOSPI', '2026-11-02', [self.row('A')])
        self.write('KOSDAQ', '2026-11-02', [])
        with self.assertRaises(ValueError):
            ev.read_days(date(2026, 11, 2), date(2026, 11, 2))

    def test_empty_answer_cached_only_when_later_data_exist(self):
        def fetch(board, day):
            return self.answer([] if day >= date(2026, 11, 4) or day == date(2026, 11, 3) else [self.row('A')])
        # 11-03 empty but 11-04 also empty: nothing later, so neither is kept
        ev.fetch_missing(date(2026, 11, 2), date(2026, 11, 4), progress=lambda m: None, fetch=fetch)
        have = lambda d: self.path_for('KOSPI', date.fromisoformat(d)).exists()  # noqa: E731
        self.assertEqual([have(d) for d in ('2026-11-02', '2026-11-03', '2026-11-04')], [True, False, False])

        def fetch2(board, day):
            return self.answer([] if day == date(2026, 11, 3) else [self.row('A')])
        ev.fetch_missing(date(2026, 11, 2), date(2026, 11, 4), progress=lambda m: None, fetch=fetch2)
        self.assertEqual([have(d) for d in ('2026-11-02', '2026-11-03', '2026-11-04')], [True, True, True])

    def test_cached_empty_day_is_asked_again(self):
        self.write('KOSPI', '2026-11-02', [])                        # saved too early by another downloader
        self.write('KOSDAQ', '2026-11-02', [])
        self.write('KOSPI', '2026-11-03', [self.row('A')])          # later data already cached
        self.write('KOSDAQ', '2026-11-03', [self.row('B')])
        asked = []

        def fetch(board, day):
            asked.append((board, day))
            return self.answer([self.row('A')])                     # KRX has published it now
        ev.fetch_missing(date(2026, 11, 2), date(2026, 11, 3), progress=lambda m: None, fetch=fetch,
                         recheck_from=date(2026, 11, 2))
        self.assertEqual(sorted(b for b, _ in asked), ['KOSDAQ', 'KOSPI'])
        self.assertEqual(ev.read_days(date(2026, 11, 2), date(2026, 11, 3))[1], ['2026-11-02', '2026-11-03'])

    def test_real_holiday_stays_and_later_cache_is_read(self):
        self.write('KOSPI', '2026-11-03', [self.row('A')])
        self.write('KOSDAQ', '2026-11-03', [self.row('B')])
        ev.fetch_missing(date(2026, 11, 2), date(2026, 11, 3), progress=lambda m: None,
                         fetch=lambda board, day: self.answer([]))   # 11-02 is a holiday; 11-03 read from cache
        self.assertTrue(self.path_for('KOSPI', date(2026, 11, 2)).exists())
        self.assertEqual(ev.read_days(date(2026, 11, 2), date(2026, 11, 3))[1], ['2026-11-03'])


if __name__ == '__main__':
    unittest.main()
