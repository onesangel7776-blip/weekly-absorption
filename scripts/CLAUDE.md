# CLAUDE.md — scripts/

GitHub Actions가 저장소 루트를 작업 디렉터리로 실행하므로 경로는 모두 루트 기준 상대경로다 (`journal_data.json`, `docs/journal_data.json`).

## 파일
- **`weekly_swing_auto.py`** (`weekly_swing_auto.yml`, 월 14:35 UTC 진입 / 평일 22:30 UTC 관리)
  - `absorption.json`의 `selected` 4티커로 월요일에 진입하고 SL −0.8% / TP +1.6%를 확인
  - 토요일 07:30 KST 실행(금요일 일봉)이나 지난 주 포지션에서 SL·TP 모두 안 맞았으면 `손절(SL·금요일 종료)`로 SL 가격 청산
  - 명목 $9,250 (1% 리스크 $74), 환율 1350 고정
  - `journal_data.json`과 `docs/journal_data.json` 둘 다 저장, 시트 `6_Weekly_Swing_Sim`에 행 추가, Telegram (thread 14)
- **`update_journal_FINAL_WEEK_TICKER_ONCE_CAPITAL.py`** (`journal-FINAL-week-ticker-once.yml`, 매일 21:00 UTC)
  - 원장 정리 전용: 같은 주+같은 티커 중복은 최신 1개만, 주당 최대 4개 (`WEEKLY_TICKERS = 4`). 새 진입은 만들지 않는다.
- **`v3_dividend_notify.py`** (`v3_dividend_notify.yml`, 매일 00:30 UTC)
  - KST 10일: 누적 투자금 + 10/20/30/40년 예상 · 25일: 월급날 응원 + 입력 여부 · 말일: 이번 달 투자 금액. 그 외 날짜는 아무것도 보내지 않음
  - 데이터는 Apps Script 웹 앱(`?action=list`). 앞으로의 월 납입액은 사람별 지금까지 월평균
  - `--date YYYY-MM-DD`, `--force 10|25|last`, `--dry-run`
- **`weekly_auto.py`** — 이전 버전. 호출하는 워크플로 없음.

## 원장 불변 규칙
1. 무제한 누적: 지난 주차/거래를 삭제하거나 잘라내지 않는다 (안전장치 2000건만).
2. 한 주에 같은 티커는 한 번만 매매. 주당 4티커 고정 (자본 기준 개수 사용 안 함).
3. 진입은 월요일에만, 화~금은 손익 갱신만, 금요일 마감까지 남은 티커는 손절.
4. 잔고 = capital + total_pnl.
5. 숫자 필드에 `"1,000원"`, `"+$12"` 같은 문자열이 섞여 있다. 읽을 때는 항상 `parse_num()`을 거칠 것.

## 보안
- Telegram 토큰은 `os.getenv("TG_BOT_TOKEN", "")`로만 읽는다 (기본값 없음, 토큰은 재발급 완료). 새 코드도 키에 기본값을 넣지 말 것. chat ID 기본값은 비밀이 아니다.
- Google 서비스 계정은 `GOOGLE_SERVICE_ACCOUNT_JSON` 환경변수로만 받는다. 파일로 커밋하지 말 것.

## 로컬 테스트
Telegram/Sheet 키가 없으면 해당 단계만 건너뛴다. 원장을 쓰는 스크립트는 사본에서 먼저 돌릴 것:
```
cp journal_data.json /tmp/journal_backup.json
python scripts/weekly_swing_auto.py
git diff journal_data.json
```
