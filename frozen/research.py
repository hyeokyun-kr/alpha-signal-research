"""Fixed risk controls for paper trading and comparative research; no parameter search.

The 2026-10-14..26 interval informed these hypotheses and is NOT a holdout.
Results on it diagnose mechanisms and cannot establish expected profitability.
"""
import json
from collections import defaultdict, deque
from pathlib import Path
from statistics import mean, median
from datetime import date

import core

VERSION = 'risk-v2-4w-research-2026-10-27'
RULES = {
    'minimum_market_sample':100,
    'minimum_above_ma60_fraction':0.5,
    'minimum_market_median_momentum20':0.0,
    'maximum_extension_atr':2.0,
    'maximum_absolute_open_gap':0.03,
    'loss_cooldown_sessions':5,
    'review_gap_threshold':0.3,
}


def market_snapshot(history):
    latest = {}
    for (market,_),h in history.items():
        if h:latest[market] = max(latest.get(market,''),h[-1]['date'])
    by_market = defaultdict(list)
    for (market,_),h in history.items():
        if len(h)<61 or h[-1]['date']!=latest[market]:continue
        bars=list(h)[-61:]
        if mean(r['close']*r['volume']*r['fx_krw'] for r in bars[-20:])<1_000_000_000:continue
        if any(abs(b['open']/a['close']-1)>RULES['review_gap_threshold'] for a,b in zip(bars,bars[1:])):continue
        closes=[r['close'] for r in bars]
        by_market[market].append((closes[-1]>mean(closes[-60:]),closes[-1]/closes[-21]-1))
    result={}
    for market,values in by_market.items():
        breadth=sum(v[0] for v in values)/len(values)
        momentum=median(v[1] for v in values)
        result[market] = dict(as_of=latest[market], sample=len(values),
            above_ma60_fraction=breadth, median_momentum20=momentum,
            allow_entries=len(values)>=RULES['minimum_market_sample'] and
                breadth>=RULES['minimum_above_ma60_fraction'] and
                momentum>RULES['minimum_market_median_momentum20'])
    return result


def market_contexts(rows):
    days = defaultdict(list)
    for r in rows:days[r['date']].append(r)
    history, contexts = defaultdict(lambda:deque(maxlen=61)), {}
    for day in sorted(days):
        contexts[day]=market_snapshot(history)
        for r in days[day]:history[(r['market'],r['symbol'])].append(r)
    return contexts


def current_context(rows):
    # Like the backtest's next-session context: every completed bar, including today's after 20:30 local.
    day=date.today().isoformat()
    cutoff={m:core.completed_through(m).isoformat() for m in ('KR','US')}
    return {day:market_snapshot(core.grouped([r for r in rows if r['date']<=cutoff[r['market']]]))}


_CONTEXTS={}


def cached_context(db, rows=None):
    """current_context without reloading ~600k bars while prices, date and completion cutoff are unchanged."""
    key=(core.data_fingerprint(db),date.today().isoformat(),tuple(core.completed_through(m).isoformat() for m in ('KR','US')))
    cached=_CONTEXTS.get(key[0][0])
    if not cached or cached[0]!=key:
        cached=_CONTEXTS[key[0][0]]=(key,current_context(core.all_bars(db) if rows is None else rows))
    return cached[1]


def sessions_since_loss(account_state,history,s):
    for f in account_state['fills']:
        if f['market']==s['market'] and f['symbol']==s['symbol'] and f.get('realized_pnl',0)<0:
            loss_day=core.market_date(f['created_at'],f['market']).isoformat()
            return sum(b['date']>loss_day for b in history)
    return None


def paper_candidates(db, rows=None):
    rows=core.all_bars(db) if rows is None else rows
    groups=core.grouped(rows)
    context=cached_context(db,rows)
    a,p=core.account(db),core.policy()
    result=core.candidates(db,rows)
    for s in result:
        history=groups[(s['market'],s['symbol'])]
        kw=dict(s=s,history=history,day=date.today().isoformat(),execution_open=s['close'],
                sessions_since_loss=sessions_since_loss(a,history,s))
        stock_reason=stock_rule(**kw)
        s['price_eligible']=s['eligible'] and not stock_reason
        reason=v2_rule(context,**kw)
        if reason:
            s['eligible']=False
            s['reasons'].append(reason)
        if stock_reason and stock_reason!=reason:s['reasons'].append(stock_reason)
        s['rank_value']=s['rank_value']/max(s['atr14']/s['close'],.000001)
        s['qty']=core.size_order(s,a,p)
        s['budget']=s['qty']*s['close']*s['fx_krw']
        s['planned_loss']=s['budget']*(s['stop_pct']+2*p['cost_rate'])
        s['strategy_version']=VERSION
    return sorted(result,key=lambda s:(s['eligible'],s['rank_value']),reverse=True)


def paper_entry_guard(*,db,s,history,price,account_state):
    return v2_rule(cached_context(db),s=s,history=history,
        day=date.today().isoformat(),execution_open=price,
        sessions_since_loss=sessions_since_loss(account_state,history,s))


