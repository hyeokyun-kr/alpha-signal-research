"""Deterministic daily research and a separate, append-only paper ledger.

No broker orders, LLM predictions, or scheduled work are performed here.
All accounting is KRW; US bars require an explicit historical FX rate.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import random
import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
ENGINE_VERSION = 'ai-dual-2026-11-02'
FIELDS = ['date', 'market', 'symbol', 'name', 'open', 'high', 'low', 'close', 'volume', 'fx_krw']


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def policy():
    return json.loads((ROOT / 'policy.json').read_text())


def market_time(timestamp, market):
    instant = datetime.fromisoformat(timestamp)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(ZoneInfo('America/New_York' if market=='US' else 'Asia/Seoul'))


def market_date(timestamp, market):
    return market_time(timestamp, market).date()


# Daily bars keep changing through extended hours (KR NXT/KRX after-market, US after-hours)
# until 20:00 local; 30 minutes of margin for late candle updates.
SESSION_FINAL = (20, 30)


def completed_through(market, at=None):
    """Latest market date whose daily bar is final; today's bar only after 20:30 local time."""
    local = market_time(at or now(), market)
    return local.date() if (local.hour, local.minute) >= SESSION_FINAL else local.date()-timedelta(days=1)


def holding_status(entry_date, current_date, sessions, p):
    entry = date.fromisoformat(entry_date) if isinstance(entry_date,str) else entry_date
    current = date.fromisoformat(current_date) if isinstance(current_date,str) else current_date
    max_days = p.get('max_holding_calendar_days')
    deadline = entry+timedelta(days=max_days) if max_days is not None else None
    calendar_days = max(0,(current-entry).days)
    due = sessions>=p['max_holding_sessions'] or (deadline is not None and current>=deadline)
    breached = sessions>p['max_holding_sessions'] or (deadline is not None and current>deadline)
    warning = due or sessions>=max(1,p['max_holding_sessions']-2) or (deadline is not None and (deadline-current).days<=3)
    return dict(entry_market_date=entry.isoformat(), calendar_days=calendar_days,
                holding_sessions=sessions, calendar_deadline=deadline.isoformat() if deadline else None,
                holding_due=bool(due), holding_limit_breached=bool(breached), holding_warning=bool(warning))


def connect(path):
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    db.executescript('''
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS securities (
      market TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL,
      source TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(market,symbol));
    CREATE TABLE IF NOT EXISTS bars (
      date TEXT NOT NULL, market TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL,
      open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
      volume REAL NOT NULL, fx_krw REAL NOT NULL, source TEXT NOT NULL,
      PRIMARY KEY(market,symbol,date));
    CREATE TABLE IF NOT EXISTS fills (
      id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, side TEXT NOT NULL,
      market TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL,
      qty INTEGER NOT NULL, price REAL NOT NULL, fx_krw REAL NOT NULL,
      stop REAL NOT NULL, cost REAL NOT NULL, note TEXT NOT NULL,
      request_id TEXT UNIQUE NOT NULL, policy_json TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS reports (
      id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL,
      content TEXT NOT NULL, data_hash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS equity (
      id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, value REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS imports (
      id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, source TEXT NOT NULL,
      row_count INTEGER NOT NULL, sha256 TEXT NOT NULL);
    CREATE TRIGGER IF NOT EXISTS fills_no_update BEFORE UPDATE ON fills BEGIN
      SELECT RAISE(ABORT,'모의 체결 원장은 수정할 수 없습니다'); END;
    CREATE TRIGGER IF NOT EXISTS fills_no_delete BEFORE DELETE ON fills BEGIN
      SELECT RAISE(ABORT,'모의 체결 원장은 삭제할 수 없습니다'); END;
    CREATE TRIGGER IF NOT EXISTS reports_no_update BEFORE UPDATE ON reports BEGIN
      SELECT RAISE(ABORT,'분석 기록은 수정할 수 없습니다'); END;
    CREATE TRIGGER IF NOT EXISTS reports_no_delete BEFORE DELETE ON reports BEGIN
      SELECT RAISE(ABORT,'분석 기록은 삭제할 수 없습니다'); END;
    ''')
    return db


