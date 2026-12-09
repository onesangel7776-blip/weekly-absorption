# CLAUDE.md — weekly-absorption (루트)

21개 티커(선물/ETF/코인/FX)를 매주 점수화해 **주간 4티커**를 고르고, 그 결과로 주간 스윙(v-4)과 초단타 리플레이(v-5)를 가상 매매한다. 외부 VPS 봇(v-1 유로, v-2 바이낸스)의 상태와 배당 적립(v-3)도 같은 GitHub Pages(`docs/`) 대시보드에 모은다. 서버 없이 GitHub Actions만으로 돌아간다.

하위 폴더 규칙: `data_collectors/CLAUDE.md`, `scripts/CLAUDE.md`, `docs/CLAUDE.md`.
(2026-12-10 정리 기준. 예전 V5 15슬롯·random 시뮬레이션·`actions` API 페이지는 `archive/`로 옮겼다.)

## 모듈 (서로 섞지 말 것)
| 모듈 | 내용 | 산출물 | 진입점 |
|---|---|---|---|
| 커맨드 센터 | 21티커 점수 → 국면별 4티커 선정, 단타 대상 결정 | `absorption.json` | `weekly_absorption_engine.py` (`weekly_absorption.yml`) |
| v-4 주간 스윙 | 선정 4티커를 월요일 진입, SL/TP/금요일 손절 | `journal_data.json` | `scripts/weekly_swing_auto.py` |
| v-5 단타 리플레이 | 선정 티커 중 마이크로 선물이 있는 것만 1m/2m/3m 리플레이 (유로 프랍 규칙) | `journal_data_v5.json`, `absorption_v5.json`, `best_tf_per_ticker.json` | `v5_replay_sim.py` (`v5_replay.yml`) |
| v-1 유로 / v-2 바이낸스 | 외부 VPS 봇 (이 저장소 밖) | `docs/data/euro_status.json`, `docs/data/bot_status.json` | 봇이 직접 커밋 |
| v-3 배당 | 나·아들·딸 배당 적립 기록 + 장기 예상 | 구글 시트 `7_Dividend_Sim` | `apps_script/v3_dividend.gs`, `scripts/v3_dividend_notify.py` |

- **주간 선정은 자본과 무관하게 4개 고정.** 예전 자본 기준(10M=3, 20M=4 …)은 쓰지 않는다 (`WEEKLY_TICKERS = 4`).
- **DXY는 국면 판단용 기준값이지 매매 대상이 아니다.** 21티커에 포함하지 않는다.
- 단타(v-5)는 선정 4티커 중 마이크로 선물이 있는 것만 한다. 빈자리를 다른 티커로 채우지 않는다 (0개인 주도 있음).
- V5는 V4 파일을 절대 덮어쓰지 않는다 (`sync_to_pages.py`의 `FILES_TO_SYNC`도 같은 분리).

## 점수 (weekly_absorption_engine.py)
- 6개 기준 가중치: COT 20% · 델타 20% · 기술(일목·엘파·하모닉 평균) 20% · ETF 자금(CMF) 15% · 천장/바닥(1년 범위 위치) 15% · 뉴스 10%.
- 상승 우위 5 이상이면 LONG, 아니면 SHORT. 표시 점수와 `breakdown`은 "선택한 방향을 지지하는 정도"다 (SHORT면 10 − 상승 우위).
- 티커 설정은 `tickers_21.json`. 뉴스는 루트 `news_hybrid.py`를 importlib로 읽는다 (Finnhub → GDELT).
- DXY 대체 순서: DX-Y.NYB(2회 재시도) → 6개 환율로 계산한 DXY. **FRED DTWEXBGS(광의 달러지수 ~124)는 DXY가 아니므로 쓰지 말 것** (가짜 "하락장" 판정 사고가 있었다).
- 점수 설명 CLI: `python mcp_server.py TLT` / `python mcp_server.py --all` (이름만 mcp, 실제로는 터미널 도구).

## 고정 규칙 (요청 없이 바꾸지 말 것)
- **v-5 프랍 규칙 = 유로 봇 실제 값:** 일 손실 650, 일 수익 상한 800, 전체 최대 손실 1800, 트레일링 DD 2000 (50,000+100에서 고정), 3연패 시 당일 중단, 주다스 시간(19:00·02:00·09:30 ET ±45분), 뉴스 ±15분(ForexFactory 주간 캘린더, 캐시 `data/news_calendar_week.json`), 세션 종료 60분 전 청산, 주말 금지.
- **v-5 진입/청산 = 바이낸스 V3-7 봇과 같은 로직:** MA2>4>8>16>32 + 일목(구름 위, 전환>기준, 미래 선행A>B) 2봉 확인, 거래량>0.9×MA20, CVD>CVD MA20, 델타 과열(최근 8봉 중 6봉 CLV ±0.2 초과) 차단. SL −0.6%, TP1 +0.8%(절반) 후 본절, 나머지는 전환/기준 역전·구름 이탈. 2계약, 계약당 비용 $1.24.
- **v-4:** 월 진입, SL/TP 판정, 금요일 장 마감까지 남은 티커는 손절 처리 (토 07:30 KST 실행이 금요일 일봉을 본다).
- v-1 대시보드에서 Tradeify는 제외 (프랍 3곳: TRADEDAY, MFFU, TPT).

