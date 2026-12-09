"""
mcp_server.py - 티커 점수 분해 (수동 CLI)  "TLT 왜 6.5점이야?"

[2026-12-10] 현재 absorption.json 구조(weekly_absorption_engine.py 생성)에 맞게 다시 작성.
  - 6개 기준: COT 20% · 델타 20% · 기술(일목·엘파·하모닉 평균) 20% · ETF 자금 15% · 천장/바닥 15% · 뉴스 10%
  - breakdown 점수는 "선택된 방향(LONG/SHORT)을 얼마나 지지하는지" (SHORT면 10 - 상승 우위)
이름은 예전 그대로 두었지만 MCP 서버가 아니라 터미널에서 실행하는 설명 도구다.

사용법:
  python mcp_server.py TLT          # 한 티커 분해
  python mcp_server.py --all        # 21개 점수 순위
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LABELS = {
    "cot": "COT (투기 포지션)",
    "delta": "델타 (매수·매도 우위)",
    "tech": "기술 (일목·엘파·하모닉 평균)",
    "etf_flow": "ETF 자금 흐름 (CMF)",
    "floor_ceiling": "천장/바닥 (1년 범위 위치)",
    "news": "뉴스 심리",
}
TECH_KEYS = ("ichimoku", "elliott", "harmonic")


def load(path=None):
    p = Path(path) if path else ROOT / "absorption.json"
    if not p.exists():
        p = ROOT / "docs" / "absorption.json"
    with open(p, encoding="utf-8") as f:
        return json.load(f), p


def fmt(v):
    return "-" if v is None else f"{v:.2f}"


def explain(ticker, data):
    ticker = ticker.upper()
    rows = data.get("all_scored", [])
    item = next((x for x in rows if x["ticker"].upper() == ticker), None)
    if not item:
        print(f"{ticker}: absorption.json에 없음. 있는 티커: {', '.join(x['ticker'] for x in rows)}")
        return
    weights = data.get("weights", {})
    bd = item.get("breakdown", {})
    tech_vals = [bd[k] for k in TECH_KEYS if bd.get(k) is not None]
    parts = {k: bd.get(k) for k in ("cot", "delta", "etf_flow", "floor_ceiling", "news")}
    parts["tech"] = sum(tech_vals) / len(tech_vals) if tech_vals else None
    rank = [x["ticker"] for x in rows].index(item["ticker"]) + 1
    selected = [x["ticker"] for x in data.get("selected", [])]
    scalp = [x["ticker"] for x in data.get("scalp_targets", [])]
    src = item.get("sources", {})

    print(f"\n=== {item['ticker']} ({item.get('name_ko') or ''}) 점수 분해 ===")
    print(f"점수 {item['score']:.2f} / 방향 {item['bias']} / 21개 중 {rank}위")
    print(f"주간 선정: {'예' if item['ticker'] in selected else '아니오'}"
          f" · 단타 대상: {'예' if item['ticker'] in scalp else '아니오'}")
    print(f"시장 국면: {data.get('market_regime')} (DXY {data.get('dxy', {}).get('price')})\n")
    total_w = 0.0
    total = 0.0
    for k in ("cot", "delta", "tech", "etf_flow", "floor_ceiling", "news"):
        w = weights.get(k, 0)
        v = parts.get(k)
        contrib = "" if v is None else f" → 기여 {w * v:.2f}"
        if v is not None:
            total_w += w
            total += w * v
        print(f"  {LABELS[k]:<24} {int(w * 100):>3}%  점수 {fmt(v)}{contrib}")
        if k == "tech":
            print(f"      일목 {fmt(bd.get('ichimoku'))} · 엘파 {fmt(bd.get('elliott'))} · 하모닉 {fmt(bd.get('harmonic'))}")
        source = src.get(k) if k != "tech" else src.get("ichimoku")
        if source:
            print(f"      출처: {source}")
    if total_w:
        print(f"\n  가중 평균 {total / total_w:.2f} (빠진 기준은 가중치에서 제외)")
    print("  점수는 선택한 방향을 지지하는 정도 (SHORT면 10 - 상승 우위)")
    print(f"생성 시각: {data.get('updated_at_kst') or data.get('date')}")


def show_all(data):
    selected = {x["ticker"] for x in data.get("selected", [])}
    print(f"\n=== 21티커 순위 ({data.get('date')}, {data.get('market_regime')}) ===")
    for i, x in enumerate(data.get("all_scored", []), 1):
        mark = " ← 선정" if x["ticker"] in selected else ""
        print(f"{i:>2}. {x['ticker']:<7} {x['bias']:<5} {x['score']:5.2f}  {x.get('name_ko') or ''}{mark}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        data, path = load()
    except FileNotFoundError:
        print("absorption.json 없음. 먼저 weekly_absorption.yml(또는 weekly_absorption_engine.py)을 실행할 것")
        sys.exit(1)
    arg = sys.argv[1] if len(sys.argv) > 1 else "--all"
    if arg == "--all":
        show_all(data)
    else:
        explain(arg, data)
