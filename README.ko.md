# Alpha Signal Ledger

규칙 기반 한국 주식 전략과 두 LLM의 판단을 실시간으로 기록해 검증하는 프로젝트입니다. KRX 거래일마다 주가가 움직이기 전에 규칙과 모델의 판단을 기록하고, 서로 독립된 두 시각 인증 기관의 RFC 3161 시각 도장으로 기록 시점을 증명합니다.

상태: 2026-11-23부터 기록 중, 공개 전까지 비공개(2027년 5월 공개 예정). 평가 방법은 첫 기록 전에 정하고 도장을 받았습니다([PREREGISTRATION.md](PREREGISTRATION.md), 영문 원문이 기준).

English: [README.md](README.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/timeline_dark.png">
  <img alt="첫 기록의 타임라인: 입력은 기록 전에 끝나고, 수익률은 다음 시가부터 5·10·20거래일로 잼" src="docs/images/timeline_light.png">
</picture>

## 목적

LLM의 종목 판단은 과거 뉴스로 백테스트하기 어렵습니다. 모델이 학습 자료에서 그 뒤의 일을 이미 봤을 수 있기 때문입니다. 이 프로젝트는 반대로 앞으로 검증합니다. 판단은 내린 시점에 기록하고, 그 뒤에 생긴 주가로 채점합니다. 매매 규칙도 같은 방식으로 함께 검증합니다.

## 한눈에 보기

| | |
| --- | --- |
| 시장 | KRX(코스피·코스닥), KRX OPEN API 일봉 |
| 전략 | 시장 필터가 붙은 추세 추종, alpha_signal 엔진 `ai-dual-2026-11-02`에서 고정 |
| LLM | Claude Opus 5.5, GPT-6.1 Sol. 같은 입력, 시장 판단과 종목별 판단, 근거 기사 인용 |
| 뉴스 입력 | 네이버 뉴스 검색, 최근 7일, 제목·요약 |
| 채점 | 다음 시가부터 5·10·20거래일 뒤 종가까지, 왕복 비용 0.6%, 동일가중 기준 수익률과 비교 |
| 시점 증명 | 기록마다 SHA-256, FreeTSA·DigiCert 시각 도장 |

## 동작 방식

```mermaid
flowchart LR
  K["KRX OPEN API<br/>일봉"] --> D[("가격 DB")]
  D --> R["고정 규칙<br/>frozen/"]
  R -->|"price_eligible 상위 5"| T["LLM 대상"]
  N["네이버 뉴스<br/>최근 7일"] --> M
  T --> M["Claude Opus 5.5<br/>GPT-6.1 Sol"]
  M --> V{"답 검사<br/>1회 재시도"}
  R --> J["records/YYYY-MM-DD.json"]
  V --> J
  J --> H["SHA-256"]
  H --> S["FreeTSA · DigiCert<br/>RFC 3161"]
  S --> G["stamps/ · git push"]
```

KRX 거래일마다 한 번, 직전 거래일 자료가 공개된 뒤 실행합니다.

1. **가격:** 직전 거래일 일봉을 로컬 가격 DB에 추가합니다.
2. **규칙:** `frozen/`의 전략을 마지막으로 끝난 거래일(`as_of`)까지의 일봉으로 계산합니다. 파일 해시는 `frozen/FROZEN.json`에 있습니다.
3. **LLM 검토:** 시장 전체와 LLM 대상 종목의 뉴스를 모읍니다. 두 모델이 같은 입력을 받아 시장 판단(`allow`, `caution`, `avoid`, `unknown`)과 종목별 판단(`keep`, `review`, `avoid`)을 내고, 근거로 입력의 기사 번호를 인용합니다.
4. **기록:** `records/<실행일>.json`을 쓰고 SHA-256에 시각 도장을 받은 뒤 커밋하고 push합니다.

기록은 거래일마다 최대 하나입니다. 빠진 날은 빈 날로 남고, 기록을 나중에 채우거나 고치지 않습니다.

**LLM 대상:** 종목 규칙을 통과한 종목(`price_eligible = True`) 중 순위 상위 5개입니다. 앱 자체의 뉴스 검토는 관찰 목록에서 최대 3종목만 다룹니다. 관찰 목록은 더 엄격한 조건(20일 평균 거래대금 100억 원 이상, 손절 폭 8% 이하)을 써서 약세장에서는 비기 쉽고, 지금까지 모든 기록에서 비어 있었습니다. 종목 규칙으로 고르면 매일 표본이 생깁니다.

**답 검사:** 시장·종목 목록이 입력과 다르거나 입력에 없는 출처를 인용한 답은 고정 코드가 거부합니다. 답이 거부되거나 호출이 실패하면 같은 입력으로 한 번 더 묻고, 그것도 실패하면 그날 그 모델은 판단 없음입니다. 모든 시도는 `attempts`에 저장하고, 거부된 답은 원문도 남깁니다.

**재현성:** 규칙은 최근 61거래일만 읽습니다. 따라서 어느 기록이든 공개 KRX 일봉과 `frozen/` 코드로 규칙 결과를 다시 계산할 수 있습니다.

### 전략 규칙

| 규칙 | 조건 |
| --- | --- |
| 추세 | 종가 > 20일 평균 > 60일 평균 |
| 모멘텀 | 20일·60일 수익률 > 0 |
| 유동성 | 20일 평균 거래대금 ≥ 10억 원 |
| 변동성 | 손절 폭 max(4%, 2 × ATR14 / 종가) ≤ 12% |
| 과열 | 종가 − 20일 평균 ≤ 2 × ATR14 |
| 가격 연속성 | 최근 60거래일에 전일 종가 대비 시가 갭 30% 초과 없음 |
| 순위 | (0.6 × 60일 수익률 + 0.4 × 20일 수익률) ÷ (ATR14 / 종가) |
| 시장 필터 | 유동성 조건을 넘는 종목 100개 이상, 그중 60일 평균 위 종목 50% 이상, 20일 수익률 중앙값 > 0 |

시장 필터만 빼고 모든 규칙을 통과한 종목이 `price_eligible`입니다. 시장 필터까지 통과하면 전략의 매수 목록(`entries_after_market_rule`)에 들어갑니다.

### 시장 필터

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/market_filter_dark.png">
  <img alt="2026년 시장 필터: 60일 평균 위 종목 비중과 20일 수익률 중앙값, 진입이 허용된 기간은 음영" src="docs/images/market_filter_light.png">
</picture>

시장 필터는 2026년 10월 중순부터 꺼져 있습니다(마지막 허용은 2026-10-12 종가 기준). 그래서 지금까지 모든 기록에서 전략의 매수 목록이 비어 있습니다. 그림은 기록과 같은 고정 함수로 계산했고, 각 기록의 `as_of` 날짜 값은 기록의 `market_context`와 같습니다.

## 평가

첫 기록 전에 [PREREGISTRATION.md](PREREGISTRATION.md)에 정한 내용의 요약입니다.

| 항목 | 기준 |
| --- | --- |
| 진입 | 기록 `created_at` 이후 첫 KRX 거래일 시가(`as_of` 종가 아님) |
| 기간 | 5·10·20거래일, 진입가 대비 종가 |
| 비용 | 왕복 0.6%(편도 0.3%) |
| 기준 수익률 | 같은 진입일, 20일 평균 거래대금 10억 원 이상 KRX 종목 동일가중 |
| 통계 | 평균·중앙값 초과수익, 적중률, 종목-일 수, 날짜 단위 블록 부트스트랩 |

```mermaid
flowchart TD
  U["신호가 있는 KRX 종목<br/>2,746"] --> P["price_eligible<br/>8"]
  U --> B["기준 수익률<br/>유동성 조건 KRX 종목, 동일가중"]
  P -->|"시장 필터 켜짐"| E["전략 매수 목록<br/>0 (필터 꺼짐)"]
  P -->|"순위 상위 5"| T["LLM 대상<br/>5"]
  T --> C["Claude<br/>keep · review · avoid"]
  T --> G["GPT<br/>keep · review · avoid"]
```

<sub>숫자는 2026-11-24 기록 기준.</sub>

질문:

1. `price_eligible` 종목이 기준 수익률보다 나은가?
2. LLM 대상 중 `keep` 종목이 `avoid` 종목보다 나은가? (모델별, 두 모델 일치)
3. 시장 판단이 `avoid`인 날 뒤에 기준 수익률이 더 약한가?

결과가 없는 집단까지 모든 집단을 보고합니다. 기록 기간에는 설정을 바꾸지 않으며, 바꾸면 새 기록 버전으로 따로 보고합니다.

## 과거 자료 검증 (2010~2025)

전향 기록은 몇 년이 걸립니다. 과거 자료 검증은 그중 일부에 지금 답합니다. 같은 규칙을 규칙이 한 번도 보지 않은 15년치 KRX 자료(규칙은 2025-10~2026-10 자료로 만듦)에 돌리고, 미리 정한 대안 5개와 비교해 선택 기간으로 하나를 고른 뒤 확인 기간을 한 번만 돌렸습니다. 전체 보고서: [study/REPORT.md](study/REPORT.md)(영문).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/study_equity_dark.png">
  <img alt="선택 기간과 확인 기간의 앱 규칙과 비교 기준 누적 수익" src="docs/images/study_equity_light.png">
</picture>

| 편도 비용 0.3% 차감 후 | 2011~2019 (선택) | 2020~2025 (확인) |
| --- | ---: | ---: |
| 앱 종목 규칙, 시장 필터 없음 (선택된 후보) | 연 +5.1%, Sharpe 0.36 | 연 +3.6%, Sharpe 0.28 |
| 앱 종목 규칙 + 시장 필터 | +3.1%, Sharpe 0.32 | +7.6%, Sharpe 0.62 |
| 같은 유동 종목 동일가중 | −3.1% | +0.4% |
| 코스피형 지수(비용 차감 전) | +1.0% | +8.3% |

앱의 전체 매매 규칙(손절, 수량 계산, 손실 한도)은 앱 엔진의 수정주가 결함을 바로잡으면 2010~2019년 −3.9%입니다. 2020~2025년은 손실 한도 없이 −4.4%, 앱 그대로면 2021년 8월에 매매가 멈춘 채 +3.5%입니다.

**결론: 비용을 빼면 믿을 만한 초과수익은 없습니다.** 규칙은 같은 종목을 똑같이 나눠 산 것보다 나았지만, 90% 구간이 모두 0을 포함하고 Deflated Sharpe는 0.36이며, 확인 기간에는 코스피형 지수보다 못했고, 비용을 편도 0.5%로 올리면 2011~2019년 연 +0.7%, 2020~2025년 연 −0.6%가 됩니다. 교과서적인 12-1 모멘텀과 1개월 반전은 두 기간 모두 손실이었습니다. 검증 방법과 선택 결과는 확인 기간을 계산하기 전에 시각 도장을 받았습니다.

## 기록 예시

[`records/2026-11-23.json`](records/2026-11-23.json)에서 목록마다 한 항목, 몇 개 칸만 남긴 것입니다.

```json
{
  "run_day": "2026-11-23",
  "created_at": "2026-11-23T16:36:36+09:00",
  "as_of": "2026-11-20",
  "market_context": {"2026-11-23": {"KR": {"sample": 792, "above_ma60_fraction": 0.195707,
                                            "median_momentum20": -0.121354, "allow_entries": false}}},
  "counts": {"price_eligible": 17, "entries_after_market_rule": 0, "watchlist": 0, "llm_targets": 5},
  "llm_targets": {"symbols": ["093320", "079940", "293490", "000400", "003490"]},
  "price_eligible": [{"symbol": "093320", "name": "케이아이엔엑스", "close": 173000.0, "momentum20": 0.27864,
                      "eligible": false, "reasons": ["시장 추세 약화"]}],
  "news": {"items": [{"id": "N1", "title": "블랙먼데이···코스피 3.31% 폭락",
                      "published_at": "2026-11-23T07:32:00+00:00"}]},
  "llm_reviews": {
    "claude-opus-5-5": {
      "markets": [{"market": "KR", "stance": "avoid", "source_ids": ["N1", "N3", "N6", "N11", "N13", "N14", "N17", "N20"]}]
    },
    "gpt-6.1-sol": {
      "markets": [{"market": "KR", "stance": "caution", "source_ids": ["N3", "N11", "N14", "N20"]}],
      "candidates": [{"symbol": "003490", "decision": "review", "source_ids": ["N43", "N44", "N45", "N49", "N51"],
                      "catalyst": "…", "invalidation": "…", "reason": "…"}]
    }
  }
}
```

## 검증

기록 시점은 누구나 확인할 수 있습니다.

```sh
shasum -a 256 records/2026-11-23.json                      # stamps/2026-11-23.json의 "sha256"과 비교
openssl ts -reply -in stamps/2026-11-23.freetsa.tsr -text  # "Message data"는 같은 해시, "Time stamp"는 도장 시각
openssl ts -verify -digest <sha256> -sha256 -in stamps/2026-11-23.freetsa.tsr \
  -CAfile cacert.pem -untrusted tsa.crt                    # FreeTSA 인증서: freetsa.org/files/
```

지금까지 한 확인(작성자, 2026-11-23·24, 독립 검토는 아직 없음):

| 확인 | 결과 |
| --- | --- |
| 기록·`PREREGISTRATION.md` 해시와 도장 응답 속 해시 | 6건 모두 일치(기록 2개 + 사전 등록, 기관 2곳씩) |
| 인증서 체인(`openssl ts -verify`) | 6건 모두 OK |
| 사전 등록이 첫 기록보다 먼저인가 | 사전 등록 16:36:25 KST, 첫 기록 16:37:49 KST(2026-11-23) |
| `frozen/` 파일과 `FROZEN.json` | 9개 모두 일치 |
| KRX에서 새로 받은 가격 DB로 다시 만든 기록 | `as_of`, 시장 지표, `price_eligible` 17종목, LLM 대상 모두 같음 |
| LLM 호출 없는 시험 실행과 2026-11-24 기록 | `as_of`, 개수, LLM 대상 같음 |
| 재시도 로직, 가짜 답 5가지(거부 후 정상, 두 번 거부, 정상, 네트워크 오류, 답변 거절) | 모두 예상대로 |

## 한계

- 하루 LLM 대상이 약 5종목이라 표본이 천천히 쌓입니다.
- 뉴스 입력은 기사 전문이 아니라 검색 결과의 제목·요약입니다.
- 시장은 한국(KRX) 하나입니다.
- 약세장에서 기록을 시작했고, 전략의 매수 목록은 지금까지 계속 비어 있습니다.
- 평가 코드는 아직 없습니다. PREREGISTRATION.md대로 만듭니다.

## 변경 이력

첫 기록 이후 바뀐 것은 기록기뿐입니다. 전략, LLM 대상, 평가 방법은 그대로입니다.

### 2026-11-24

- 거부되거나 실패한 LLM 답은 같은 입력으로 한 번 더 묻고, 모든 시도를 `attempts`에 저장(거부된 답은 원문 포함). 이날 기록에서 Claude 답이 거부돼(시장 목록이 입력과 다름) 버려진 것이 계기. 이날 기록은 그대로 둠.
- README 새로 씀, 국문 README와 그림 추가(`docs/make_figures.py`).
- 2010~2025 KRX 자료로 규칙의 과거 검증(`study/`), 전향 기록과는 별도.

### 2026-11-23

- openssl 없이 시각 도장 요청, 시각은 ISO 8601 UTC로 저장.
- KRX에서 가격 DB 재구축, 빠진 거래일은 다음 실행 때 동기화, 기록 파일 원자적 쓰기, `runner` 칸(호스트 이름 해시).
- 첫 기록.

## 파일 구성

```
record.py               매일 실행하는 기록기(--dry-run, --no-llm, --check)
frozen/                 기록에 쓰는 전략 코드, 파일별 SHA-256은 FROZEN.json
records/                거래일마다 JSON 하나
stamps/                 RFC 3161 요청·응답 파일과 날짜별 요약
PREREGISTRATION.md      첫 기록 전에 도장을 받은 평가 방법(.json: 해시와 도장)
docs/make_figures.py    README 그림(기록과 로컬 가격 DB에서 계산)
study/                  과거 자료 검증 2010~2025: 검증 방법, 코드, 도장, 결과(study/REPORT.md)
docs/images/            그림, 라이트·다크
README.md               영문 README
설치.command / 제거.command   macOS 예약 실행 설치·제거
```

투자 권유가 아닙니다. 실제 주문은 내지 않습니다.
