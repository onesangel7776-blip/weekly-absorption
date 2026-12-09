# V5 예전 난수 시뮬레이션 보관 (2026-12-09)

이 폴더는 지우지 않고 보관만 한다.

- `scoring_engine_v5.py`, `daily_pnl_checker_v5.py`: 점수와 손익을 `random`으로 만들던 예전 V5 코드.
  `journal_data_v5.json`을 매 실행마다 덮어써서 원장이 쌓이지 않았다.
- `root/`, `docs_v5-ma-delta/`: 정지 시점의 JSON 사본과 예전 V5 페이지(압축 빌드 index.html, 메모용 entry.html).
- 대체: `v5_replay_sim.py` + `.github/workflows/v5_replay.yml` (실제 1분봉 장 마감 후 재생).
