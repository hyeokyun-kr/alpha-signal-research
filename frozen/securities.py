"""Name lookup only; directory membership does not establish tradability or prices."""
import json
import csv
import io
import re
import unicodedata

import core
import providers

SEC_URL = 'https://www.sec.gov/files/company_tickers.json'
NASDAQ_URL = 'https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt'
# Convenience aliases, not a security master. SEC/local data must confirm the symbol.
ALIASES = {'애플':['AAPL'], '엔비디아':['NVDA'], '테슬라':['TSLA'],
           '마이크로소프트':['MSFT'], '아마존':['AMZN'], '메타':['META'],
           '구글':['GOOG','GOOGL'], '알파벳':['GOOG','GOOGL'],
           '브로드컴':['AVGO'], '팔란티어':['PLTR']}


def normalized(value):
    return ''.join(unicodedata.normalize('NFC',str(value)).casefold().split())


_CATALOGS={}


def catalog(db,market):
    if market not in ('KR','US'):raise ValueError('한국 또는 미국 시장을 선택하세요')
    # Rebuilt only when stored bars or the directory change; searching runs on every keystroke.
    key=(core.data_fingerprint(db),market,tuple(db.execute('SELECT count(*),max(updated_at) FROM securities WHERE market=?',(market,)).fetchone()))
    slot=(key[0][0],market)  # one entry per database file and market
    cached=_CATALOGS.get(slot)
    if not cached or cached[0]!=key:
        cached=_CATALOGS[slot]=(key,build_catalog(db,market))
    return [dict(item) for item in cached[1]]


def build_catalog(db,market):
    items={r['symbol']:dict(r) for r in db.execute(
        'SELECT symbol,name,source,updated_at FROM securities WHERE market=?',(market,))}
    # Take the latest name, including company name changes, and expose actual history coverage.
    # value: traded amount over stored history, used only to list heavily traded names first.
    for r in db.execute('''SELECT b.symbol,b.name,COUNT(*) bars,MAX(b.date) daily_as_of,TOTAL(b.close*b.volume*b.fx_krw) value
                          FROM bars b WHERE market=? GROUP BY b.symbol''',(market,)):
        row=dict(r);old=items.get(row['symbol'],{})
        items[row['symbol']]={**old,**row,'source':old.get('source','저장된 가격 이력')}
    for item in items.values():
        item.update(market=market)
        item.setdefault('bars',0);item.setdefault('daily_as_of',None);item.setdefault('value',0)
    return list(items.values())


def ranked(db,query,market):
    q=normalized(query)
    if not q or len(str(query))>100:raise ValueError('종목명 또는 코드를 1~100자로 입력하세요')
    aliases=ALIASES.get(q,[]) if market=='US' else []
    matches=[]
    for item in catalog(db,market):
        symbol,name=normalized(item['symbol']),normalized(item['name'])
        rank=0 if q==symbol else 1 if q==name or item['symbol'] in aliases else 2 if name.startswith(q) or symbol.startswith(q) else 3
        if rank<3 or q in name:matches.append((rank,item))
    return sorted(matches,key=lambda pair:(pair[0],-pair[1]['value'],pair[1]['name'],pair[1]['symbol']))


def search(db,query,market):
    matches=ranked(db,query,market)
    return dict(items=[item for _,item in matches[:20]],total=len(matches),
                note='검색 목록은 거래 가능 여부를 보증하지 않습니다. 일봉 61개와 최신 시세가 필요합니다.')