def number(value, field, positive=True):
    try:
        n = float(value)
    except (ValueError, TypeError):
        raise ValueError(f'{field}: 숫자가 필요합니다') from None
    if not math.isfinite(n) or (n <= 0 if positive else n < 0):
        raise ValueError(f'{field}: 유효한 {"양수" if positive else "0 이상 숫자"}가 필요합니다')
    return n


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    if not reader.fieldnames or not set(FIELDS).issubset(reader.fieldnames):
        raise ValueError('필수 CSV 열: ' + ','.join(FIELDS))
    result, seen = [], set()
    cutoff = {m: completed_through(m) for m in ('KR', 'US')}
    for line, raw in enumerate(reader, 2):
        try:
            d = date.fromisoformat(raw['date'])
            market, symbol = raw['market'].strip().upper(), raw['symbol'].strip().upper()
            if market not in ('KR', 'US') or not re.fullmatch(r'[A-Z0-9.^_-]{1,20}', symbol):
                raise ValueError('시장(KR/US) 또는 종목 코드가 잘못됐습니다')
            # Exchange-local date: a US row dated today is still trading during Korean night hours.
            if d > cutoff[market]:
                raise ValueError(f'완료된 일봉만 가져올 수 있습니다. 현재 {market}는 {cutoff[market]}까지 완료(현지 20시 30분 이후 당일 완료)')
            row = dict(date=d.isoformat(), market=market, symbol=symbol,
                       name=raw['name'].strip()[:100] or symbol)
            for f in ('open', 'high', 'low', 'close', 'fx_krw', 'volume'):
                row[f] = number(raw[f], f, positive=f != 'volume')
                limit = 1e15 if f == 'volume' else 1e6 if f == 'fx_krw' else 1e9
                if row[f] > limit or (f != 'volume' and row[f] < .000001):
                    raise ValueError(f'{f}: 지원하는 숫자 범위를 벗어났습니다')
            if row['low'] > min(row['open'], row['close']) or row['high'] < max(row['open'], row['close']) or row['low'] > row['high']:
                raise ValueError('OHLC 고가·저가 관계가 잘못됐습니다')
            if market == 'KR' and row['fx_krw'] != 1:
                raise ValueError('한국 종목의 fx_krw는 1이어야 합니다')
            key = (market, symbol, row['date'])
            if key in seen:
                raise ValueError('동일 종목·날짜가 중복됐습니다')
            seen.add(key)
            result.append(row)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f'{line}행: {exc}') from None
    if not result:
        raise ValueError('CSV에 데이터가 없습니다')
    if len(result) > 100000:
        raise ValueError('한 번에 100,000행까지 가져올 수 있습니다')
    return result


def import_csv(db, text, source):
    rows = parse_csv(text)
    source = str(source).strip()[:150]
    if not source:
        raise ValueError('데이터 출처를 입력하세요')
    # Reject changed history: an explicit migration is required, never silent upsert.
    with db:
        for row in rows:
            old = db.execute('SELECT * FROM bars WHERE market=? AND symbol=? AND date=?',
                             (row['market'], row['symbol'], row['date'])).fetchone()
            if old and any(old[f] != row[f] for f in FIELDS if f != 'name'):
                raise ValueError(f'{row["symbol"]} {row["date"]}: 기존 가격과 충돌합니다. 가져오기를 취소했습니다')
            db.execute('INSERT OR IGNORE INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       tuple(row[f] for f in FIELDS) + (source,))
        db.execute('INSERT INTO imports(created_at,source,row_count,sha256) VALUES (?,?,?,?)',
                   (now(), source, len(rows), hashlib.sha256(text.encode()).hexdigest()))
        snapshot_equity(db)
    return len(rows)


def all_bars(db):
    return [dict(r) for r in db.execute('SELECT * FROM bars ORDER BY date,market,symbol')]


def grouped(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row['market'], row['symbol'])].append(row)
    return {k: sorted(v, key=lambda r: r['date']) for k, v in groups.items()}


def signal(history):
    if len(history) < 61:
        return None
    last = history[-1]
    closes = [r['close'] for r in history]
    ma20, ma60 = mean(closes[-20:]), mean(closes[-60:])
    momentum20, momentum60 = closes[-1] / closes[-21] - 1, closes[-1] / closes[-61] - 1
    ranges = [max(history[i]['high'] - history[i]['low'],
                  abs(history[i]['high'] - history[i-1]['close']),
                  abs(history[i]['low'] - history[i-1]['close'])) for i in range(len(history)-14, len(history))]
    stop_pct = max(.04, 2 * mean(ranges) / last['close'])
    volume_mean = mean(r['volume'] for r in history[-21:-1])
    volume_ratio = last['volume'] / volume_mean if volume_mean else 0
    reasons = []
    if not last['close'] > ma20 > ma60:
        reasons.append('20·60일 추세 조건 미충족')
    if momentum20 <= 0 or momentum60 <= 0:
        reasons.append('20·60일 수익률 조건 미충족')
    if stop_pct > .12:
        reasons.append('변동성이 높아 손절 폭 12% 초과')
    if mean(r['close'] * r['volume'] * r['fx_krw'] for r in history[-20:]) < 1_000_000_000:
        reasons.append('평균 일 거래대금 10억 원 미만')
    # Rank only, not an estimated probability or expected return.
    rank_value = momentum60 * .6 + momentum20 * .4
    return {**last, 'eligible': not reasons, 'reasons': reasons,
            'ma20': ma20, 'ma60': ma60, 'momentum20': momentum20,
            'momentum60': momentum60, 'volume_ratio': volume_ratio,
            'atr14': mean(ranges),
            'avg_value20': mean(r['close']*r['volume']*r['fx_krw'] for r in history[-20:]),
            'stop_pct': stop_pct, 'stop': last['close'] * (1-stop_pct),
            'rank_value': rank_value,
            'chart': [dict(date=r['date'], close=r['close']) for r in history[-60:]]}


