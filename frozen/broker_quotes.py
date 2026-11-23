"""Toss market-data reader. No account or order routes; tokens stay in memory."""
import ipaddress
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import core
import providers

BASE='https://openapi.tossinvest.com'
# IPv4-only echo. The Toss API host has no IPv6 address, so its allowlist sees this IPv4.
IP_ECHO='https://api.ipify.org'
_LOCK=threading.Lock()
_TOKEN=None
_EXPIRES=0


def public_ipv4():
    """Diagnostic for 403 only. Sends no Toss credentials; failure returns None."""
    try:
        req=urllib.request.Request(IP_ECHO,headers={'User-Agent':'AlphaSignal/0.1 personal research'})
        with urllib.request.build_opener(providers.NoRedirect).open(req,timeout=5) as response:
            return str(ipaddress.IPv4Address(response.read(64).decode('ascii').strip()))
    except Exception:
        return None  # Never let the diagnostic replace the original 403 guidance.


def request(path, *, data=None, token=None):
    if path not in ('/oauth2/token','/api/v1/prices','/api/v1/candles'):
        raise ValueError('시세 조회 경로만 허용합니다')
    headers={}
    body=None
    if token:headers['Authorization']='Bearer '+token
    if path=='/oauth2/token':
        headers['Content-Type']='application/x-www-form-urlencoded'
        body=urllib.parse.urlencode(data).encode()
        url=BASE+path
    else:url=BASE+path+'?'+urllib.parse.urlencode(data or {})
    try:
        req=urllib.request.Request(url,data=body,headers=headers)
        with urllib.request.build_opener(providers.NoRedirect).open(req,timeout=20) as response:
            value=json.loads(response.read(2_000_000))
        if not isinstance(value,dict):raise ValueError('토스 시세 응답 형식을 확인하지 못했습니다')
        return value
    except urllib.error.HTTPError as exc:
        stage={'/oauth2/token':'토큰 발급','/api/v1/prices':'현재가 조회','/api/v1/candles':'일봉 조회'}[path]
        if exc.code==403:
            hint='공식 API 기준 허용 IP 거절입니다. 토스증권 WTS 설정 → Open API → 허용 IP 관리에서 이 Mac의 현재 공인 IP를 확인하세요'
            ip=public_ipv4()
            # A browser may reach WTS over IPv6 and show that address; the API arrives over IPv4.
            hint+=(f'. 이 Mac의 현재 공인 IPv4는 {ip}입니다. 토스 API는 IPv4로 접속하므로 이 주소가 목록에 있어야 합니다(장소·Wi-Fi가 바뀌면 달라짐)'
                   if ip else '. 현재 공인 IPv4 주소는 확인하지 못했습니다')
        elif exc.code==401:
            hint='Client ID·Secret 또는 토큰의 유효 상태를 확인하세요'
        elif exc.code==400:
            hint='요청 형식 또는 필수 항목을 확인해야 합니다'
        elif exc.code==429:
            hint='호출 한도를 초과했습니다. 잠시 후 다시 확인하세요'
        else:hint='시세 서비스 응답을 확인해야 합니다'
        raise ValueError(f'토스 {stage} HTTP {exc.code}: {hint}. 자동 재시도하지 않았습니다') from None
    except (urllib.error.URLError,OSError,TimeoutError):
        raise ValueError('토스 시세 서버 연결 실패. 네트워크·허용 IP를 확인하세요') from None
    except (json.JSONDecodeError,UnicodeError):
        raise ValueError('토스 시세 응답을 읽지 못했습니다') from None


def access_token(credentials=None):
    global _TOKEN,_EXPIRES
    with _LOCK:
        if credentials is None and _TOKEN and time.monotonic()<_EXPIRES:return _TOKEN
        credentials=credentials or {k:providers.key(k) for k in ('TOSS_CLIENT_ID','TOSS_CLIENT_SECRET')}
        result=request('/oauth2/token',data=dict(grant_type='client_credentials',
            client_id=credentials['TOSS_CLIENT_ID'],client_secret=credentials['TOSS_CLIENT_SECRET']))
        token=result.get('access_token')
        if not isinstance(token,str) or not token:raise ValueError('토스 인증 응답에 액세스 토큰이 없습니다')
        # Never store tokens or authentication responses on disk.
        ttl=core.number(result.get('expires_in',300),'토스 토큰 유효 기간')
        _TOKEN=token;_EXPIRES=time.monotonic()+max(0,min(ttl,3600)-30)
        return token


