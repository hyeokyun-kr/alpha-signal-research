"""Per-stock, price-stamped plans. Targets are rules, not forecasts or orders."""
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from statistics import mean

import core
import research
import market_analysis as news
import broker_quotes
import securities

VERSION='stock-plan-5-10-4w-2026-10-28'


def resolve(db,query,market):
    return securities.resolve(db,query,market)


def rounded(value,market,up=True):
    # Indicative equity price ladder. ETF/ETN and venue-specific order rules not assumed.
    if market=='KR':
        step=next(step for ceiling,step in [(2000,1),(5000,5),(20000,10),(50000,50),(200000,100),(500000,500),(float('inf'),1000)] if value<ceiling)
    else:step=.01 if value>=1 else .0001
    d=Decimal(str(step))
    return float((Decimal(str(value))/d).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*d)


def manual_quote(payload,market):
    value=core.number(payload.get('current_price'),'입력 현재가')
    try:timestamp=news.utc(payload.get('quote_at',''))
    except (ValueError,TypeError):raise ValueError('입력 현재가의 확인 시각을 지정하세요') from None
    age=(news.utc()-timestamp).total_seconds()
    if age < -5:raise ValueError('현재가 확인 시각이 미래입니다')
    return dict(price=value,as_of=timestamp.isoformat(),kind='manual',source='사용자 입력 · 증권사 시세와 대조 필요',
                fresh=0<=age<=300,age_seconds=max(age,0),currency='KRW' if market=='KR' else 'USD')


def levels(entry,atr,market,fx,quantity=0,cost=None):
    cost=core.policy()['cost_rate'] if cost is None else cost
    stop=rounded(max(entry*.0001,entry-max(entry*.04,2*atr)),market,False)
    if stop<=0:raise ValueError('가격 대비 변동성이 지나치게 커 계획을 계산하지 못했습니다')
    loss=entry*(1+cost)-stop*(1-cost)
    targets=[]
    for gain in (.05,.10):
        price=rounded(entry*(1+gain),market)
        reward=price*(1-cost)-entry*(1+cost)
        targets.append(dict(gross_target=gain,price=price,net_return=reward/(entry*(1+cost)),
                            net_reward_risk=reward/loss,net_profit_krw=quantity*reward*fx))
    return dict(entry=entry,stop=stop,stop_pct=1-stop/entry,risk_per_share_krw=loss*fx,targets=targets)


def shortlist(candidates,limit=5):
    # Prefer liquid, technically eligible stocks even when the market blocks buying.
    selected=[]
    for s in candidates:
        if s.get('avg_value20',0)<10_000_000_000 or s['stop_pct']>.08:continue
        if not (s['close']>s['ma20']>s['ma60'] and s['momentum20']>0 and s['momentum60']>0):continue
        if s['close']-s['ma20']>2*s['atr14']:continue
        if any(x in ' '.join(s['reasons']) for x in ('연속성','오래됨')):continue
        lvl=levels(s['close'],s['atr14'],s['market'],s['fx_krw'])
        if lvl['targets'][1]['net_reward_risk']<1.2:continue
        selected.append(dict(market=s['market'],symbol=s['symbol'],name=s['name'],date=s['date'],close=s['close'],
            targets=lvl['targets'],stop=lvl['stop'],momentum20=s['momentum20'],
            status='조건부 관찰 · 현재가 확인 필요',reasons=s['reasons'],rank=s['momentum20']/max(s['atr14']/s['close'],.000001),
            momentum60=s['momentum60'],stop_pct=lvl['stop_pct'],avg_value20=s['avg_value20'],chart=[x['close'] for x in s['chart']]))
    return sorted(selected,key=lambda s:s['rank'],reverse=True)[:limit]


