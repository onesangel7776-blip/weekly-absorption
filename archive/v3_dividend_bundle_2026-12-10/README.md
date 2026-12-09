# v-3 배당 예전 페이지 보관 (2026-12-10)

지우지 않고 보관만 한다.

- `index.html`: 예전 v-3 배당 페이지 (압축 빌드, 아티팩트 전용 `fetch("actions")` 저장 방식이라 GitHub Pages에서는 저장이 동작하지 않았다).
- 대체: `docs/v3-dividend/index.html` (손으로 작성) + `apps_script/v3_dividend.gs` (구글 시트 7_Dividend_Sim) + `scripts/v3_dividend_notify.py` / `.github/workflows/v3_dividend_notify.yml` (텔레그램 토픽 7).