def account(db, p=None, as_of=None):
    p = p or policy()
    cash, positions, realized = p['initial_capital'], {}, 0
    fills = [dict(r) for r in db.execute('SELECT * FROM fills ORDER BY id')]
    for f in fills:
        key = (f['market'], f['symbol'])
        gross = f['qty'] * f['price'] * f['fx_krw']
        if f['side'] == 'BUY':
            cash -= gross + f['cost']
            positions[key] = {**f, 'basis': gross + f['cost']}
        else:
            pos = positions[key]
            basis = pos['basis'] * f['qty'] / pos['qty']
            cash += gross - f['cost']
            f['realized_pnl'] = gross - f['cost'] - basis
            realized += f['realized_pnl']
            pos['qty'] -= f['qty']
            pos['basis'] -= basis
            if not pos['qty']:
                del positions[key]
    out = []
    for key, pos in positions.items():
        bar = db.execute('SELECT * FROM bars WHERE market=? AND symbol=? ORDER BY date DESC LIMIT 1', key).fetchone()
        # EOD bar before a manual fill cannot revalue that later fill.
        use_bar = bar and bar['date'] > pos['created_at'][:10]
        price, fx = (bar['close'], bar['fx_krw']) if use_bar else (pos['price'], pos['fx_krw'])
        value = pos['qty'] * price * fx
        risk = max(0, value - pos['qty'] * pos['stop'] * fx) + value * p['cost_rate']
        entry_day = market_date(pos['created_at'],pos['market'])
        current_day = as_of or market_date(now(),pos['market'])
        session_count = 1+db.execute('SELECT count(*) FROM bars WHERE market=? AND symbol=? AND date>? AND date<=?',
            (*key,entry_day.isoformat(),current_day.isoformat())).fetchone()[0]
        holding = holding_status(entry_day,current_day,session_count,p)
        out.append({**pos, 'mark': price, 'mark_fx': fx, 'value': value,
                    'pnl': value-pos['basis'], 'risk': risk,
                    'mark_date': bar['date'] if use_bar else pos['created_at'][:10],
                    'mark_source': '일봉' if use_bar else '입력 체결가',
                    'stop_breached': price <= pos['stop'], **holding})
    exposure = sum(pos['value'] for pos in out)
    equity = cash + exposure
    peak, trigger_loss = p['initial_capital'], 0
    for snapshot in db.execute('SELECT value FROM equity ORDER BY id'):
        peak = max(peak, snapshot['value'])
        trigger_loss = max(trigger_loss, peak-snapshot['value'])
    peak = max(peak, equity)
    loss = max(p['initial_capital']-equity, peak-equity, 0)
    trigger_loss = max(trigger_loss, loss)
    state = 'stop' if trigger_loss >= p['stop_loss'] else 'paused' if trigger_loss >= p['pause_loss'] else 'active'
    return dict(cash=cash, positions=out, equity=equity, exposure=exposure,
                realized=realized, pnl=equity-p['initial_capital'], peak=peak,
                drawdown=equity/peak-1, loss=loss, trigger_loss=trigger_loss, state=state,
                risk=sum(pos['risk'] for pos in out), fills=fills[::-1],
                holding_due_count=sum(pos['holding_due'] for pos in out))


def snapshot_equity(db):
    db.execute('INSERT INTO equity(created_at,value) VALUES (?,?)', (now(), account(db)['equity']))