_OPEN_MARKET={'sample':RULES['minimum_market_sample'],'allow_entries':True}


def stock_rule(*, s, history, day, execution_open, sessions_since_loss):
    """v2_rule's stock-level checks alone, so a closed market does not hide e.g. an unadjusted split."""
    return v2_rule({day:{s['market']:_OPEN_MARKET}},s=s,history=history,day=day,
                   execution_open=execution_open,sessions_since_loss=sessions_since_loss)


def v2_rule(contexts, *, s, history, day, execution_open, sessions_since_loss):
    market=contexts.get(day,{}).get(s['market'])
    if not market or market['sample']<RULES['minimum_market_sample']:
        return '시장 판단 표본 부족'
    if not market['allow_entries']:
        return '시장 추세 약화'
    if s['atr14']<=0:
        return '변동성 추정 불가'
    if any(abs(b['open']/a['close']-1)>RULES['review_gap_threshold'] for a,b in zip(history[-61:],history[-60:])):
        return '가격 연속성 확인 필요'
    if s['close']-s['ma20'] > RULES['maximum_extension_atr']*s['atr14']:
        return '20일 평균 대비 과열'
    if abs(execution_open/s['close']-1)>RULES['maximum_absolute_open_gap']:
        return '시가 갭 3% 초과'
    if sessions_since_loss is not None and sessions_since_loss<=RULES['loss_cooldown_sessions']:
        return '손실 청산 후 5거래일 대기'
    return None


def run_v2(rows):
    contexts=market_contexts(rows)
    p={**core.policy(),'strategy_version':VERSION}
    result=core.backtest(rows,p,
        entry_rule=lambda **kw:v2_rule(contexts,**kw),
        ranker=lambda s:s['rank_value']/max(s['atr14']/s['close'],.000001))
    result.update(experimental=True,rules=RULES,market_contexts=contexts)
    result['caveats'][:0]=[
        '이 버전은 기존 손실 구간을 본 뒤 설계한 실험입니다. 같은 구간 결과는 독립 검증이 아닙니다.',
        '시장 판단은 수집된 유동성 조건 충족 종목의 전일 분포이며 공식 지수 수익률이 아닙니다.',
        '시장 약화 시 현금을 유지할 수 있습니다. 거래하지 않아 손실을 피한 결과는 수익성 증거가 아닙니다.',
        '모의 후보·매수 기록에 v2 위험 제한과 20거래일·28일 한도를 적용합니다. 실계좌 주문은 하지 않습니다.',
    ]
    return result


def main():
    path=core.ROOT/'data'/'real.sqlite3'
    with core.connect(path) as db:
        rows=core.all_bars(db)
        baseline=core.backtest(rows)
        alternative=run_v2(rows)
        comparison={}
        for name,result in [('baseline',baseline),('experimental',alternative)]:
            comparison[name]={k:result[k] for k in ('strategy_version','start','end','total_return',
              'max_drawdown','closed_trades','open_positions','attribution','rejected_entries')}
            comparison[name]['evaluated_days']=len(result['curve'])
        alternative['comparison']=comparison
        core.save_report(db,'backtest',baseline)
        report=core.save_report(db,'backtest',alternative)
        artifact=dict(created_at=core.now(),comparison=comparison,baseline=baseline,experimental=alternative)
        (core.ROOT/'data'/'strategy_review.json').write_text(json.dumps(artifact,ensure_ascii=False,indent=2))
        print(json.dumps(dict(report=report,comparison=comparison),ensure_ascii=False,indent=2))


if __name__=='__main__':main()


def compare_targets(rows):
    contexts=market_contexts(rows)
    results=[]
    for target in (.05,.10):
        p={**core.policy(),'take_profit_pct':target,'strategy_version':VERSION+f'-tp{int(target*100)}'}
        r=core.backtest(rows,p,entry_rule=lambda **kw:v2_rule(contexts,**kw),
                        ranker=lambda s:s['rank_value']/max(s['atr14']/s['close'],.000001))
        target_exits=[t for t in r['trades'] if t['reason'] in ('목표 익절','갭 목표 익절')]
        r['target_metrics']=dict(target_pct=target,target_exits=len(target_exits),
            target_exit_rate_closed=len(target_exits)/len(r['trades']) if r['trades'] else None,
            average_net_trade_return=sum(t['net_trade_return'] for t in r['trades'])/len(r['trades']) if r['trades'] else None,
            average_target_holding_sessions=sum(t['holding']['holding_sessions'] for t in target_exits)/len(target_exits) if target_exits else None,
            ambiguous_stop_target_bars=sum(t.get('same_bar_stop_and_target',False) for t in r['trades']))
        results.append(r)
    return dict(created_at=core.now(),results=results,note='종목별 +5%·+10% 가격 익절 규칙 비교. 비용 차감 전 목표이며 순수익은 별도입니다. 기존 기간을 재사용한 연구 결과로 독립 검증이 아닙니다. 뉴스·Claude의 과거 성과는 포함하지 않습니다.')
