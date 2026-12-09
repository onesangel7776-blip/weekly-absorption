# CLAUDE.md — data_collectors/

원천 데이터를 가져오는 독립 함수 모듈 모음. 서로 import하지 않는다.

**주의: 현재 실제 주간 엔진(`weekly_absorption_engine.py`)은 이 폴더를 쓰지 않는다.** 엔진은 COT(CFTC API)·델타·ETF 자금·천장/바닥·기술 지표를 자체 함수로 계산하고, 뉴스만 **루트** `news_hybrid.py`를 읽는다. 이 폴더는 예전 4레이어(Box/COT/Flow/News) 시절 모듈과 단독 테스트용으로 남아 있다. 엔진 동작을 바꾸려면 엔진 파일을 고칠 것.

## 모듈
| 파일 | 내용 | 키 |
|---|---|---|
| `box_collector.py`, `price.py` | yfinance / Yahoo chart API 박스·거래량 | 없음 |
| `cot_collector.py`, `cftc.py` | CFTC COT | 없음 |
| `etf_flow.py`, `flow_collector.py` | `(Close-Open)*Volume` 근사 자금 흐름 | `FINNHUB_API_KEY` |
| `news_collector.py`, `finnhub_sentiment.py`, `news_hybrid.py` | Finnhub 뉴스 (+GDELT) | `FINNHUB_API_KEY`/`FINNHUB_KEY` |
| `fred.py` | FRED `DTWEXBGS`, `DGS10`, `VIXCLS` | `FRED_API_KEY` |
| `quantower_delta_collector_v5_3TRACK.py` | 예전 V5 random 시뮬레이션 (은퇴, 호출 없음) | — |

## 규칙
- **실패해도 예외를 던지지 않는다.** 실패하면 `{"error": "..."}` 또는 `None`/중립값을 반환한다. 키가 없으면 `{"error": "NO_KEY"}`.
- HTTP 요청에는 항상 `timeout=10~15`. Yahoo 비공식 API에는 `User-Agent` 헤더가 필요.
- Finnhub 키는 `os.getenv("FINNHUB_API_KEY") or os.getenv("FINNHUB_KEY")`처럼 둘 다 읽을 것.
- **`fred.py`의 `DTWEXBGS`는 광의 달러지수(~124)라 DXY(~104)가 아니다.** 국면 판단용 DXY로 쓰지 말 것.
- Free tier 한도: Finnhub 60회/분, FRED 120회/분. 21티커 루프에 sleep 없이 요청을 늘리지 말 것.
- 단독 테스트: `python -c "from data_collectors.fred import fetch_all; print(fetch_all())"` (루트에서 실행).