def size_order(s, a, p):
    if a['state'] != 'active' or a.get('holding_due_count',0) or not s['eligible'] or len(a['positions']) >= p['max_positions']:
        return 0
    if any(x['market'] == s['market'] and x['symbol'] == s['symbol'] for x in a['positions']):
        return 0
    unit = s['close'] * s['fx_krw']
    risk_per_share = unit * (s['stop_pct'] + 2 * p['cost_rate'])
    market_used = sum(x['value'] for x in a['positions'] if x['market'] == s['market'])
    budget = min(p['position_cap'], p['deployment_cap']-a['exposure'],
                 p['market_cap']-market_used, a['cash']/(1+p['cost_rate']))
    return max(0, math.floor(min(budget/unit, p['trade_risk']/risk_per_share,
                                (p['portfolio_risk']-a['risk'])/risk_per_share)))


def candidates(db, source_rows=None):
    p, a = policy(), account(db)
    rows = []
    for history in grouped(all_bars(db) if source_rows is None else source_rows).values():
        s = signal(history)
        if not s:
            continue
        if (date.today()-date.fromisoformat(s['date'])).days > p['max_age_days']:
            s['eligible'] = False
            s['reasons'].append('시세가 7일 이상 오래됨')
        s['qty'] = size_order(s, a, p)
        s['budget'] = s['qty'] * s['close'] * s['fx_krw']
        s['planned_loss'] = s['budget'] * (s['stop_pct'] + 2*p['cost_rate'])
        rows.append(s)
    return sorted(rows, key=lambda s: (s['eligible'], s['rank_value']), reverse=True)


def plan_entry(db, plan_id, market, symbol, price, stop, fx, qty):
    """A stored stock plan that passed every entry rule backs a paper BUY only while its quote is fresh.

    The plan may use broker bars that differ from stored KRX bars, so its own server-side
    judgement is the evidence; prices must be the plan's values, account limits are rechecked.
    """
    try:
        plan_id = int(plan_id)
    except (TypeError, ValueError):
        raise ValueError('계획 번호가 잘못됐습니다') from None
    row = db.execute("SELECT content FROM reports WHERE id=? AND kind='stock_plan'", (plan_id,)).fetchone()
    if not row:
        raise ValueError('저장된 종목 계획을 찾지 못했습니다')
    plan = json.loads(row['content'])
    if (plan.get('market'), plan.get('symbol')) != (market, symbol):
        raise ValueError('계획과 기록하려는 종목이 다릅니다')
    if plan.get('position') or not plan.get('approved_quantity'):
        raise ValueError('매수 검토 가능 판정을 받은 계획만 기록할 수 있습니다')
    quote = plan['quote']
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(quote['as_of'])).total_seconds()
    except (ValueError, TypeError, KeyError):
        raise ValueError('계획의 현재가 시각을 확인하지 못했습니다') from None
    if quote.get('kind') not in ('broker', 'manual') or not quote.get('fresh') or not -5 <= age <= 300:
        raise ValueError('계획의 현재가가 5분이 지났습니다. 다시 계산한 뒤 기록하세요')
    levels = plan['levels']
    if max(abs(price-levels['entry']), abs(stop-levels['stop']), abs(fx-plan['fx_krw'])) > 1e-9:
        raise ValueError('체결가·손절가·환율은 계획 값 그대로 기록합니다')
    if qty > plan['approved_quantity']:
        raise ValueError('계획의 매수 가능 수량을 넘습니다')
    return dict(plan, report_id=plan_id)


