import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests
import yfinance as yf

KST = timezone(timedelta(hours=9))
now_kst = datetime.now(KST)
today_str = now_kst.strftime("%Y-%m-%d")
time_str = now_kst.strftime("%Y-%m-%d %H:%M")
weekday_kst = now_kst.weekday()  # 0=월, 1=화, 2=수, 3=목, 4=금, 5=토, 6=일

SPREADSHEET_ID = "1ygZcJ_lErMppBO-14KaqVl4v2O_Kl8N7vGeirZOmoWY"
TARGET_SHEET_GID = 1612543461
TARGET_SHEET_NAME = "6_Weekly_Swing_Sim"

# 토큰은 GitHub Secrets(TG_BOT_TOKEN)로만 받는다. 코드에 기본값을 두지 않는다.
TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.getenv("TG_CHAT_ID", "-1005958497193").strip()
TG_THREAD_ID = 14

SL_PCT = 0.008        # -0.8%
TP_PCT = 0.016        # +1.6%
NOTIONAL_USD = 9250.0 # 1% 리스크($74) / 0.8% SL 기준 명목 포지션 규모
KRW_PER_USD = 1350.0

YF_SYMBOL_MAP = {
    "BTC": "BTC-USD",
    "ETH": "ETH-USD",
    "IBIT": "IBIT",
    "TLT": "TLT",
    "UNG": "UNG",
    "GLD": "GLD",
    "SLV": "SLV",
    "SPY": "SPY",
    "QQQ": "QQQ",
    "XLF": "XLF",
    "MNQ": "NQ=F",
    "MES": "ES=F",
    "MYM": "YM=F",
    "M2K": "RTY=F",
    "MGC": "GC=F",
    "SIL": "SI=F",
    "MCL": "CL=F",
    "M6E": "6E=F",
    "M6B": "6B=F",
}


def load_json(path_str, default):
    p = Path(path_str)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path_str, obj):
    p = Path(path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def send_telegram(text):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    payload = {
        "chat_id": TG_CHAT_ID,
        "message_thread_id": TG_THREAD_ID,
        "text": text,
    }
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json=payload,
            timeout=15,
        )
        r.raise_for_status()
        print("Telegram sent to topic 14.")
    except Exception as e:
        print(f"Telegram send error: {e}")


def get_gsheet_worksheet():
    sa_raw = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not sa_raw:
        print("GOOGLE_SERVICE_ACCOUNT_JSON not set; skipping Google Sheets logging.")
        return None
    try:
        import gspread
        from google.oauth2.service_account import Credentials

        sa_info = json.loads(sa_raw)
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        creds = Credentials.from_service_account_info(sa_info, scopes=scopes)
        gc = gspread.authorize(creds)
        sh = gc.open_by_key(SPREADSHEET_ID)

        for ws in sh.worksheets():
            if ws.id == TARGET_SHEET_GID or ws.title == TARGET_SHEET_NAME:
                return ws
        return sh.worksheet(TARGET_SHEET_NAME)
    except Exception as e:
        print(f"Google Sheets connection error: {e}")
        return None


def append_sheet_rows(ws, rows):
    if ws is None or not rows:
        return
    try:
        # A~I열: 시간 | 종목 | 방향 | 진입가 | 청산가 | 손절/익절 | 수익($) | 누적수익($) | 비고
        ws.append_rows(rows, value_input_option="USER_ENTERED")
        print(f"Appended {len(rows)} row(s) to {ws.title}.")
    except Exception as e:
        print(f"Google Sheets append error: {e}")


def fetch_daily_ohlc(sym, yf_sym=None):
    target = yf_sym or YF_SYMBOL_MAP.get(sym, sym)
    try:
        df = yf.Ticker(target).history(period="5d", interval="1d")
        if df is None or df.empty:
            return None
        last = df.iloc[-1]
        return {
            "yf_symbol": target,
            "open": round(float(last["Open"]), 4),
            "high": round(float(last["High"]), 4),
            "low": round(float(last["Low"]), 4),
            "close": round(float(last["Close"]), 4),
        }
    except Exception as e:
        print(f"yfinance error for {sym} ({target}): {e}")
        return None


