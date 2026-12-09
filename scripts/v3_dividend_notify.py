"""
v3_dividend_notify.py - v-3 배당 투자(가상) 텔레그램 알림 (토픽 7, thread 16)

매일 KST 09:30에 GitHub Actions가 실행하고, 날짜에 따라 한 가지만 보낸다.
  - 10일: 사람별 누적 투자금 + 지금처럼 계속 넣으면 10/20/30/40년 뒤 예상 (배당 재투자)
  - 25일: 월급날 응원 ("월급 아껴쓰고 배당주에 투자해라") + 이번 달 입력 여부
  - 말일: 이번 달 사람별 투자 금액
데이터: 구글 시트 7_Dividend_Sim (Apps Script 웹 앱 URL, 환경변수 V3_APPS_SCRIPT_URL)
계산식과 기본 가정(과거 흐름 반영)은 docs/v3-dividend/index.html과 같다 (예시 계산, 실제 수익 보장 아님).

로컬 테스트:  python scripts/v3_dividend_notify.py --date 2026-12-10 --dry-run
"""

import argparse
import calendar
import json
import os
from datetime import datetime, timedelta, timezone

import requests

try:
    from zoneinfo import ZoneInfo
    KST = ZoneInfo("Asia/Seoul")
except Exception:  # pragma: no cover
    KST = timezone(timedelta(hours=9))

PAGE_URL = "https://onesangel7776-blip.github.io/weekly-absorption/v3-dividend/"
# 구글 시트 7_Dividend_Sim Apps Script 웹 앱 (공개 주소, 페이지에도 들어 있음)
DEFAULT_URL = "https://script.google.com/macros/s/AKfycbxngGTQMCt5mztATiL5zdAMk_eVCda2kLOzBBOrE6EJnSdsencrV7hMi11uX42LyookRQ/exec"
HORIZONS = [10, 20, 30, 40]

# 페이지 기본 가정과 동일 (페이지에서 바꾼 값은 그 브라우저에만 저장됨)
# 기본 = "과거 흐름 반영" (2026-12-10): QYLD는 상장 이후 주가·배당이 연 약 -3%씩 줄어든 흐름
ETFS = {
    "QYLD": {"yield": 0.105, "price_growth": -0.03, "div_growth": -0.03},
    "JEPI": {"yield": 0.075, "price_growth": 0.02, "div_growth": 0.02},
    "SCHD": {"yield": 0.035, "price_growth": 0.06, "div_growth": 0.06},
}
TAX = 0.15   # 미국 배당 원천징수
PEOPLE = {
    "me": {"name": "나", "age": 51, "type": "수익형", "alloc": {"QYLD": 0.5, "JEPI": 0.4, "SCHD": 0.1}},
    "son": {"name": "아들", "age": 22, "type": "성장형", "alloc": {"QYLD": 0.3, "JEPI": 0.3, "SCHD": 0.4}},
    "daughter": {"name": "딸", "age": 19, "type": "밸런스형", "alloc": {"QYLD": 0.4, "JEPI": 0.3, "SCHD": 0.3}},
}