def plan(db,payload):
    market=payload.get('market','KR');symbol=resolve(db,payload.get('query',''),market)
    mode=payload.get('quote_mode','close')
    if mode not in ('close','manual','broker'):raise ValueError('가격 확인 방식을 선택하세요')
    h=[dict(r) for r in db.execute('SELECT * FROM bars WHERE market=? AND symbol=? ORDER BY date',(market,symbol))]
    fx=1 if market=='KR' else core.number(payload.get('fx_krw') or (h[-1]['fx_krw'] if h else None),'현재 원/달러 환율')
    quote=None
    if mode=='broker':
        quote=broker_quotes.quote(symbol,market)
        name=h[-1]['name'] if h else next((r['name'] for r in securities.catalog(db,market) if r['symbol']==symbol),symbol)
        h=broker_quotes.daily_bars(symbol,market,fx)
        for row in h:row['name']=name
    s=core.signal(h)
    if not s:raise ValueError(f'{symbol}: 일봉 {len(h)}개 / 최소 61개 필요. 데이터 관리에서 이력을 가져오거나 토스 조회를 선택하세요. 신규 상장으로 이력이 짧으면 분석을 기다려야 합니다')
    if mode=='broker':pass
    elif mode=='manual':quote=manual_quote(payload,market)
    else:quote=dict(price=s['close'],as_of=s['date'],kind='close',source=s['source']+' · 저장 종가',fresh=False,age_seconds=None,currency='KRW' if market=='KR' else 'USD')
    p=core.policy();a=core.account(db);price=quote['price']
    selected_target=float(payload.get('target_pct',.05))
    if selected_target not in (.05,.10):raise ValueError('익절 목표는 5% 또는 10% 중 선택하세요')
    requested_budget=core.number(payload.get('budget_krw') or p['position_cap'],'종목 투자금')
    if requested_budget>p['position_cap']:raise ValueError(f"종목 투자금은 현재 한도 {p['position_cap']:,.0f}원 이내로 입력하세요")
    lvl=levels(price,s['atr14'],market,fx)
    exposure=sum(x['value'] for x in a['positions'] if x['market']==market)
    budget=max(0,min(requested_budget,p['deployment_cap']-a['exposure'],p['market_cap']-exposure,a['cash']/(1+p['cost_rate'])))
    risk_budget=max(0,min(p['trade_risk'],p['portfolio_risk']-a['risk']))
    qty=max(0,math.floor(min(budget/(price*fx),risk_budget/lvl['risk_per_share_krw'])))
    lvl=levels(price,s['atr14'],market,fx,qty)
    context=research.cached_context(db)
    kw=dict(s=s,history=h,day=date.today().isoformat(),execution_open=price,
            sessions_since_loss=research.sessions_since_loss(a,h,s))
    reason=research.v2_rule(context,**kw)
    blockers=list(s['reasons'])
    if reason:blockers.append(reason)
    stock_reason=research.stock_rule(**kw) if reason else None
    if stock_reason:blockers.append(stock_reason)
    if not quote['fresh']:blockers.append('5분 이내 현재가 확인 필요')
    if (core.market_date(core.now(),market)-date.fromisoformat(s['date'])).days>p['max_age_days']:blockers.append('일봉 이력 갱신 필요')
    report=news.latest(db,'market_analysis');news_reason,review=news.decision_for(report,s)
    if news_reason:blockers.append(news_reason)
    chosen=next(t for t in lvl['targets'] if t['gross_target']==selected_target)
    if chosen['net_reward_risk']<p['plan_min_net_reward_risk']:blockers.append(f"선택 목표의 비용 차감 손익비 {p['plan_min_net_reward_risk']} 미만")
    if a['state']!='active':blockers.append('계좌 손실 기준으로 신규 진입 중단')
    if a['holding_due_count']:blockers.append('보유 기한 초과 종목 정리 필요')
    if len(a['positions'])>=p['max_positions']:blockers.append('최대 보유 종목 수 도달')
    if any(x['market']==market and x['symbol']==symbol for x in a['positions']):blockers.append('모의 원장에 이미 보유 중 · 추가 매수 제한')
    if not qty:blockers.append('자금·계획 손실 한도 내 매수 가능 수량 없음')
    blockers=list(dict.fromkeys(blockers))
    today=core.market_date(core.now(),market)
    result=dict(version=VERSION,created_at=core.now(),market=market,symbol=symbol,name=s['name'],quote=quote,
        history_snapshot=h[-61:],
        inputs={k:v for k,v in payload.items() if k in ('market','query','quote_mode','current_price','quote_at','fx_krw','target_pct','budget_krw','held_qty','entry_price','entry_date','existing_stop')},
        daily_as_of=s['date'],daily_source=s['source'],fx_krw=fx,fx_source='한국 1' if market=='KR' else '입력 환율 또는 마지막 저장 환율 · 실시간 환율 아님',
        indicators={k:s[k] for k in ('ma20','ma60','momentum20','momentum60','atr14')},
        action='신규 매수 보류' if blockers else '조건부 매수 검토',blockers=blockers,
        selected_target=selected_target,levels=lvl,conditional_quantity=qty,approved_quantity=0 if blockers else qty,
        conditional_investment_krw=qty*price*fx,conditional_risk_krw=qty*lvl['risk_per_share_krw'],
        holding=dict(max_sessions=20,max_calendar_days=28,calendar_deadline=(today+timedelta(days=28)).isoformat(),basis='오늘 매수 가정 · 실제 매수일 포함 20거래일 또는 28일 중 먼저'),
        entry_condition=f"종가의 20·60일 추세 회복, 거래대금·시장 조건 통과 후 재평가. 20일선 참고 {s['ma20']:,.2f}, 60일선 참고 {s['ma60']:,.2f}. 이 가격 도달만으로 매수하지 않습니다.",
        news_review=review,news_report_id=report['report_id'] if report else None,
        news_review_model=(report.get('requested_model') or report.get('model')) if report and review else None,
        caveats=['목표가는 매수가 대비 +5%·+10%의 가격 규칙이며 상승 예측이 아닙니다.',
                 '수량은 모의 원장 기준의 조건 충족 시 상한입니다. 실계좌 잔고·다른 보유분은 연결되지 않았습니다.',
                 '편도 0.3% 가정 비용. 개인별 세금·체결 실패·갭 초과 손실은 별도입니다.',
                 '가격은 참고 계산값입니다. 주문 시 실제 호가 단위·장 운영 시간·거래 가능 여부를 확인해야 합니다.'])
    holding_qty=core.number(payload.get('held_qty') or 0,'보유 수량',positive=False)
    if holding_qty:
        if int(holding_qty)!=holding_qty:raise ValueError('보유 수량은 정수로 입력하세요')
        entry=core.number(payload.get('entry_price'),'평균 매수가')
        try:entry_date=date.fromisoformat(payload.get('entry_date',''))
        except (ValueError,TypeError):raise ValueError('실제 매수일을 입력하세요') from None
        if entry_date>today:raise ValueError('매수일이 미래입니다')
        sessions=1+sum(entry_date.isoformat()<b['date']<=today.isoformat() for b in h)
        # A current broker/manual quote on a later day represents an observed extra session.
        if quote['kind']=='broker' and quote['fresh'] and today.isoformat()>h[-1]['date'] and today>entry_date:sessions+=1
        hs=core.holding_status(entry_date.isoformat(),today.isoformat(),sessions,p)
        target=rounded(entry*(1+selected_target),market)
        stop=core.number(payload.get('existing_stop'),'기존 손절가') if payload.get('existing_stop') else None
        sell_reason=None
        if stop and price<=stop:sell_reason='손절 기준 도달 · 청산 검토'
        elif price>=target:sell_reason='선택한 익절 목표 도달 · 수익 실현 검토'
        elif hs['holding_due']:sell_reason='보유 기한 도달 · 청산 검토'
        elif not stop:sell_reason='기존 손절가 입력 필요'
        elif s['close']<s['ma20']:sell_reason='추세 이탈 · 조기 청산 검토'
        else:sell_reason='보유 검토 · 목표·손절·기한 감시'
        if not quote['fresh']:sell_reason='현재가 확인 후 판단: '+sell_reason
        gross_return=price/entry-1
        native_pnl=holding_qty*(price*(1-p['cost_rate'])-entry*(1+p['cost_rate']))
        result['position']=dict(qty=int(holding_qty),entry_price=entry,entry_date=entry_date.isoformat(),stop=stop,target=target,
            gross_return=gross_return,net_pnl_native=native_pnl,net_pnl_krw=native_pnl if market=='KR' else None,
            action=sell_reason,holding=hs,sessions_note='보유 거래일은 확보된 일봉·현재 시세 기준. 누락일은 세지 못하므로 28일 한도도 함께 확인합니다.')
        result['action']=sell_reason
        result['approved_quantity']=0
    return result