def resolve(db,query,market):
    matches=ranked(db,query,market)
    symbol=str(query).strip().upper()
    # An explicit ticker absent from the directory must not become a prefix match (A -> AAPL).
    if market=='US' and re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}',str(query).strip()) and not any(rank==0 for rank,_ in matches):
        return symbol
    if matches:
        best=[item for rank,item in matches if rank==matches[0][0]] if matches[0][0]<=1 else [item for _,item in matches]
        if len(best)>1:
            raise ValueError('여러 종목이 일치합니다. 검색 결과에서 선택하세요: '+', '.join(x['name']+' ('+x['symbol']+')' for x in best[:6]))
        return best[0]['symbol']
    pattern=r'\d{6}' if market=='KR' else r'[A-Z][A-Z0-9.-]{0,14}'
    if re.fullmatch(pattern,symbol):return symbol
    raise ValueError('종목을 찾지 못했습니다. 국내는 6자리 코드, 미국은 티커를 입력하세요. 미국 기업명은 기업 목록을 먼저 갱신하세요')


def nasdaq_directory(raw):
    """Public exchange directory; retain original symbols, excluding ETFs/test issues."""
    try:
        reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')),delimiter='|')
        required={'Nasdaq Traded','Symbol','Security Name','ETF','Test Issue'}
        if not required.issubset(reader.fieldnames or []):raise ValueError()
        rows={};footer=False;skipped=0
        for row in reader:
            if row['Nasdaq Traded'].startswith('File Creation Time:'):
                footer=True;continue
            if footer or None in row or any(row.get(k) is None for k in required):raise ValueError()
            if row['Test Issue'] not in ('Y','N') or row['ETF'] not in ('Y','N'):raise ValueError()
            if row['Nasdaq Traded']!='Y' or row['Test Issue']=='Y' or row['ETF']=='Y':
                skipped+=1;continue
            symbol=row['Symbol'].strip();name=row['Security Name'].strip()
            if not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}',symbol):
                skipped+=1;continue  # Do not invent broker mappings for preferred-stock suffixes.
            if not name or len(name)>500 or symbol in rows:raise ValueError()
            rows[symbol]=(symbol,name)
        if not footer or not rows:raise ValueError()
        return rows,skipped
    except (ValueError,TypeError,KeyError,AttributeError,csv.Error):
        raise ValueError('Nasdaq 종목 목록이 불완전하거나 형식이 다릅니다. 기존 목록을 유지했습니다') from None


def save_directory(db,rows,source,url,**metadata):
    stamp=core.now()
    with db:
        db.execute("DELETE FROM securities WHERE market='US' AND source IN ('SEC 기업 목록','Nasdaq 종목 목록')")
        db.executemany('INSERT OR REPLACE INTO securities VALUES (?,?,?,?,?)',
                       [('US',symbol,name,source,stamp) for symbol,name in rows.values()])
    return dict(count=len(rows),updated_at=stamp,source=url,**metadata)


def refresh_us(db):
    try:raw=providers.fetch(SEC_URL,{'User-Agent':'AlphaSignal/0.1 personal research','Accept':'application/json'})
    except ValueError:
        # Public listing metadata comes from another official provider, not another SEC route.
        try:raw=providers.fetch(NASDAQ_URL,{'User-Agent':'AlphaSignal/0.1 personal research','Accept':'text/plain'})
        except ValueError:
            raise ValueError('SEC·Nasdaq 공개 종목 목록에 연결하지 못했습니다. 토스 키와 무관한 목록 다운로드 오류이며 기존 목록은 유지했습니다') from None
        rows,skipped=nasdaq_directory(raw)
        return save_directory(db,rows,'Nasdaq 종목 목록',NASDAQ_URL,skipped=skipped,
                              note='SEC 접근 실패로 Nasdaq 공식 목록 사용. ETF·시험 종목·지원하지 않는 심볼 제외. OTC 전체를 포함하지 않습니다.')
    try:
        data=json.loads(raw)
        if not isinstance(data,dict) or not data:raise ValueError()
        rows={}
        for row in data.values():
            symbol=row['ticker'].strip().upper();name=row['title'].strip()
            if not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}',symbol) or not name or len(name)>250:raise ValueError()
            rows[symbol]=(symbol,name)
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ValueError('SEC 기업 목록 형식이 다릅니다. 기존 목록을 유지했습니다') from None
    return save_directory(db,rows,'SEC 기업 목록',SEC_URL)