def project(initial, monthly, alloc, years_list=HORIZONS, etfs=ETFS, tax=TAX):
    """매월 납입 + 배당 재투자(DRIP) 월 단위 계산.
    initial: 지금까지 넣은 돈(오늘 일시 투자로 가정), monthly: 앞으로 매월 넣을 돈."""
    st = {}
    for k, w in alloc.items():
        p = etfs[k]
        price = 100.0
        st[k] = {"w": w, "price": price, "dps": p["yield"] * price, "shares": initial * w / price,
                 "gp": (1 + p["price_growth"]) ** (1 / 12), "gd": (1 + p["div_growth"]) ** (1 / 12)}
    out, principal = {}, float(initial)
    last = max(years_list) * 12
    for m in range(1, last + 1):
        for s in st.values():
            s["price"] *= s["gp"]
            s["dps"] *= s["gd"]
            s["shares"] += monthly * s["w"] / s["price"]
            div = s["shares"] * s["dps"] / 12 * (1 - tax)
            s["shares"] += div / s["price"]
        principal += monthly
        if m % 12 == 0 and m // 12 in years_list:
            value = sum(s["shares"] * s["price"] for s in st.values())
            mdiv = sum(s["shares"] * s["dps"] / 12 * (1 - tax) for s in st.values())
            out[m // 12] = {"principal": round(principal), "value": round(value), "monthly_div": round(mdiv)}
    return out


def won(v):
    v = float(v)
    if abs(v) >= 100000000:
        return f"{v / 100000000:,.2f}억원"
    if abs(v) >= 10000:
        return f"{v / 10000:,.0f}만원"
    return f"{v:,.0f}원"


def load_entries():
    url = os.getenv("V3_APPS_SCRIPT_URL", "").strip() or DEFAULT_URL
    if not url:
        print("[시트] V3_APPS_SCRIPT_URL 없음 → 기록 없이 진행")
        return None
    try:
        r = requests.get(url, params={"action": "list"}, timeout=30)
        data = r.json()
        return data.get("entries", []) if data.get("ok") else None
    except Exception as e:
        print(f"[시트] 조회 실패: {e}")
        return None


def summarize(entries, month):
    s = {}
    for key in PEOPLE:
        rows = [e for e in entries if e.get("person") == key]
        rows_sorted = sorted(rows, key=lambda e: (e.get("month", ""), e.get("ts", "")))
        this_month = sum(e["amount"] for e in rows if e.get("month") == month)
        # 앞으로의 월 납입액 = 지금까지 넣은 달들의 월평균 (금액이 달마다 달라서)
        months = len({e.get("month") for e in rows_sorted})
        plan = round(sum(e["amount"] for e in rows) / months) if months else 0
        s[key] = {"total": sum(e["amount"] for e in rows), "this_month": this_month, "plan": plan,
                  "count": len(rows)}
    return s


def msg_10th(s, month):
    lines = [f"💰 배당주 투자 현황 ({month})", "지금까지 넣은 돈 + 앞으로도 월평균만큼 넣고 배당을 다시 투자하면:"]
    for key, p in PEOPLE.items():
        x = s[key]
        lines.append("")
        lines.append(f"■ {p['name']} ({p['type']}) 누적 {won(x['total'])} · 월평균 {won(x['plan'])}")
        if x["total"] <= 0 and x["plan"] <= 0:
            lines.append("  아직 입력이 없습니다.")
            continue
        proj = project(x["total"], x["plan"], p["alloc"])
        for y in HORIZONS:
            r = proj[y]
            lines.append(f"  +{y}년({p['age'] + y}세): 자산 {won(r['value'])} · 월배당 {won(r['monthly_div'])}")
    lines += ["", "※ 가정값으로 계산한 예시입니다 (실제 수익 보장 아님).", PAGE_URL]
    return "\n".join(lines)


def msg_25th(s, month):
    lines = ["📣 월급날입니다!", "월급 아껴쓰고 배당주에 투자해라. 💪", ""]
    for key, p in PEOPLE.items():
        x = s[key]
        state = f"이번 달 {won(x['this_month'])} 입력 완료 ✅" if x["this_month"] > 0 else "이번 달 아직 입력 전"
        lines.append(f"• {p['name']}: {state}")
    lines += ["", f"입력하기: {PAGE_URL}"]
    return "\n".join(lines)


def msg_last_day(s, month):
    lines = [f"🧾 {month} 이번 달 투자 금액"]
    total = 0
    for key, p in PEOPLE.items():
        x = s[key]
        total += x["this_month"]
        lines.append(f"• {p['name']} ({p['type']}): {won(x['this_month'])}  (누적 {won(x['total'])})")
    lines += [f"합계: {won(total)}", "", "다음 달에도 꾸준히! " + PAGE_URL]
    return "\n".join(lines)


def send_telegram(text):
    token = os.getenv("TG_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TG_CHAT_ID", "").strip()
    thread_id = os.getenv("TG_THREAD_ID", "").strip()
    if not token or not chat_id:
        print("[텔레그램] 토큰/채팅 ID 없음 → 전송 생략")
        return
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if thread_id:
        payload["message_thread_id"] = int(thread_id)
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=15)
        print(f"[텔레그램] 전송 결과 {r.status_code} {r.text[:120] if r.status_code != 200 else ''}")
    except Exception as e:
        print(f"[텔레그램] 전송 실패: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="테스트용 날짜 YYYY-MM-DD (기본: 오늘 KST)")
    ap.add_argument("--dry-run", action="store_true", help="전송하지 않고 출력만")
    ap.add_argument("--force", choices=["10", "25", "last"], help="날짜와 관계없이 해당 알림 생성")
    args = ap.parse_args()

    today = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else datetime.now(KST).date()
    month = today.strftime("%Y-%m")
    last_dom = calendar.monthrange(today.year, today.month)[1]
    kind = args.force or ("10" if today.day == 10 else "25" if today.day == 25 else "last" if today.day == last_dom else None)
    if not kind:
        print(f"{today}: 알림 날짜(10일·25일·말일)가 아님 → 종료")
        return

    entries = load_entries()
    s = summarize(entries or [], month)
    text = {"10": msg_10th, "25": msg_25th, "last": msg_last_day}[kind](s, month)
    if entries is None:
        text += "\n\n(구글 시트 연결 전이라 입력 기록이 반영되지 않았습니다)"
    print(text)
    if not args.dry_run:
        send_telegram(text)


if __name__ == "__main__":
    main()