## Actions 스케줄 (UTC)
- `weekly_absorption.yml` 금 21:30 — 21티커 점수 + 주간 4티커 + Telegram (토픽 4). `concurrency`로 중복 실행 방지
- `daily_dxy_nasdaq.yml` 매일 22:00 — 헤더 DXY/나스닥 갱신
- `weekly_swing_auto.yml` 월 14:35 진입, 평일 22:30 관리 — v-4 + 시트 `6_Weekly_Swing_Sim` + Telegram (thread 14)
- `daily_pnl.yml` 평일 13:30·21:00, `journal-FINAL-week-ticker-once.yml` 매일 21:00 — v-4 원장 정리 (새 진입 없음)
- `v5_replay.yml` 평일 22:20 — v-5 리플레이 + 시트 `5_MA_Scalp_Sim` + Telegram (thread 12)
- `v3_dividend_notify.yml` 매일 00:30 — 10일·25일·말일에만 v-3 Telegram (thread 16)
- (Actions 아님) v-3 입력 즉시 알림은 Apps Script `doPost`가 직접 보낸다. 토큰은 Apps Script 스크립트 속성 `TG_BOT_TOKEN` (코드에 넣지 말 것). Apps Script를 고치면 붙여 넣은 뒤 [배포 관리]에서 "새 버전"으로 재배포해야 URL이 유지된다.
- `vps_watchdog.yml` 10분마다 — `bot_status.json` 갱신이 멈추면 Telegram 경보
- 수동 전용(은퇴): `weekly.yml`(더미 `scoring_engine.py` → `absorption_dummy.json`), `v5-daily.yml`, `v5-ma-delta-auto.yml`

## 알아둘 함정
- `scoring_engine.py`는 더미 점수(`6.5 - i*0.15`)다. 실제 `absorption.json`과 섞지 말 것. 루트 `quantower_delta_collector.py`도 예전 V5용으로 호출하는 곳이 없다.
- 루트와 `data_collectors/`에 같은 이름 파일이 있다 (`news_hybrid.py`). 엔진은 **루트** 것을 쓴다.
- yfinance 1분봉은 최근 7일만, 시간대는 ET. CME 세션은 18:00 ET(전날) ~ 17:00 ET.
- `requirements.txt`가 없다. 워크플로마다 `pip install`로 직접 설치.

## Git
- 봇과 Actions가 `main`에 수시로 커밋한다 (V3-7 상태 약 10분마다). push 전에 항상 `git pull --rebase`.
- 자동 커밋 메시지 형식은 `chore(bot|swing|daily|weekly|v5): …`.
- Secrets: `FRED_API_KEY`, `FINNHUB_API_KEY`/`FINNHUB_KEY`(둘 다 쓰임), `TG_BOT_TOKEN`/`TELEGRAM_BOT_TOKEN`, `GOOGLE_SERVICE_ACCOUNT_JSON`. Telegram 채팅은 `-1005958497193`, 토픽은 워크플로마다 thread ID로 지정. 키는 코드에 넣지 말고 항상 `os.getenv`로 읽을 것.
- 구글 시트 탭: `2_Euro_Live`, `3_Binance_Live`, `4_Weekly_Score`, `5_MA_Scalp_Sim`, `6_Weekly_Swing_Sim`, `7_Dividend_Sim`. 서비스 계정이 이미 쓰기 권한을 갖고 있다.

## 로컬 실행
```
pip install requests yfinance pandas numpy
python weekly_absorption_engine.py                 # 주간 점수 (키 없으면 해당 소스만 중립)
python mcp_server.py TLT                           # 점수 분해
python v5_replay_sim.py --no-send --out-dir /tmp/v5  # v-5 리플레이 (전송·시트 생략)
python scripts/v3_dividend_notify.py --force 10 --dry-run
python -m http.server -d docs 8000                 # 대시보드 미리보기
```
테스트 스위트는 없다. 스크립트를 실행하고 생성된 JSON을 확인하는 방식으로 검증. 원장을 쓰는 스크립트는 사본에서 먼저 돌릴 것.

## 스타일
- 주석과 출력 메시지는 한국어, 시간은 KST 기준 (`ZoneInfo("Asia/Seoul")`, 실패 시 UTC+9 대체).
- JSON 저장은 `ensure_ascii=False, indent=2, encoding="utf-8"`. 키는 추가만 하고 이름 변경·삭제는 하지 말 것.
- 원장(journal)은 계속 누적한다. 기존 주차/거래 기록을 지우거나 잘라내지 말 것.
- 안 쓰는 파일은 지우지 말고 `archive/<이름>_<날짜>/`로 옮기고 README를 남긴다.
