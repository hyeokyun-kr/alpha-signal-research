"""How often the keep-minus-avoid interval excludes zero when there is no effect (EVALUATION.md, primary horizon).

  python3 evaluation/calibrate.py      # needs the KRX cache for 2026 (fetch with evaluate.py or study/fetch_krx.py)

Made-up records on real 2026 KRX data: each session from 2026-05-04 to 2026-10-23 (116 days), five
liquid stocks drawn at random as targets, then keep / review / avoid labels drawn at random 300 times. The
labels carry no information, so a correct 90% interval would exclude zero in about 10% of trials.
Bootstrap draws are cut to 2,000 per interval for speed (the evaluation uses 10,000).
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402

TRIALS = 300


def main():
    ev.DRAWS = 2000
    df, sessions = ev.read_days(date(2026, 1, 1), date(2026, 11, 25))
    p = ev.Panel(df, sessions)
    rng = np.random.default_rng(3)
    records = []
    for i in range(sessions.index('2026-05-04'), sessions.index('2026-10-26')):
        d, as_of = sessions[i], sessions[i - 1]
        picks = rng.choice(p.liquid(as_of), 5, replace=False)
        records.append(dict(record_version='v1', run_day=d, created_at=f'{d}T09:10:05+09:00', as_of=as_of,
                            entries_after_market_rule=[], llm_reviews={},
                            price_eligible=[dict(symbol=s, price_eligible=True) for s in picks]))
    obs, bench = ev.observations(records, p)
    print('record days', len(records))
    for h in ev.HORIZONS:
        o = obs[(obs.h == h) & (obs.group == 'price_eligible') & obs.status.isin(ev.SCORED)]
        days = list(dict.fromkeys(bench[(bench.h == h) & (bench.status == 'ok')].sort_values(['entry', 'run_day']).entry))
        miss = 0
        for t in range(TRIALS):
            labels = np.random.default_rng(1000 + t).choice(['keep', 'review', 'avoid'], len(o))
            iv, _ = ev.difference_interval(days, o[labels == 'keep'], o[labels == 'avoid'], h)
            miss += iv[0] > 0 or iv[1] < 0
        print(f'h={h}: scored days {len(days)}, interval excludes zero in {miss / TRIALS:.1%} of {TRIALS} trials')


if __name__ == '__main__':
    main()
