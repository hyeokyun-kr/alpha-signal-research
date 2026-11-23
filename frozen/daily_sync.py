"""Bring the stored KRX daily bars up to date: every weekday after the newest KR bar through yesterday.

KRX publishes a day's bars the next day, so today's bar is never requested. Days are fetched oldest
first. An empty day (holiday, or not yet published) is passed over; any other error stops the run, so a
later day never lands past a missing one. Once a later day is stored, an earlier empty day is not retried.
"""
import threading
import time
from datetime import date, timedelta

import core
import providers

SOURCE = 'KRX OPEN API · 원시 일봉'
NO_DATA = '해당 날짜의 거래 데이터를 찾지 못했습니다'
MAX_DAYS = 60  # about three months per run; the next run continues from the new newest bar
RETRY_SECONDS = 600
_RUN = threading.Lock()
_STATUS_LOCK = threading.Lock()
_STATUS = {'state':'idle'}


def last_date(db):
    return db.execute("SELECT max(date) FROM bars WHERE market='KR'").fetchone()[0]


def due_days(db, today=None):
    today = today or date.today()
    last = last_date(db)
    if last:
        day = date.fromisoformat(last)+timedelta(days=1)
    else:  # empty store: only the latest completed weekday; a long history is 과거 일봉 연속 수집's job
        day = today-timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
    days = []
    while day < today and len(days) < MAX_DAYS:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def next_day(db, today=None):
    """The first weekday whose bar is not stored yet: the next bar the page can expect."""
    last = last_date(db)
    day = date.fromisoformat(last)+timedelta(days=1) if last else (today or date.today())
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day.isoformat()


def _publish(values, replace=False):
    # Request threads read _STATUS while the worker writes it; every access goes through _STATUS_LOCK,
    # and lists are copied so the worker's own lists never leak into a response being serialised.
    with _STATUS_LOCK:
        if replace:
            _STATUS.clear()
        _STATUS.update({k:(list(v) if isinstance(v,list) else v) for k,v in values.items()})


def _snapshot():
    with _STATUS_LOCK:
        return dict(_STATUS)


def _recently_tried(days):
    last = _snapshot()
    return set(days) <= set(last.get('days',())) and time.time()-last.get('finished',0) < RETRY_SECONDS


def status(db):
    s = {k:v for k,v in _snapshot().items() if k != 'finished'}
    s.update(last_date=last_date(db), due=due_days(db), next_day=next_day(db))
    return s


def collect(path):
    """Blocking run, used at startup; waits for a run already in progress, then fetches whatever is still due.
    If a page-triggered run has just done the work (or tried these days), its result is returned unchanged,
    so the page still sees what that run added."""
    with _RUN:
        with core.connect(path) as db:
            days = due_days(db)
        last = _snapshot()
        if last.get('finished_at') and (not days or _recently_tried(days)):
            return last
        return _collect(path)


def start(path):
    """Background run, used on page load. Skipped when one is running, nothing is due,
    or every due day was already tried within RETRY_SECONDS (e.g. yesterday's bar is not published yet)."""
    with core.connect(path) as db:
        days = due_days(db)
    if not days or _recently_tried(days):
        return False
    if not _RUN.acquire(blocking=False):
        return False
    _publish(dict(state='running', days=days, started_at=core.now()), replace=True)

    def work():
        try:
            _collect(path)
        finally:
            _RUN.release()
    threading.Thread(target=work, daemon=True).start()
    return True


def _collect(path):
    result = dict(state='running', days=[], added=[], empty=[], rows=0, skipped=0, started_at=core.now())
    _publish(result, replace=True)
    try:
        with core.connect(path) as db:
            result['days'] = due_days(db)
        _publish(dict(days=result['days']))
        for day in result['days']:
            result['current'] = day
            _publish(dict(current=day))
            try:
                text, skipped = providers.krx_csv(day)
            except ValueError as exc:
                if NO_DATA not in str(exc):
                    raise
                result['empty'].append(day)
                continue
            with core.connect(path) as db:
                result['rows'] += core.import_csv(db, text, SOURCE)
            result['added'].append(day)
            result['skipped'] += skipped
        result['state'] = 'done'
    except ValueError as exc:
        result.update(state='error', message=str(exc))
    except Exception:
        result.update(state='error', message='KRX 일봉을 받지 못했습니다. 인터넷 연결과 KRX 키를 확인하세요')
    result.update(finished_at=core.now(), finished=time.time())
    _publish(result, replace=True)
    return result
