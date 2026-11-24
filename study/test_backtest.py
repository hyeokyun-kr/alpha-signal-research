"""Hand-checkable tests for the backtest engines.

  python3 study/test_backtest.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest as bt  # noqa: E402

C = bt.COST
dates = pd.bdate_range('2020-01-01', periods=8)


def frame(values):
    return pd.DataFrame(values, index=dates)


def nav(r):
    return float((1 + r).prod())


def test_weights_costs_and_timing():
    # One stock: open = previous close; it doubles at the close of day 0 (the signal day).
    close = frame({'A': [100, 200, 200, 200, 200, 200, 200, 200]})
    open_ = frame({'A': [100, 200, 200, 200, 200, 200, 200, 200]})
    r = bt.weights({dates[0]: {'A': 1.0}}, open_, close)
    # Bought at the day-1 open (200), so the day-0 jump is not earned: only the buy cost.
    assert abs(nav(r) - (1 - C)) < 1e-12, nav(r)


def test_weights_round_trip():
    close = frame({'A': [100, 110, 121, 121, 121, 121, 121, 121]})
    open_ = frame({'A': [100, 100, 110, 121, 121, 121, 121, 121]})
    r = bt.weights({dates[0]: {'A': 1.0}, dates[2]: {}}, open_, close)
    # buy at day-1 open 100, hold to day-3 open 121, sell: (1-C) * 1.21 * (1-C)
    assert abs(nav(r) - (1 - C) * 1.21 * (1 - C)) < 1e-9, nav(r)


def test_sleeves_hold_and_lag():
    close = frame({'A': [100, 101, 102, 103, 104, 105, 106, 107]})
    open_ = frame({'A': [100, 100, 101, 102, 103, 104, 105, 106]})
    picks = {d: ['A'] for d in dates}
    r = bt.sleeves(picks, open_, close, hold=2, slots=1)
    # Sleeve 0 (half the capital): signal day 0 -> buy day-1 open 100 -> sell day-2 close 102,
    # signal day 2 -> buy day-3 open 102 -> sell day-4 close 104, buy day-5 open 104 -> sell day-6 close 106,
    # buy day-7 open 106 -> still held at the day-7 close 107: no forced sale at the end of the data.
    s0 = (1 - C) * 102 / 100 * (1 - C) * (1 - C) * 104 / 102 * (1 - C) * (1 - C) * 106 / 104 * (1 - C) * (1 - C) * 107 / 106
    # Sleeve 1: signal day 1 -> buy day-2 open 101 -> sell day-3 close 103, buy day-4 open 103 -> sell day-5
    # close 105, buy day-6 open 105 -> sell day-7 close 107 (its planned exit).
    s1 = (1 - C) * 103 / 101 * (1 - C) * (1 - C) * 105 / 103 * (1 - C) * (1 - C) * 107 / 105 * (1 - C)
    assert abs(nav(r) - (s0 + s1) / 2) < 1e-9, (nav(r), (s0 + s1) / 2)


def test_sleeves_gap_rule():
    close = frame({'A': [100] * 8})
    open_ = frame({'A': [100, 110, 100, 100, 100, 100, 100, 100]})   # day-1 open gaps +10%
    r = bt.sleeves({dates[0]: ['A']}, open_, close, hold=2, gap_limit=0.03, slots=1)
    assert abs(nav(r) - 1.0) < 1e-12, nav(r)                          # skipped: stays in cash


def test_halted_on_exit_sold_when_trading_resumes():
    nan = np.nan
    close = frame({'A': [100, 100, nan, 50, 50, 50, 50, 50]})
    open_ = frame({'A': [100, 100, nan, 50, 50, 50, 50, 50]})
    r = bt.sleeves({dates[0]: ['A']}, open_, close, hold=2, slots=1)
    # sleeve 0 buys at the day-1 open 100; day 2 (its exit) has no trade; sold at the day-3 close 50
    expected = 0.5 + 0.5 * (1 - C) * 0.5 * (1 - C)
    assert abs(nav(r) - expected) < 1e-9, (nav(r), expected)


def test_dead_stock_kept_at_last_close_or_zero():
    nan = np.nan
    close = frame({'A': [100, 100, 120, nan, nan, nan, nan, nan]})
    open_ = frame({'A': [100, 100, 110, nan, nan, nan, nan, nan]})
    r = bt.sleeves({dates[0]: ['A']}, open_, close, hold=4, slots=1)
    assert abs(nav(r) - (0.25 * (1 - C) * 1.2 + 0.75)) < 1e-9, nav(r)   # never sold, valued at 120
    r0 = bt.sleeves({dates[0]: ['A']}, open_, close, hold=4, slots=1, dead_zero=True)
    assert abs(nav(r0) - 0.75) < 1e-9, nav(r0)                           # written off after its last day


def test_unused_slots_stay_in_cash():
    close = frame({'A': [100, 100, 200, 200, 200, 200, 200, 200]})
    open_ = frame({'A': [100, 100, 200, 200, 200, 200, 200, 200]})
    r = bt.sleeves({dates[0]: ['A']}, open_, close, hold=8, slots=5)
    # one sleeve of eight, one pick of five slots: 1/40 of capital doubles (less the buy cost)
    expected = 1 - 1 / 40 + (1 / 40) * (1 - C) * 2
    assert abs(nav(r) - expected) < 1e-9, (nav(r), expected)


def test_weights_untradable_holding_kept_then_sold():
    nan = np.nan
    close = frame({'A': [100, 100, 100, nan, nan, 50, 50, 50]})
    open_ = frame({'A': [100, 100, 100, nan, nan, 50, 50, 50]})
    r = bt.weights({dates[0]: {'A': 1.0}, dates[2]: {}}, open_, close)
    # bought at the day-1 open 100; the sale planned for the day-3 open waits for the day-5 open (50)
    expected = (1 - C) * 0.5 * (1 - C)
    assert abs(nav(r) - expected) < 1e-9, (nav(r), expected)


if __name__ == '__main__':
    tests = [f for name, f in sorted(globals().items()) if name.startswith('test_')]
    for t in tests:
        t()
        print('ok', t.__name__)
    print(f'{len(tests)} tests passed')