def current_monday_str(dt_kst):
    mon = dt_kst - timedelta(days=dt_kst.weekday())
    return mon.strftime("%Y-%m-%d")


def us_session_is_open(dt_kst):
    """KST 시각이 미국 주식 정규장(09:30~16:00 ET, 평일) 안인지."""
    try:
        from zoneinfo import ZoneInfo

        et = dt_kst.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        # zoneinfo를 못 쓰면 EST(-5)로 근사한다.
        et = dt_kst.astimezone(timezone(timedelta(hours=-5)))
    return et.weekday() < 5 and (9, 30) <= (et.hour, et.minute) < (16, 0)


def calc_pnl_usd(side, entry, exit_px):
    if not entry or entry <= 0:
        return 0.0
    ret = (exit_px - entry) / entry if side == "LONG" else (entry - exit_px) / entry
    return round(NOTIONAL_USD * ret, 2)


def main():
    abs_data = load_json("absorption.json", {})
    if not abs_data:
        raise SystemExit("absorption.json not found or empty")

    j_data = load_json("journal_data.json", load_json("docs/journal_data.json", {}))
    if not isinstance(j_data, dict):
        j_data = {}

    ledger = j_data.get("ledger", [])
    if not isinstance(ledger, list):
        ledger = []

    capital_krw = float(j_data.get("capital_krw", 10000000))
    capital_usd = float(j_data.get("capital_usd", round(capital_krw / KRW_PER_USD, 2)))
    cum_pnl_usd = round(
        sum(float(x.get("pnl_usd", 0) or 0) for x in ledger if str(x.get("status", "")).upper() == "CLOSED"),
        2,
    )

    ticker_meta = abs_data.get("ticker_meta", {})
    selected_4 = (abs_data.get("selected") or [])[:4]
    week_key = current_monday_str(now_kst)

    ws = get_gsheet_worksheet()
    sheet_rows = []
    tg_events = []

    # 1. 기존 OPEN 포지션 일 1회 SL / TP / 금요일 마감 점검
    # [2026-12-10] 관리 실행은 화~토 07:30 KST이고 직전 미국장 일봉을 본다.
    # 금요일 미국장 일봉은 토요일 07:30 KST 실행에서 확인되므로 주간 종료 판정은 토요일(5)에 한다.
    # (예전에는 금요일 KST 실행 = 목요일 일봉에서 청산해 금요일 장을 확인하지 못했다.)
    is_week_end = (weekday_kst == 5)
    for pos in ledger:
        if str(pos.get("status", "")).upper() != "OPEN":
            continue

        sym = str(pos.get("ticker", "")).upper()
        side = str(pos.get("side", "LONG")).upper()
        entry = float(pos.get("entry", 0))
        sl = float(pos.get("sl", 0))
        tp = float(pos.get("tp", 0))
        yf_sym = (ticker_meta.get(sym) or {}).get("yf_symbol") or YF_SYMBOL_MAP.get(sym, sym)

        ohlc = fetch_daily_ohlc(sym, yf_sym=yf_sym)
        if not ohlc:
            continue

        hi = ohlc["high"]
        lo = ohlc["low"]
        cl = ohlc["close"]
        pos["current"] = cl

        hit_type = None
        exit_px = None

        if side == "LONG":
            if lo <= sl:
                hit_type = "손절(SL)"
                exit_px = sl
            elif hi >= tp:
                hit_type = "익절(TP)"
                exit_px = tp
        else:
            if hi >= sl:
                hit_type = "손절(SL)"
                exit_px = sl
            elif lo <= tp:
                hit_type = "익절(TP)"
                exit_px = tp

        # 금요일 장 마감까지 손절·익절에 닿지 않은 잔여 티커는 손절 처리 (작업지시서 v-4, 사용자 확인 2026-12-10)
        # 지난 주차 포지션이 실행 누락 등으로 남아 있어도 같은 방식으로 정리한다.
        stale_week = str(pos.get("week", "")) and str(pos.get("week", "")) < week_key
        if hit_type is None and (is_week_end or stale_week):
            hit_type = "손절(SL·금요일 종료)"
            exit_px = sl

        if hit_type is not None and exit_px is not None:
            pnl_u = calc_pnl_usd(side, entry, exit_px)
            pnl_k = int(round(pnl_u * KRW_PER_USD))
            cum_pnl_usd = round(cum_pnl_usd + pnl_u, 2)

            pos["status"] = "CLOSED"
            pos["current"] = round(exit_px, 4)
            pos["pnl_usd"] = pnl_u
            pos["pnl_krw"] = pnl_k
            pos["exit_reason"] = hit_type
            pos["closed_at"] = time_str

            sign = "+" if pnl_u >= 0 else ""
            tg_events.append(
                f"🔔 [{hit_type}] {sym} ({side})\n"
                f"• 진입: {entry} → 청산: {round(exit_px, 4)}\n"
                f"• 수익: {sign}${pnl_u:.2f} (누적 ${cum_pnl_usd:.2f})"
            )
            sheet_rows.append([
                time_str,
                sym,
                side,
                entry,
                round(exit_px, 4),
                hit_type,
                pnl_u,
                cum_pnl_usd,
                f"{pos.get('week', week_key)} 주간 청산",
            ])

    # 2. 이번 주(week_key) 미진입이면 선정 4개 티커 진입
    # [2026-12-17] 예전에는 "월요일(weekday_kst == 0)에만 진입"이었다. 월요일 실행이 밀리거나
    # 실패하면 그 주를 통째로 건너뛰는 문제가 있어(2026-12-14 주: 월요일 실행 누락)
    # "이번 주에 아직 진입 기록이 없고, 청산일 이전이면 진입"으로 바꿨다(사용자 승인 2026-12-17).
    #   - 진입 가능 요일: 월~목 KST. 금요일 KST 실행은 그 주 마지막 미국장에 새로 들어가는 것이라
    #     주간 스윙이 되지 않고(토 07:30 KST 실행에서 금요일 종료 청산), 주말도 제외한다.
    #   - 이번 주 진입 기록(OPEN/CLOSED)이 하나라도 있으면 다시 넣지 않는다.
    #   - 지난 주 포지션이 데이터 실패 등으로 OPEN으로 남아 있으면 이번 주 진입은 다음 실행으로 미룬다.
    week_entries = [x for x in ledger if str(x.get("week", "")) == week_key]
    leftover_open = [
        x
        for x in ledger
        if str(x.get("status", "")).upper() == "OPEN" and str(x.get("week", "")) != week_key
    ]
    entry_day_allowed = weekday_kst in (0, 1, 2, 3)
    session_open_now = us_session_is_open(now_kst)

    if entry_day_allowed and not week_entries and not leftover_open and selected_4:
        for item in selected_4:
            sym = str(item.get("ticker", "")).upper()
            side = str(item.get("bias", "LONG")).upper()
            score = float(item.get("score", 5.0))
            meta = ticker_meta.get(sym, {})
            yf_sym = meta.get("yf_symbol") or YF_SYMBOL_MAP.get(sym, sym)
            micro_name = meta.get("micro_symbol") or yf_sym

            ohlc = fetch_daily_ohlc(sym, yf_sym=yf_sym)
            if not ohlc:
                continue

            # 정상 경로(월요일 장 시작 직후 실행)는 그 세션 시가로 진입하고,
            # 실행이 밀려 미국장이 끝난 뒤에 진입하면 최신 종가를 진입가로 쓴다.
            if session_open_now and ohlc["open"] > 0:
                entry_px = ohlc["open"]
            else:
                entry_px = ohlc["close"]
            if side == "LONG":
                sl_px = round(entry_px * (1.0 - SL_PCT), 4)
                tp_px = round(entry_px * (1.0 + TP_PCT), 4)
                act_label = "매수(LONG)"
            else:
                sl_px = round(entry_px * (1.0 + SL_PCT), 4)
                tp_px = round(entry_px * (1.0 - TP_PCT), 4)
                act_label = "매도(SHORT)"

            new_entry = {
                "week": week_key,
                "ticker": sym,
                "name": micro_name,
                "side": side,
                "score": round(score, 2),
                "entry": round(entry_px, 4),
                "sl": sl_px,
                "tp": tp_px,
                "qty": 1,
                "status": "OPEN",
                "pnl_krw": 0,
                "pnl_usd": 0.0,
                "current": round(entry_px, 4),
                "is_new": True,
            }
            ledger.append(new_entry)

            tg_events.append(
                f"🚀 [신규진입] {sym} {act_label}\n"
                f"• 진입가: {round(entry_px, 4)} | SL: {sl_px} | TP: {tp_px}"
            )
            sheet_rows.append([
                time_str,
                sym,
                side,
                round(entry_px, 4),
                "",
                "진입(OPEN)",
                0,
                cum_pnl_usd,
                f"{week_key} 주간 진입 (SL {sl_px} / TP {tp_px})",
            ])
    elif week_entries:
        print(f"Already entered this week ({week_key}); no new entry.")
    elif leftover_open:
        print(
            "Leftover OPEN position(s) from a previous week: "
            + ", ".join(f"{x.get('ticker')}({x.get('week')})" for x in leftover_open)
            + "; deferring this week's entry."
        )
    else:
        print(f"No entry today (weekday_kst={weekday_kst}, week={week_key}); journal refreshed.")

    # 3. 누적 통계 재계산 및 저장
    closed_list = [x for x in ledger if str(x.get("status", "")).upper() == "CLOSED"]
    total_pnl_usd = round(sum(float(x.get("pnl_usd", 0) or 0) for x in closed_list), 2)
    total_pnl_krw = int(round(total_pnl_usd * KRW_PER_USD))
    win_count = sum(1 for x in closed_list if float(x.get("pnl_usd", 0) or 0) > 0)
    total_closed = len(closed_list)
    win_rate = round((win_count / total_closed) * 100, 1) if total_closed > 0 else 0.0
    weeks_set = {str(x.get("week", "")) for x in ledger if x.get("week")}

    dxy_obj = abs_data.get("dxy") or {}
    out_journal = {
        "date": today_str,
        "dxy": dxy_obj.get("price", j_data.get("dxy", 104.9)),
        "dxyDate": abs_data.get("date", today_str),
        "us10y": j_data.get("us10y", 4.96),
        "vix": j_data.get("vix", 19.03),
        "bias": abs_data.get("market_regime_code", "NEUTRAL_MARKET"),
        "capital_krw": int(capital_krw),
        "capital_usd": capital_usd,
        "balance_krw": int(capital_krw + total_pnl_krw),
        "balance_usd": round(capital_usd + total_pnl_usd, 2),
        "total_pnl_krw": total_pnl_krw,
        "total_pnl_usd": total_pnl_usd,
        "win_rate": win_rate,
        "win_count": win_count,
        "total_closed": total_closed,
        "total_weeks": max(len(weeks_set), 1),
        "total_entries": len(ledger),
        "max_tickers": 4,
        "ledger": ledger,
    }

    save_json("journal_data.json", out_journal)
    save_json("docs/journal_data.json", out_journal)

    if sheet_rows:
        append_sheet_rows(ws, sheet_rows)

    if tg_events:
        header = f"🌊 주간 스윙 가상매매 ({today_str})\n\n"
        send_telegram(header + "\n\n".join(tg_events))
    else:
        print("No entry/exit trigger today; journal_data.json refreshed.")


if __name__ == "__main__":
    main()
