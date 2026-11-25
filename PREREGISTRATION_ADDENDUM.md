# Addendum to PREREGISTRATION.md (2026-11-25)

Written before any horizon of the record has closed: the first entry was the open of 2026-11-24, so the shortest horizon (5 sessions) has not ended.

**Returns are measured on adjusted prices.** PREREGISTRATION.md defines the return as the close after 5, 10 or 20 sessions against the entry open but does not say which prices. A split, bonus issue or consolidation inside a horizon would otherwise count as a large gain or loss that no holder had. Each horizon return is therefore computed on prices adjusted for these events, with the factor taken from KRX's base price (close minus change, `CMPPREVDD_PRC`), the method of `study/build_prices.py`. The benchmark is measured the same way.

**Signals are not changed.** The frozen rule computes its signals on prices as traded. That is part of the rule as frozen and stays as recorded, even where an event inside its look-back window affects a stock's rank.

Why now: the historical test (`study/REPORT.md`) found that the app's own backtest engine booked false gains and losses across such events.

Nothing else in PREREGISTRATION.md changes.