def symbol_value(symbol):
    symbol=str(symbol).strip().upper()
    if not re.fullmatch(r'[A-Z0-9.-]{1,20}',symbol):raise ValueError('종목 코드를 확인하세요')
    return symbol


def quote(symbol, market, token=None):
    symbol=symbol_value(symbol)
    if market not in ('KR','US'):raise ValueError('시장 KR 또는 US를 선택하세요')
    result=request('/api/v1/prices',data=dict(symbols=symbol),token=token or access_token()).get('result')
    if not isinstance(result,list):raise ValueError('토스 현재가 목록 응답을 확인하세요')
    row=next((r for r in result if isinstance(r,dict) and r.get('symbol')==symbol),None)
    if not row or row.get('currency')!=('KRW' if market=='KR' else 'USD'):raise ValueError('요청 종목·통화와 현재가 응답이 일치하지 않습니다')
    try:timestamp=datetime.fromisoformat(row['timestamp'])
    except (ValueError,TypeError,KeyError):raise ValueError('토스 현재가 기준 시각이 없습니다') from None
    if timestamp.tzinfo is None:raise ValueError('토스 시세 시간대를 확인하지 못했습니다')
    age=(datetime.now(timezone.utc)-timestamp).total_seconds()
    if age < -5:raise ValueError('토스 현재가 기준 시각이 미래입니다')
    return dict(price=core.number(row.get('lastPrice'),'현재가'),as_of=timestamp.isoformat(),
                retrieved_at=core.now(),kind='broker',source='토스증권 현재가 API',
                fresh=0<=age<=300,age_seconds=max(0,age),currency=row['currency'])


def daily_bars(symbol, market, fx):
    """Transient unadjusted bars for planning, never mixed into backtest history."""
    symbol=symbol_value(symbol)
    result=request('/api/v1/candles',data=dict(symbol=symbol,interval='1d',count=100,adjusted='false'),token=access_token()).get('result',{})
    if not isinstance(result,dict) or not isinstance(result.get('candles'),list):raise ValueError('토스 일봉 응답을 확인하세요')
    # Toss candles include extended trading (KR NXT to 20:00, US after-hours; US overnight is
    # dated the next session), so a bar is final only after 20:30 exchange-local time.
    cutoff=core.completed_through(market);rows=[];seen=set()
    for r in result['candles']:
        if r.get('currency')!=('KRW' if market=='KR' else 'USD'):raise ValueError('일봉 통화 불일치')
        # Observed: stamped at exchange-local midnight (US 13:00 KST in summer, 14:00 KST in winter).
        # Any other shape could shift every date by one day, so stop instead of guessing.
        try:
            stamp=datetime.fromisoformat(r['timestamp'])
            local=core.market_time(r['timestamp'],market)
        except (ValueError,TypeError,KeyError):raise ValueError('토스 일봉 시각을 읽지 못했습니다') from None
        if stamp.tzinfo is None or (local.hour,local.minute,local.second)!=(0,0,0):
            raise ValueError('토스 일봉 시각 형식이 예상(거래소 현지 자정)과 다릅니다. 날짜를 확정할 수 없어 계산을 중단합니다')
        day=local.date()
        if day>cutoff:continue
        if day in seen:raise ValueError('토스 일봉 날짜 중복')
        seen.add(day)
        bar=dict(date=day.isoformat(),market=market,symbol=symbol,name=symbol,fx_krw=fx,
                 source='토스 원시 일봉 · 계획용 임시 조회 · 정규장 외 거래 포함 가능, 거래소 공식 일봉과 다를 수 있음')
        for target,src in [('open','openPrice'),('high','highPrice'),('low','lowPrice'),('close','closePrice'),('volume','volume')]:
            bar[target]=core.number(r.get(src),target,positive=target!='volume')
        if bar['low']>min(bar['open'],bar['close']) or bar['high']<max(bar['open'],bar['close']):raise ValueError('토스 일봉 가격 관계 오류')
        rows.append(bar)
    return sorted(rows,key=lambda r:r['date'])
