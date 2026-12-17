# CLAUDE.md — docs/ (GitHub Pages)

`main` 브랜치의 `docs/` 폴더가 그대로 https://onesangel7776-blip.github.io/weekly-absorption/ 에 게시된다. 빌드 단계 없는 정적 HTML이며, 페이지는 같은 폴더의 JSON을 `fetch(..., {cache:'no-store'})`로 읽어서 그린다. 모든 페이지는 손으로 작성한 단일 HTML이라 직접 고쳐도 된다 (다크 테마, 한국어 UI, 상단 모듈 이동 바 공통).

## 페이지
| 경로 | 내용 | 데이터 |
|---|---|---|
| `index.html` | 커맨드 센터: 21티커 점수, 6개 기준 가중치, 국면, 주간 4티커와 단타 대상 | `absorption.json` |
| `v1-euro/` | 유로 봇: 프랍 3곳(TRADEDAY·MFFU·TPT, Tradeify 제외) | `data/euro_status.json` |
| `v2-binance/` | 바이낸스 SWEEP6 봇(6코인 3분봉) 상태: 잔고·포지션·6코인 신호·최근 매매·7일 잔고 (2026-12-17 V3-7에서 교체) | `data/bot_status.json` |
| `v3-dividend/` | 배당 적립 입력(나·아들·딸) + 10/20/30/40년 예상 | 구글 시트 `7_Dividend_Sim` (Apps Script 웹 앱 GET/POST) |
| `journal.html` | v-4 주간 스윙 원장 (최신 주 4티커, 원장은 최신순) | `journal_data.json` |
| `v5-ma-delta/` | v-5 단타 리플레이: 1m/2m/3m 계좌, 티커별 최적 TF, 원장 | `v5-ma-delta/journal_data_v5.json` |
| `infra.html` | 인프라/운영 현황 | — |

## JSON 파일은 직접 수정하지 말 것
- `docs/*.json`, `docs/v5-ma-delta/*.json`은 **생성물**이다. 원본은 루트 JSON이고 엔진·스크립트·`sync_to_pages.py`가 복사한다. 직접 고치면 다음 실행 때 덮어써진다.
  - 예외: v-4 원장 스크립트는 `docs/journal_data.json`도 원본처럼 직접 읽고 쓴다.
- `docs/data/bot_status.json`, `euro_status.json`은 외부 VPS 봇이 약 10분마다 커밋한다. 건드리면 `vps_watchdog.yml` 판정과 충돌한다.

## HTML 수정 시
- JSON 스키마 키(`selected`, `all_scored[].breakdown`, `weights`, `scalp_targets`, `accounts`, `ledger` 등)를 바꾸면 페이지와 `mcp_server.py`, 알림 스크립트가 함께 깨진다. 키는 추가만 할 것.
- v-3 페이지의 Apps Script URL은 공개 주소다 (PIN 없음, 오늘 입력한 행만 삭제 가능). 계산식은 `scripts/v3_dividend_notify.py`의 `project()`와 같아야 한다. 기본 가정은 "과거 흐름 반영"(QYLD 주가·배당 −3%/년).
- 예전 번들 페이지(`fetch("actions")` 방식)는 `archive/`에 있다. 다시 쓰지 말 것.
- 로컬 미리보기: 루트에서 `python -m http.server -d docs 8000` (fetch 때문에 `file://`로 열면 안 된다).