def add_fill(db, payload, entry_guard=None):
    p = policy()
    request_id = str(payload.get('request_id', ''))
    if not re.fullmatch(r'[a-zA-Z0-9-]{10,80}', request_id):
        raise ValueError('요청 식별자가 필요합니다')
    # Serialize risk check + ledger insertion, including concurrent browser tabs.
    with db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT id FROM fills WHERE request_id=?', (request_id,)).fetchone()
        if existing:
            return existing['id']
        side, market, symbol = payload.get('side'), payload.get('market'), payload.get('symbol')
        if side not in ('BUY', 'SELL') or market not in ('KR', 'US'):
            raise ValueError('매수·매도 또는 시장이 잘못됐습니다')
        qty = number(payload.get('qty'), '수량')
        if qty != int(qty):
            raise ValueError('수량은 정수여야 합니다')
        qty = int(qty)
        price, fx = number(payload.get('price'), '체결가'), number(payload.get('fx_krw'), '환율')
        if market == 'KR' and fx != 1:
            raise ValueError('한국 종목의 환율은 1이어야 합니다')
        stop = number(payload.get('stop', price), '손절가')
        plan = None
        if side == 'BUY' and payload.get('plan_id') not in (None, ''):
            plan = plan_entry(db, payload['plan_id'], market, symbol, price, stop, fx, qty)
        row = db.execute('SELECT * FROM bars WHERE market=? AND symbol=? ORDER BY date DESC LIMIT 1', (market, symbol)).fetchone()
        if not row and side == 'BUY' and not plan:
            raise ValueError('일봉 데이터를 먼저 가져오세요')
        a = account(db, p)
        name = plan['name'] if plan else row['name'] if row else symbol
        gross, cost = qty*price*fx, qty*price*fx*p['cost_rate']
        if not math.isfinite(gross) or gross > 1e12:
            raise ValueError('체결 금액이 지원 범위를 초과합니다')
        if side == 'BUY':
            if plan:
                s = dict(entry_evidence=dict(stock_plan_report_id=plan['report_id'], plan_version=plan.get('version'),
                                             news_report_id=plan.get('news_report_id'), quote_source=plan['quote']['source'],
                                             quote_as_of=plan['quote']['as_of'], daily_source=plan.get('daily_source')))
                if not 0 < stop < price:
                    raise ValueError('손절가는 체결가보다 낮아야 합니다')
            else:
                history = [dict(r) for r in db.execute('SELECT * FROM bars WHERE market=? AND symbol=? ORDER BY date', (market, symbol))]
                s = signal(history)
                if not s or not s['eligible']:
                    raise ValueError('추세 전략의 매수 조건을 충족하지 않습니다')
                if entry_guard:
                    reason = entry_guard(db=db,s=s,history=history,price=price,account_state=a)
                    if reason:
                        raise ValueError('4주 모의 전략 진입 보류: ' + reason)
                if (date.today()-date.fromisoformat(row['date'])).days > p['max_age_days']:
                    raise ValueError('최근 시세를 가져온 후 기록하세요')
                if not 0 < stop < price or (price-stop)/price < s['stop_pct']-1e-9:
                    raise ValueError('손절 폭은 전략이 계산한 최소 손절 폭 이상이어야 합니다')
            if a['state'] != 'active':
                raise ValueError('손실 기준 도달로 신규 매수가 중단됐습니다')
            if a['holding_due_count']:
                raise ValueError('보유 기한에 도달한 종목이 있습니다. 청산 기록을 확인하기 전에는 신규 매수할 수 없습니다')
            if any(x['market'] == market and x['symbol'] == symbol for x in a['positions']):
                raise ValueError('동일 종목 추가 매수는 초기 버전에서 허용하지 않습니다')
            if len(a['positions']) >= p['max_positions']:
                raise ValueError('최대 보유 종목 수를 초과합니다')
            risk = (price-stop)*fx*qty + cost*2
            market_used = sum(x['value'] for x in a['positions'] if x['market'] == market)
            limits = [(risk, p['trade_risk'], '거래당 계획 손실'),
                      (risk+a['risk'], p['portfolio_risk'], '전체 계획 손실'),
                      (gross, p['position_cap'], '종목 투자금'),
                      (gross+a['exposure'], p['deployment_cap'], '총 투자금'),
                      (gross+market_used, p['market_cap'], '시장별 투자금'),
                      (gross+cost, a['cash'], '가용 현금')]
            for value, limit, label in limits:
                if value > limit + .001:
                    raise ValueError(f'{label} 한도를 초과합니다')
        else:
            pos = next((x for x in a['positions'] if x['market'] == market and x['symbol'] == symbol), None)
            if not pos or qty > pos['qty']:
                raise ValueError('보유 수량을 초과한 매도입니다')
            stop, name = pos['stop'], pos['name']
        cur = db.execute('''INSERT INTO fills(created_at,side,market,symbol,name,qty,price,fx_krw,stop,cost,note,request_id,policy_json)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                         (now(), side, market, symbol, name, qty, price, fx, stop, cost,
                          str(payload.get('note', '입력 가격에 모의 체결 가정'))[:500], request_id,
                          json.dumps({**p,**({'entry_evidence':s['entry_evidence']} if side=='BUY' and s.get('entry_evidence') else {})})))
        snapshot_equity(db)
        return cur.lastrowid


_DIGESTS = {}


def data_fingerprint(db):
    # Bars are insert-only in this app. Weighted sums also catch most outside edits (including swapped fields).
    path = db.execute('PRAGMA database_list').fetchone()[2]
    return (path,) + tuple(db.execute('''SELECT count(*), max(rowid),
        total(open+2*high+3*low+5*close+7*volume+11*fx_krw), total(rowid*(close+volume)),
        total(length(date)+3*length(market)+5*length(symbol)+7*length(name)+11*length(source)+rowid*length(name)) FROM bars''').fetchone())


def data_digest(db, rows=None):
    """sha256 of every bar (same value as before), recomputed only when the fingerprint changes.

    rows, when given, must come from the same read transaction as this call (see app.dashboard).
    """
    key = data_fingerprint(db)
    cached = _DIGESTS.get(key[0])
    if not cached or cached[0] != key:
        rows = all_bars(db) if rows is None else rows
        cached = _DIGESTS[key[0]] = (key, hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
    return cached[1]


def save_report(db, kind, content):
    digest = data_digest(db)
    with db:
        cur = db.execute('INSERT INTO reports(created_at,kind,content,data_hash) VALUES (?,?,?,?)',
                         (now(), kind, json.dumps(content, ensure_ascii=False), digest))
    return cur.lastrowid


def backtest(rows, p=None, *, entry_rule=None, ranker=None):
    """Fixed rules, next-session open entries, daily OHLC stop simulation.

    Deliberately not presented as validated walk-forward ML or total-return data.
    Trainable parameters are not fitted here. All signals use preceding bars.
    """
    p = p or policy()
    groups = grouped(rows)
    if not any(len(h) >= 62 for h in groups.values()):
        raise ValueError('백테스트에는 종목당 최소 62개 일봉이 필요합니다')
    by_date = defaultdict(dict)
    for key, history in groups.items():
        for i, bar in enumerate(history):
            by_date[bar['date']][key] = (bar, i)
    cash, positions, trades, curve = p['initial_capital'], {}, [], []
    fills, last_loss_exit, rejected = [], {}, defaultdict(int)
    total_cost = 0.0
    peak, max_dd, halted = cash, 0, False
    first_active = None
    evaluation_start = None

    def exit_trade(key, pos, day, px, fx, reason, index):
        gross = px*pos['qty']*fx
        cost = gross*p['cost_rate']
        pnl = gross-cost-pos['basis']
        trades.append(dict(market=key[0], symbol=key[1], entry_date=pos['entry_date'],
                           exit_date=day, pnl=pnl, reason=reason, qty=pos['qty'],
                           entry_price=pos['entry_price'], exit_price=px,
                           entry_cost=pos['entry_cost'], exit_cost=cost,
                           gross_pnl=gross-pos['entry_gross'], costs=pos['entry_cost']+cost,
                           gross_price_return=px/pos['entry_price']-1,net_trade_return=pnl/pos['basis'],
                           holding=holding_status(pos['entry_date'],day,index-pos['entry_index']+1,p)))
        fills.append(dict(date=day, side='SELL', market=key[0], symbol=key[1],
                          price=px, qty=pos['qty'], fx=fx, gross=gross, cost=cost, reason=reason))
        if pnl < 0:
            last_loss_exit[key] = index
        return gross-cost, cost

    for day in sorted(by_date):
        todays = by_date[day]
        if evaluation_start is None and any(i>=61 for _,i in todays.values()):
            evaluation_start = day
        exited = set()
        # Exit from yesterday's signal at today's open. Existing stops gap at open.
        for key in list(positions):
            if key not in todays:
                continue
            bar, i = todays[key]
            if bar['volume'] <= 0:
                continue
            pos = positions[key]
            prior = groups[key][i-1] if i else None
            prior_ma20 = mean(x['close'] for x in groups[key][max(0,i-20):i]) if i else 0
            reason, px = None, None
            holding = holding_status(pos['entry_date'],day,i-pos['entry_index']+1,p)
            if bar['open'] <= pos['stop']:
                reason, px = '갭 손절', bar['open']
            elif pos.get('target') and bar['open'] >= pos['target']:
                reason, px = '갭 목표 익절', bar['open']
            elif holding['holding_due']:
                reason, px = ('보유한도 지연청산' if holding['holding_limit_breached'] else '보유한도 청산'), bar['open']
            elif halted or (prior and prior['close'] < prior_ma20):
                reason, px = '추세·기간·위험 청산', bar['open']
            if px is not None:
                execution_fx = prior['fx_krw'] if prior else bar['fx_krw']
                proceeds, cost = exit_trade(key,pos,day,px,execution_fx,reason,i)
                cash += proceeds
                total_cost += cost
                del positions[key]
                exited.add(key)
        # Freeze marks at the preceding session for sizing; no current close/high used.
        exposure, open_risk, market_used = 0, 0, defaultdict(float)
        for key, pos in positions.items():
            prior_bars = [b for b in groups[key] if b['date'] < day]
            prior = prior_bars[-1] if prior_bars else pos['entry_bar']
            value = pos['qty']*prior['close']*prior['fx_krw']
            exposure += value
            market_used[key[0]] += value
            open_risk += max(0, prior['close']-pos['stop'])*pos['qty']*prior['fx_krw'] + value*p['cost_rate']
        signals = []
        for key, (bar, i) in todays.items():
            if key in positions or key in exited or i < 61 or bar['volume'] <= 0:
                continue
            s = signal(groups[key][:i])
            if s and s['eligible']:
                signals.append((s, key, bar, i))
        signals.sort(key=lambda x: (-(ranker(x[0]) if ranker else x[0]['rank_value']), x[1]))
        for s, key, bar, i in signals:
            if halted or len(positions) >= p['max_positions']:
                break
            if any(holding_status(pos['entry_date'],day,
                       sum(b['date']<=day for b in groups[pos_key])-pos['entry_index'],p)['holding_due']
                   for pos_key,pos in positions.items()):
                rejected['보유 기한 경과 종목 청산 대기'] += 1
                continue
            if entry_rule:
                reason = entry_rule(s=s, history=groups[key][:i], day=day,
                                    execution_open=bar['open'],
                                    sessions_since_loss=i-last_loss_exit[key] if key in last_loss_exit else None)
                if reason:
                    rejected[reason] += 1
                    continue
            # Use previous-session FX for executions; current EOD FX marks equity only.
            unit = bar['open']*s['fx_krw']
            risk_per_share = unit*(s['stop_pct']+2*p['cost_rate'])
            budget = min(p['position_cap'], p['deployment_cap']-exposure,
                         p['market_cap']-market_used[key[0]], cash/(1+p['cost_rate']))
            qty = max(0, math.floor(min(budget/unit, p['trade_risk']/risk_per_share,
                                       (p['portfolio_risk']-open_risk)/risk_per_share)))
            if not qty:
                continue
            first_active = first_active or day
            basis = qty*unit*(1+p['cost_rate'])
            entry_cost = qty*unit*p['cost_rate']
            cash -= basis
            total_cost += entry_cost
            stop = bar['open']*(1-s['stop_pct'])
            pos = dict(qty=qty, stop=stop, basis=basis, entry_date=day,
                       entry_index=i, entry_bar=bar, entry_price=bar['open'],
                       entry_cost=entry_cost, entry_gross=qty*unit)
            if p.get('take_profit_pct'):
                pos['target']=bar['open']*(1+p['take_profit_pct'])
            fills.append(dict(date=day, side='BUY', market=key[0], symbol=key[1],
                              price=bar['open'], qty=qty, fx=s['fx_krw'], gross=qty*unit,
                              cost=entry_cost, signal_date=s['date'],
                              momentum20=s['momentum20'], momentum60=s['momentum60'],
                              gap_return=bar['open']/s['close']-1, initial_stop=stop))
            exposure += qty*unit
            market_used[key[0]] += qty*unit
            open_risk += qty*risk_per_share
            positions[key] = pos
        # Intraday stops happen AFTER all opening orders: no future proceeds for sizing.
        for key in list(positions):
            if key not in todays:
                continue
            bar, i = todays[key]
            pos = positions[key]
            stop_hit=bar['low']<=pos['stop']
            target_hit=bool(pos.get('target') and bar['high']>=pos['target'])
            if bar['volume'] > 0 and (stop_hit or target_hit):
                execution_fx = groups[key][i-1]['fx_krw'] if i else bar['fx_krw']
                reason=('진입일 손절' if day==pos['entry_date'] else '손절') if stop_hit else '목표 익절'
                proceeds, cost = exit_trade(key,pos,day,pos['stop'] if stop_hit else pos['target'],execution_fx,reason,i)
                trades[-1]['same_bar_stop_and_target']=bool(stop_hit and target_hit)
                cash += proceeds
                total_cost += cost
                del positions[key]
        value = 0
        stale = 0
        open_holdings = []
        for key, pos in positions.items():
            hist = [b for b in groups[key] if b['date'] <= day]
            mark = hist[-1]
            value += pos['qty']*mark['close']*mark['fx_krw']
            stale += (date.fromisoformat(day)-date.fromisoformat(mark['date'])).days > p['max_age_days']
            holding = holding_status(pos['entry_date'],day,len(hist)-pos['entry_index'],p)
            open_holdings.append(dict(market=key[0],symbol=key[1],qty=pos['qty'],**holding))
            # Raise trailing stop using completed close, effective next session.
            s = signal(hist)
            if s:
                pos['stop'] = max(pos['stop'], mark['close']*(1-s['stop_pct']))
        equity = cash+value
        peak = max(peak, equity)
        dd = equity/peak-1
        max_dd = min(max_dd, dd)
        if max(p['initial_capital']-equity, peak-equity) >= p['pause_loss']:
            halted = True
        if evaluation_start:
            curve.append(dict(date=day, equity=equity, return_pct=(equity/p['initial_capital']-1)*100,
                              cash=cash, drawdown=dd, stale_positions=stale,
                              overdue_positions=sum(h['holding_due'] for h in open_holdings)))
    wins = sum(t['pnl'] for t in trades if t['pnl'] > 0)
    losses = -sum(t['pnl'] for t in trades if t['pnl'] < 0)
    realized = sum(t['pnl'] for t in trades)
    net_pnl = cash+value-p['initial_capital']
    return dict(curve=curve, trades=trades, fills=fills, rejected_entries=dict(rejected),
                strategy_version=p.get('strategy_version','trend-v1'),
                attribution=dict(net_pnl=net_pnl,realized_net=realized,
                                 unrealized_after_entry_cost=net_pnl-realized,
                                 assumed_costs=total_cost,price_fx_pnl_before_costs=net_pnl+total_cost),
                total_return=(cash+value)/p['initial_capital']-1,
                open_holdings=open_holdings,
                holding_limit_breaches=[dict(market=t['market'],symbol=t['symbol'],exit_date=t['exit_date'],**t['holding'])
                    for t in trades if t['holding']['holding_limit_breached']]+[h for h in open_holdings if h['holding_limit_breached']],
                max_drawdown=max_dd, closed_trades=len(trades), open_positions=len(positions),
                win_rate=sum(t['pnl'] > 0 for t in trades)/len(trades) if trades else None,
                profit_factor=wins/losses if losses else None, halted=halted, policy=p,
                start=evaluation_start, first_entry=first_active, end=max(by_date),
                caveats=['고정 규칙의 연구용 백테스트이며 검증된 기대수익률이 아닙니다.',
                         f'매수일을 1거래일로 세어 {p["max_holding_sessions"]}번째 거래일 시가 또는 달력 {p.get("max_holding_calendar_days", "제한 없음")}일 경과 시가에 청산합니다.',
                         '휴장·거래정지·누락으로 기한에 체결할 수 없으면 다음 거래 가능 일봉 시가에 지연청산하고 초과 이력을 표시합니다.',
                         '전일 신호 → 다음 일봉 시가 진입. 갭 손절·진입일 손절을 반영합니다.',
                         '익절 목표를 설정한 실험은 같은 일봉에서 손절·목표를 모두 건드리면 순서를 알 수 없어 손절을 먼저 적용합니다.',
                         '양방향 각 0.3% 비용 가정. 개인별 연간 양도소득세는 제외합니다.',
                         '체결에는 전 거래일 환율, 평가에는 당일 환율을 사용합니다. 실제 환전 시점과 다를 수 있습니다.',
                         '수정주가·배당·상장폐지·과거 편입종목의 완전성은 공급 데이터에 달려 있습니다.',
                         '장기 거래정지·상장폐지 종목은 마지막 가격으로 남을 수 있어 성과가 과대평가될 수 있습니다.',
                         '같은 날짜의 한국·미국 현금은 일 단위로 합산합니다. 결제·환전 시차는 미반영입니다.',
                         '최종 미청산 보유분은 평가손익으로 포함하며 청산 비용은 차감하지 않습니다.'])


def demo_csv():
    """Invented securities and prices, never actual historical market data."""
    rng = random.Random(731)
    dates = []
    d = min(completed_through('KR'), completed_through('US'))
    while len(dates) < 220:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d -= timedelta(days=1)
    dates.reverse()
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS)
    writer.writeheader()
    names = [('KR','DEMO01','가상 반도체',62000,.0017), ('KR','DEMO02','가상 모빌리티',180000,.0011),
             ('KR','DEMO03','가상 에너지',42000,-.0007), ('KR','DEMO04','가상 금융',50000,.0009),
             ('US','DEMOA','Sample Cloud',140,.0019), ('US','DEMOB','Sample Health',210,.0012),
             ('US','DEMOC','Sample Retail',70,-.0006), ('US','DEMOD','Sample Industry',160,.0008)]
    for market, symbol, name, px, drift in names:
        for j, day in enumerate(dates):
            op = px*(1+rng.gauss(0,.0025))
            px = op*(1+drift+rng.gauss(0,.007))
            high, low = max(op,px)*(1+rng.uniform(.002,.009)), min(op,px)*(1-rng.uniform(.002,.009))
            writer.writerow(dict(date=day, market=market, symbol=symbol, name=name,
                                 open=round(op,4), high=round(high,4), low=round(low,4),
                                 close=round(px,4), volume=rng.randint(1000000,5000000),
                                 fx_krw=1 if market=='KR' else round(1350+25*math.sin(j/25),4)))
    return buf.getvalue()
