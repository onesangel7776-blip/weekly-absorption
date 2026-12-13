"""
v5_replay_sim.py - V5 단타 가상매매 (장 마감 후 1분봉 재생 시뮬레이션)

- 대상: 주간 선정 4종목 중 선물이 있는 티커만 (absorption.json의 scalp_targets, 하위 순위로 채우지 않음)
- 방향: 주간 선정 방향만 매매 (USDJPY→M6J처럼 역방향 선물은 반대로)
- 분봉: 1분 / 2분 / 3분 각각 별도의 50K 가상 프랍 계좌 (4종목 × 3분봉 = 최대 12슬롯)
- 진입 로직: 바이낸스봇(V3-7) 이평+일목 로직
    MA2>MA4>MA8>MA16>MA32 + 종가 구름 위 + 전환선>기준선 + 선행스팬A>B (2봉 연속 확인)
    + 거래량 > 20봉 평균×0.9 + CVD > CVD 20봉 평균 (선물은 체결 매수량이 없어 CLV×거래량으로 근사)
    + 델타 과열(최근 8봉 중 6봉 이상 한쪽 쏠림)이면 추격 진입 차단
- 청산: 손절 -0.6% / 1차 익절 +0.8%(절반) → 나머지는 본전 손절, 전환선·기준선 역전 또는 구름 이탈 시 청산
- 프랍 규칙: 유로봇(H_G-2Bot-M6E) 실제 설정값 (PROP 딕셔너리)
- 매일 장 마감 후 GitHub Actions에서 실행. 이미 기록된 세션은 다시 계산하지 않는다 (원장 누적).

로컬 테스트:
  python v5_replay_sim.py --targets SPY:LONG,GLD:SHORT --since 2026-12-01 --no-send --out-dir <임시폴더>
"""

import argparse
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

try:
    from zoneinfo import ZoneInfo
    KST = ZoneInfo("Asia/Seoul")
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    KST = timezone(timedelta(hours=9))
    ET = timezone(timedelta(hours=-5))

VERSION = "V5.1 REPLAY (MA+ICHIMOKU, EURO PROP)"
CAPITAL_USD = 50000.0
USD_KRW = 1350
TF_LIST = ["1m", "2m", "3m"]
TF_MIN = {"1m": 1, "2m": 2, "3m": 3}
FAMILY = {"1m": "FATHER", "2m": "SON", "3m": "DAUGHTER"}

# 유로봇(H_G-2Bot-M6E-V1.0) 실제 프랍 설정값 [2026-12-09 사용자 결정]
PROP = {
    "daily_loss": 650,            # 일일 최대 손실 → 그날 신규 진입 중단 + 보유 정리
    "daily_profit": 800,          # 일일 최대 이익 (MFFU Consistency) → 그날 중단 + 정리
    "max_loss": 1800,             # 전체 최대 손실 (하드컷, 시작 원금 기준)
    "trailing_dd": 2000,          # MFFU Trailing DD (최고 잔고 기준, 잠금선 = 원금+100)
    "lock_buffer": 100,
    "consecutive_losses": 3,      # 3연패 → 그날 신규 진입 중단 (쿨다운 480분)
    "judas_minutes": 45,          # 장 오픈 전후 45분 신규 진입 차단
    "session_opens_et": ["19:00", "02:00", "09:30"],   # 아시아 / 유럽 / 미국 오픈 (EST)
    "news_block_minutes": 15,     # 고영향 뉴스 전후 15분 차단 + 보유 정리
    "pre_close_minutes": 60,      # 세션 종료(17:00 ET) 60분 전 선제 청산
    "session": "18:00-17:00 ET (CME Globex), 주말 차단",
    "eod": "16:00 ET (마감 60분 전 전량 청산)",
    "no_reentry_cooldown_sec": 120,   # 같은 티커 청산 후 2분 재진입 금지 (바이낸스봇 COOLDOWN)
    "source": "H_G-2Bot-M6E-V1.0 InputParameter 기본값",
}
# 바이낸스봇(V3-7) 진입·청산 폭: 10배 레버리지 ROI -6% / +8% = 가격 -0.6% / +0.8%
STOP_PCT = 0.006
TP1_PCT = 0.008
QTY = 2                    # 마이크로 2계약: 1차 익절에서 1계약, 나머지 1계약은 추세 청산
COST_PER_CONTRACT = 1.24   # 왕복 수수료 추정 (마이크로 선물, 계약당 USD)
VOL_MULT = 0.9
OVERHEAT_WINDOW, OVERHEAT_RATIO, OVERHEAT_MIN = 8, 0.20, 6

SPREADSHEET_ID = os.getenv("V5_SPREADSHEET_ID", "1ygZcJ_lErMppBO-14KaqVl4v2O_Kl8N7vGeirZOmoWY")
SHEET_NAMES = ["5_MA_Scalp_Sim"]   # 구글 시트 5번 탭 (대소문자는 구분하지 않고 찾음)
SHEET_HEADER = ["세션일", "주차", "분봉", "티커", "선물", "방향", "진입시각(ET)", "진입가", "수량",
                "청산시각(ET)", "최종청산가", "청산사유", "손익USD", "계좌잔고USD"]
PAGE_URL = "https://onesangel7776-blip.github.io/weekly-absorption/v5-ma-delta/"


# ---------------------------------------------------------------- 공통

def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def r2(x):
    return None if x is None else round(float(x), 2)


def round_tick(price, tick):
    return round(round(price / tick) * tick, 10)


def hhmm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


# ---------------------------------------------------------------- 대상

def load_targets(args, tickers_cfg):
    """absorption.json의 scalp_targets → 선물 방향까지 확정한 대상 목록."""
    meta = {t["ticker"]: t for t in tickers_cfg["tickers"]}
    absorption = load_json("absorption.json", {})
    selection_date = str(absorption.get("date", ""))[:10]
    if args.targets:
        raw = []
        for part in args.targets.split(","):
            tk, bias = part.split(":")
            raw.append({"ticker": tk.strip().upper(), "bias": bias.strip().upper()})
        selection_date = args.since or selection_date
    else:
        raw = absorption.get("scalp_targets") or []
    targets = []
    for x in raw:
        t = meta.get(x["ticker"])
        if not t or not t.get("futures", {}).get("scalp_eligible"):
            print(f"[대상] {x['ticker']}: 단타 대상 아님 → 제외")
            continue
        fut = t["futures"]
        side = x["bias"]
        if fut.get("inverse"):
            side = "SHORT" if side == "LONG" else "LONG"
        targets.append({
            "ticker": x["ticker"], "bias": x["bias"], "side": side,
            "futures": fut["symbol"], "data_symbol": fut["data_symbol"],
            "tick_size": float(fut["tick_size"]), "tick_value": float(fut["tick_value"]),
            "inverse": bool(fut.get("inverse")),
        })
    skipped = absorption.get("scalp_skipped") or []
    return targets, skipped, selection_date, absorption


# ---------------------------------------------------------------- 데이터

def fetch_1m(symbol):
    import yfinance as yf
    for attempt in range(3):
        try:
            df = yf.Ticker(symbol).history(period="7d", interval="1m")
            if df is not None and len(df) > 100:
                df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
                df.index = df.index.tz_convert(ET)
                return df
        except Exception as e:
            print(f"[데이터] {symbol} 실패 {attempt + 1}/3: {e}")
        time.sleep(3)
    return None


def resample(df, tf):
    if tf == "1m":
        return df.copy()
    rule = f"{TF_MIN[tf]}min"
    a = df.resample(rule, label="left", closed="left").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
    return a.dropna(subset=["Close"])


def add_signals(df):
    """바이낸스봇 calc_signals와 같은 조건을 봉마다 계산."""
    d = df.copy()
    h, l, c, v = d["High"], d["Low"], d["Close"], d["Volume"]
    d["tenkan"] = (h.rolling(9).max() + l.rolling(9).min()) / 2
    d["kijun"] = (h.rolling(26).max() + l.rolling(26).min()) / 2
    d["fsa"] = (d["tenkan"] + d["kijun"]) / 2
    d["fsb"] = (h.rolling(52).max() + l.rolling(52).min()) / 2
    d["sa"] = d["fsa"].shift(26)
    d["sb"] = d["fsb"].shift(26)
    d["cloud_top"] = d[["sa", "sb"]].max(axis=1)
    d["cloud_bot"] = d[["sa", "sb"]].min(axis=1)
    for n in (2, 4, 8, 16, 32):
        d[f"ma{n}"] = c.rolling(n).mean()
    rng = (h - l).where((h - l) > 0)
    d["clv"] = (((c - l) - (h - c)) / rng).fillna(0.0)
    d["cvd"] = (d["clv"] * v).cumsum()
    d["cvd_ma"] = d["cvd"].rolling(20).mean()
    d["vol_ma20"] = v.rolling(20).mean()

    l_ma = (d.ma2 > d.ma4) & (d.ma4 > d.ma8) & (d.ma8 > d.ma16) & (d.ma16 > d.ma32)
    s_ma = (d.ma2 < d.ma4) & (d.ma4 < d.ma8) & (d.ma8 < d.ma16) & (d.ma16 < d.ma32)
    l_ichi = (c > d.cloud_top) & (d.tenkan > d.kijun) & (d.fsa > d.fsb)
    s_ichi = (c < d.cloud_bot) & (d.tenkan < d.kijun) & (d.fsa < d.fsb)
    l_base, s_base = (l_ma & l_ichi), (s_ma & s_ichi)
    vol_ok = v > d.vol_ma20 * VOL_MULT
    d["long_sig"] = l_base & l_base.shift(1, fill_value=False) & vol_ok & (d.cvd > d.cvd_ma)
    d["short_sig"] = s_base & s_base.shift(1, fill_value=False) & vol_ok & (d.cvd < d.cvd_ma)
    d["long_hot"] = (d.clv > OVERHEAT_RATIO).astype(int).rolling(OVERHEAT_WINDOW).sum() >= OVERHEAT_MIN
    d["short_hot"] = (d.clv < -OVERHEAT_RATIO).astype(int).rolling(OVERHEAT_WINDOW).sum() >= OVERHEAT_MIN
    return d


# ---------------------------------------------------------------- 뉴스

NEWS_CACHE = "data/news_calendar_week.json"


def load_news():
    """ForexFactory 이번 주 고영향 일정 (유로봇과 같은 소스).
    요청 제한(429) 등으로 실패하면 지난번 저장본을 쓰고, 그것도 없으면 None → 차단 없이 기록만."""
    raw = None
    for attempt in range(2):
        try:
            r = requests.get("https://nfs.faireconomy.media/ff_calendar_thisweek.json", timeout=15,
                             headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                raw = r.json()
                save_json(NEWS_CACHE, {"fetched_at_utc": datetime.now(timezone.utc).isoformat(), "events": raw})
                break
            print(f"[뉴스] 응답 {r.status_code} ({attempt + 1}/2)")
        except Exception as e:
            print(f"[뉴스] 요청 실패 ({attempt + 1}/2): {e}")
        time.sleep(20)
    if raw is None:
        cached = load_json(NEWS_CACHE, {})
        raw = cached.get("events")
        if raw:
            print(f"[뉴스] 저장본 사용 ({cached.get('fetched_at_utc')})")
    if not raw:
        print("[뉴스] 일정 없음 → 뉴스 차단 없이 진행")
        return None
    try:
        events = []
        for e in raw:
            if "high" not in str(e.get("impact", "")).lower():
                continue
            try:
                t = datetime.fromisoformat(str(e["date"]))
            except Exception:
                continue
            events.append({"time": t.astimezone(ET), "cur": str(e.get("country", "")).upper(),
                           "title": e.get("title", "")})
        return events
    except Exception as e:
        print(f"[뉴스] 일정 조회 실패 → 뉴스 차단 없이 진행: {e}")
        return None


def news_currencies(target):
    cur = {"USD"}
    if target["futures"] == "M6E":
        cur.add("EUR")
    if target["futures"] == "M6J":
        cur.add("JPY")
    return cur


# ---------------------------------------------------------------- 세션

def session_bounds(session_date):
    d = datetime.strptime(session_date, "%Y-%m-%d").replace(tzinfo=ET)
    start = (d - timedelta(days=1)).replace(hour=18, minute=0)
    end = d.replace(hour=17, minute=0)
    preclose = end - timedelta(minutes=PROP["pre_close_minutes"])
    return start, end, preclose


def sessions_to_replay(selection_date, done_dates, data_start, now_et):
    out = []
    day = max(datetime.strptime(selection_date, "%Y-%m-%d").date() + timedelta(days=1),
              (data_start + timedelta(days=1)).date())
    while day <= now_et.date():
        sd = day.strftime("%Y-%m-%d")
        if day.weekday() < 5 and sd not in done_dates:
            start, end, _ = session_bounds(sd)
            if end <= now_et - timedelta(minutes=5) and start >= data_start - timedelta(minutes=1):
                out.append(sd)
        day += timedelta(days=1)
    return out


def in_judas(t):
    tod = t.hour * 60 + t.minute
    for s in PROP["session_opens_et"]:
        o = hhmm(s)
        diff = min((tod - o) % 1440, (o - tod) % 1440)
        if diff <= PROP["judas_minutes"]:
            return True
    return False


def in_news(t, target, news):
    if not news:
        return False
    curs = news_currencies(target)
    w = timedelta(minutes=PROP["news_block_minutes"])
    return any(e["cur"] in curs and e["time"] - w <= t <= e["time"] + w for e in news)


# ---------------------------------------------------------------- 계좌 시뮬레이션

def new_account():
    return {"balance": CAPITAL_USD, "hwm": CAPITAL_USD, "total_pnl": 0.0, "wins": 0, "losses": 0,
            "trades": 0, "blown": False, "blown_reason": "", "blown_date": "", "resets": 0, "reset_log": []}


def loss_line(acc):
    return max(CAPITAL_USD - PROP["max_loss"],
               min(acc["hwm"] - PROP["trailing_dd"], CAPITAL_USD + PROP["lock_buffer"]))


def simulate_session(session_date, week_of, tf, targets, frames, acc, news):
    """한 분봉 계좌의 하루 세션을 봉 단위로 재생. 거래 목록과 그날 요약을 돌려준다."""
    start, end, preclose = session_bounds(session_date)
    step = timedelta(minutes=TF_MIN[tf])
    trades, notes = [], []
    day = {"pnl": 0.0, "trades": 0, "wins": 0, "losses": 0, "consec": 0, "halt": ""}
    if acc["blown"]:
        # 실제 프랍처럼 탈락하면 새 평가계좌로 다시 시작 (6개월 데이터 수집을 멈추지 않기 위해)
        # 승패·누적손익은 그대로 이어서 집계하고, 탈락 횟수와 기록을 남긴다.
        acc["resets"] = acc.get("resets", 0) + 1
        acc.setdefault("reset_log", []).append({"date": acc["blown_date"], "reason": acc["blown_reason"],
                                                "balance": r2(acc["balance"])})
        acc.update({"balance": CAPITAL_USD, "hwm": CAPITAL_USD, "blown": False,
                    "blown_reason": "", "blown_date": ""})
        notes.append(f"이전 탈락 → 새 50K 계좌로 재시작 ({acc['resets']}회째)")

    pos = {}          # ticker → 보유 포지션
    pending = {}      # ticker → 다음 봉 시가 진입 예약
    cooldown = {}     # ticker → 재진입 가능 시각
    bars = {}
    for t in targets:
        d = frames.get((t["ticker"], tf))
        if d is not None:
            bars[t["ticker"]] = d[(d.index >= start) & (d.index < end)]
    times = sorted({ts for b in bars.values() for ts in b.index})
    if not times:
        return trades, {**day, "halt": "휴장 또는 데이터 없음"}

    def realize(p, qty, price, ts, reason):
        sign = 1 if p["side"] == "LONG" else -1
        gross = (price - p["entry"]) / p["tick_size"] * p["tick_value"] * qty * sign
        cost = COST_PER_CONTRACT * qty
        pnl = gross - cost
        p["exits"].append({"time": ts.strftime("%Y-%m-%d %H:%M"), "price": round(price, 8),
                           "qty": qty, "reason": reason, "pnl_usd": r2(pnl)})
        p["qty_left"] -= qty
        p["pnl"] += pnl
        p["cost"] += cost
        acc["balance"] += pnl
        acc["total_pnl"] += pnl
        acc["hwm"] = max(acc["hwm"], acc["balance"])
        day["pnl"] += pnl

    def close_trade(tk, p):
        win = p["pnl"] > 0
        acc["trades"] += 1
        day["trades"] += 1
        if win:
            acc["wins"] += 1
            day["wins"] += 1
            day["consec"] = 0
        else:
            acc["losses"] += 1
            day["losses"] += 1
            day["consec"] += 1
        last = p["exits"][-1]
        trades.append({
            "id": f"{session_date}-{tf}-{tk}-{len(trades) + 1}",
            "date": session_date, "session_date": session_date, "week_of": week_of,
            "ticker": tk, "futures": p["futures"], "data_symbol": p["data_symbol"],
            "tf": tf, "family": FAMILY[tf], "side": p["side"],
            "entry_time": p["entry_time"], "entry": round(p["entry"], 8), "qty": QTY,
            "sl": round(p["sl0"], 8), "tp1": round(p["tp1"], 8),
            "exits": p["exits"], "exit_time": last["time"], "exit_price": last["price"],
            "exit_reason": last["reason"], "status": "CLOSED",
            "pnl": r2(p["pnl"]), "pnl_usd": r2(p["pnl"]), "pnl_krw": int(round(p["pnl"] * USD_KRW)),
            "cost_usd": r2(p["cost"]), "balance_after": r2(acc["balance"]),
        })
        cooldown[tk] = datetime.strptime(last["time"], "%Y-%m-%d %H:%M").replace(tzinfo=ET) \
            + timedelta(seconds=PROP["no_reentry_cooldown_sec"])
        del pos[tk]

    def flatten_all(ts, price_of, reason):
        for tk in list(pos.keys()):
            p = pos[tk]
            realize(p, p["qty_left"], price_of(tk), ts, reason)
            close_trade(tk, p)

    def check_limits(ts, bar_close):
        if acc["balance"] <= loss_line(acc) and not acc["blown"]:
            acc["blown"] = True
            acc["blown_reason"] = f"최대손실/트레일링 DD 도달 (잔고 ${acc['balance']:,.2f})"
            acc["blown_date"] = session_date
            flatten_all(ts, bar_close, "계좌 탈락 강제청산")
            day["halt"] = "계좌 탈락"
        elif not day["halt"] and day["pnl"] <= -PROP["daily_loss"]:
            day["halt"] = f"일일손실 ${PROP['daily_loss']} 도달"
            flatten_all(ts, bar_close, "일일손실 정리")
        elif not day["halt"] and day["pnl"] >= PROP["daily_profit"]:
            day["halt"] = f"일일수익 상한 ${PROP['daily_profit']} 도달"
            flatten_all(ts, bar_close, "일일수익 상한 정리")
        elif not day["halt"] and day["consec"] >= PROP["consecutive_losses"]:
            day["halt"] = f"{PROP['consecutive_losses']}연패 쿨다운"

    tmap = {t["ticker"]: t for t in targets}
    for ts in times:
        close_ts = ts + step
        row_of = {tk: b.loc[ts] for tk, b in bars.items() if ts in b.index}

        def last_close(tk):
            r = row_of.get(tk)
            if r is not None:
                return float(r["Close"])
            prev = bars[tk][bars[tk].index <= ts]
            return float(prev["Close"].iloc[-1]) if len(prev) else pos[tk]["entry"]

        # 1) 마감 60분 전 / 뉴스 하드플랫: 봉 시가에 정리
        if ts >= preclose and pos:
            flatten_all(ts, lambda tk: float(row_of[tk]["Open"]) if tk in row_of else last_close(tk), "마감 60분 전 시간청산")
        for tk in list(pos.keys()):
            if tk in row_of and in_news(ts, tmap[tk], news):
                p = pos[tk]
                realize(p, p["qty_left"], float(row_of[tk]["Open"]), ts, "뉴스 하드플랫")
                close_trade(tk, p)

        for tk, row in row_of.items():
            t = tmap[tk]
            o, h, l, c = (float(row[k]) for k in ("Open", "High", "Low", "Close"))
            # 2) 예약된 진입을 이 봉 시가에 체결
            if tk in pending and tk not in pos:
                pending.pop(tk)
                if not day["halt"] and not acc["blown"] and ts < preclose and not in_judas(ts) \
                        and not in_news(ts, t, news):
                    sign = 1 if t["side"] == "LONG" else -1
                    entry = o
                    pos[tk] = {
                        "side": t["side"], "futures": t["futures"], "data_symbol": t["data_symbol"],
                        "tick_size": t["tick_size"], "tick_value": t["tick_value"],
                        "entry": entry, "entry_time": ts.strftime("%Y-%m-%d %H:%M"),
                        "sl": round_tick(entry * (1 - sign * STOP_PCT), t["tick_size"]),
                        "tp1": round_tick(entry * (1 + sign * TP1_PCT), t["tick_size"]),
                        "qty_left": QTY, "tp1_hit": False, "exits": [], "pnl": 0.0, "cost": 0.0,
                    }
                    pos[tk]["sl0"] = pos[tk]["sl"]
            # 3) 보유 포지션 관리
            if tk in pos:
                p = pos[tk]
                is_long = p["side"] == "LONG"
                hit_sl = (l <= p["sl"]) if is_long else (h >= p["sl"])
                hit_tp = (h >= p["tp1"]) if is_long else (l <= p["tp1"])
                if not p["tp1_hit"]:
                    if hit_sl:   # 같은 봉에 손절·익절이 다 닿으면 보수적으로 손절 우선
                        realize(p, p["qty_left"], p["sl"], close_ts, "손절(SL)")
                        close_trade(tk, p)
                    elif hit_tp:
                        realize(p, 1, p["tp1"], close_ts, "1차 익절(TP1)")
                        p["tp1_hit"] = True
                        p["sl"] = p["entry"]      # 나머지는 본전 손절로 이동
                else:
                    tk_flip = (row["tenkan"] < row["kijun"]) if is_long else (row["tenkan"] > row["kijun"])
                    cloud_exit = (c < row["cloud_bot"]) if is_long else (c > row["cloud_top"])
                    if hit_sl:
                        realize(p, p["qty_left"], p["sl"], close_ts, "본전 청산(BE)")
                        close_trade(tk, p)
                    elif tk_flip:
                        realize(p, p["qty_left"], c, close_ts, "2차 익절(전환선 이탈)")
                        close_trade(tk, p)
                    elif cloud_exit:
                        realize(p, p["qty_left"], c, close_ts, "3차 청산(구름 이탈)")
                        close_trade(tk, p)
            # 4) 이 봉 종가 기준 신호 → 다음 봉 시가 진입 예약
            if tk not in pos and tk not in pending and not day["halt"] and not acc["blown"]:
                sig = row["long_sig"] if t["side"] == "LONG" else row["short_sig"]
                hot = row["long_hot"] if t["side"] == "LONG" else row["short_hot"]
                cd = cooldown.get(tk)
                if bool(sig) and (cd is None or close_ts >= cd):
                    if bool(hot):
                        notes.append(f"{tk} {close_ts:%H:%M} 델타 과열 진입 차단")
                    else:
                        pending[tk] = close_ts
        # 5) 프랍 한도 점검
        if pos or day["pnl"] != 0:
            check_limits(close_ts, last_close)

    if pos:  # 데이터가 마감 전에 끝난 경우
        flatten_all(times[-1] + step, last_close, "세션 종료 청산")
    day["notes"] = notes[:20]
    day.pop("consec", None)
    return trades, day


# ---------------------------------------------------------------- 통계

def tf_stats(ledger):
    out = {}
    for tf in TF_LIST:
        rows = [x for x in ledger if x.get("tf") == tf]
        wins = sum(1 for x in rows if (x.get("pnl_usd") or 0) > 0)
        pnl = sum(x.get("pnl_usd") or 0 for x in rows)
        out[tf] = {"trades": len(rows), "wins": wins,
                   "win_rate": round(wins / len(rows) * 100, 1) if rows else None, "pnl_usd": r2(pnl)}
    return out


def best_tf(ledger):
    by = {}
    for x in ledger:
        tk, tf = x.get("ticker"), x.get("tf")
        if not tk or tf not in TF_LIST:
            continue
        s = by.setdefault(tk, {}).setdefault(tf, {"trades": 0, "wins": 0, "pnl_usd": 0.0})
        s["trades"] += 1
        s["wins"] += 1 if (x.get("pnl_usd") or 0) > 0 else 0
        s["pnl_usd"] += x.get("pnl_usd") or 0
    best = {}
    for tk, tfs in by.items():
        for s in tfs.values():
            s["win_rate"] = round(s["wins"] / s["trades"] * 100, 1) if s["trades"] else None
            s["pnl_usd"] = r2(s["pnl_usd"])
        pick = max(tfs.items(), key=lambda kv: (kv[1]["pnl_usd"], kv[1]["win_rate"] or 0))
        best[tk] = {"tf": pick[0], "win_rate": pick[1]["win_rate"], "pnl_usd": pick[1]["pnl_usd"],
                    "trades": pick[1]["trades"], "by_tf": tfs}
    return best


# ---------------------------------------------------------------- 알림 / 시트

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
        print(f"[텔레그램] 전송 결과 {r.status_code}")
    except Exception as e:
        print(f"[텔레그램] 전송 실패 (무시하고 계속): {e}")


def append_sheet(rows):
    sa_raw = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not sa_raw or not rows:
        print("[시트] 서비스 계정 없음 또는 기록할 거래 없음 → 생략")
        return
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        creds = Credentials.from_service_account_info(
            json.loads(sa_raw), scopes=["https://www.googleapis.com/auth/spreadsheets"])
        sh = gspread.authorize(creds).open_by_key(SPREADSHEET_ID)
        ws = next((w for w in sh.worksheets() if w.title.lower() in [n.lower() for n in SHEET_NAMES]), None)
        if ws is None:
            ws = sh.add_worksheet(title=SHEET_NAMES[0], rows=2000, cols=len(SHEET_HEADER))
            ws.append_row(SHEET_HEADER, value_input_option="USER_ENTERED")
        first = ws.row_values(1)
        if not first:   # 빈 탭이면 머리글부터 기록
            ws.append_row(SHEET_HEADER, value_input_option="USER_ENTERED")
        elif first != SHEET_HEADER:   # 예전 9칸 머리글 등 형식이 다르면 1행을 V5 14칸 머리글로 교체
            if ws.col_count < len(SHEET_HEADER):
                ws.resize(cols=len(SHEET_HEADER))
            ws.update(range_name="A1", values=[SHEET_HEADER], value_input_option="USER_ENTERED")
            print(f"[시트] {ws.title} 머리글을 V5 형식({len(SHEET_HEADER)}칸)으로 교체")
        ws.append_rows(rows, value_input_option="USER_ENTERED")
        print(f"[시트] {ws.title} 탭에 {len(rows)}행 추가")
    except Exception as e:
        print(f"[시트] 기록 실패 (무시하고 계속): {e}")


def side_ko(s):
    return "롱" if s == "LONG" else "숏"


def build_message(new_days, targets, journal):
    lines = []
    for d in new_days:
        lines.append(f"⚡ V5 단타 가상매매 결과 (세션 {d['session_date']})")
        tg = ", ".join(f"{t['ticker']}→{t['futures']} {side_ko(t['side'])}" for t in d["targets"]) or "없음"
        lines.append(f"대상: {tg}")
        for tf in TF_LIST:
            s = d["by_tf"].get(tf, {})
            acc = s.get("balance_after")
            lines.append(f"• {tf} 계좌: {'+' if s.get('pnl', 0) >= 0 else '-'}${abs(s.get('pnl', 0)):,.2f} "
                         f"({s.get('trades', 0)}전 {s.get('wins', 0)}승)"
                         + (f" 잔고 ${acc:,.2f}" if acc is not None else "")
                         + (f" · {s['halt']}" if s.get("halt") else ""))
        lines.append("")
    st = journal.get("tf_stats", {})
    rates = " / ".join(f"{tf} {st[tf]['win_rate']}%" if st.get(tf, {}).get("win_rate") is not None else f"{tf} -"
                       for tf in TF_LIST)
    lines.append(f"누적 분봉별 승률: {rates}")
    if journal.get("news_status"):
        lines.append(f"뉴스 필터: {journal['news_status']}")
    lines.append(PAGE_URL)
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets", help="테스트용 대상 (예: SPY:LONG,GLD:SHORT)")
    ap.add_argument("--since", help="테스트용 선정일 (이 날짜 다음 세션부터 재생)")
    ap.add_argument("--no-send", action="store_true", help="텔레그램/시트 전송 생략")
    ap.add_argument("--out-dir", default=".", help="출력 폴더 (기본: 저장소 루트)")
    args = ap.parse_args()

    now_kst = datetime.now(KST)
    now_et = datetime.now(ET)
    out = Path(args.out_dir)
    tickers_cfg = load_json("tickers_21.json", {"tickers": []})
    targets, skipped, selection_date, absorption = load_targets(args, tickers_cfg)
    week_of = selection_date

    jpath = out / "journal_data_v5.json"
    journal = load_json(jpath, {})
    if journal.get("version", "").startswith("V5.1") is False:
        journal = {}   # 예전 난수 시뮬레이션 원장은 archive/에 보관됨 → 새 원장 시작
    ledger = journal.get("ledger", [])
    days = journal.get("days", [])
    accounts = journal.get("accounts") or {tf: new_account() for tf in TF_LIST}
    done = {d["session_date"] for d in days}

    print(f"=== {VERSION} | KST {now_kst:%Y-%m-%d %H:%M} | 선정일 {selection_date} ===")
    print("대상: " + (", ".join(f"{t['ticker']}→{t['futures']}({t['side']})" for t in targets) or "없음 (선물 있는 티커 없음)"))

    new_days, sheet_rows, news_status = [], [], ""
    if targets and selection_date:
        frames, data_start = {}, None
        for t in targets:
            raw = fetch_1m(t["data_symbol"])
            if raw is None:
                print(f"[데이터] {t['data_symbol']} 1분봉 없음 → {t['ticker']} 제외")
                continue
            data_start = raw.index[0] if data_start is None else max(data_start, raw.index[0])
            for tf in TF_LIST:
                frames[(t["ticker"], tf)] = add_signals(resample(raw, tf))
        if data_start is not None:
            sessions = sessions_to_replay(selection_date, done, data_start, now_et)
            print(f"재생할 세션: {sessions or '없음'}")
            news = load_news() if sessions else None
            news_status = "ForexFactory 고영향 일정 적용" if news is not None else "일정 조회 실패 → 차단 없이 진행"
            live_targets = [t for t in targets if (t["ticker"], "1m") in frames]
            for sd in sessions:
                day_rec = {"session_date": sd, "week_of": week_of, "replayed_at_kst": now_kst.isoformat(),
                           "targets": [{k: t[k] for k in ("ticker", "bias", "side", "futures")} for t in live_targets],
                           "by_tf": {}}
                for tf in TF_LIST:
                    trades, summary = simulate_session(sd, week_of, tf, live_targets, frames, accounts[tf], news)
                    summary["pnl"] = r2(summary["pnl"])
                    summary["balance_after"] = r2(accounts[tf]["balance"])
                    day_rec["by_tf"][tf] = summary
                    ledger.extend(trades)
                    for x in trades:
                        sheet_rows.append([sd, week_of, tf, x["ticker"], x["futures"], side_ko(x["side"]),
                                           x["entry_time"], x["entry"], x["qty"], x["exit_time"], x["exit_price"],
                                           x["exit_reason"], x["pnl_usd"], x["balance_after"]])
                    print(f"  {sd} {tf}: {summary['trades']}건 손익 ${summary['pnl']} 잔고 ${summary['balance_after']}"
                          + (f" [{summary['halt']}]" if summary.get("halt") else ""))
                days.append(day_rec)
                new_days.append(day_rec)

    for acc in accounts.values():
        for k in ("balance", "hwm", "total_pnl"):
            acc[k] = r2(acc[k])
        acc["win_rate"] = round(acc["wins"] / acc["trades"] * 100, 1) if acc["trades"] else None
        acc["loss_line"] = r2(loss_line(acc))

    stats = tf_stats(ledger)
    best = best_tf(ledger)
    plan = [{"id": f"{t['ticker']}-{tf}", "ticker": t["ticker"], "futures": t["futures"], "tf": tf,
             "family": FAMILY[tf], "side": t["side"], "bias": t["bias"], "date": week_of,
             "best_tf_so_far": best.get(t["ticker"], {}).get("tf")} for t in targets for tf in TF_LIST]
    total_pnl = sum(a["total_pnl"] for a in accounts.values())

    journal = {
        "version": VERSION,
        "date": now_kst.strftime("%Y-%m-%d"),
        "updated_at_kst": now_kst.isoformat(),
        "week_of": week_of,
        "capital_usd": CAPITAL_USD, "capital_krw": int(CAPITAL_USD * USD_KRW),
        "accounts": accounts,
        "tf_stats": stats,
        "best_tf_per_ticker": best,
        "balance_usd": r2(sum(a["balance"] for a in accounts.values()) / len(TF_LIST)),
        "balance_note": "세 분봉 계좌(1m/2m/3m) 잔고 평균",
        "total_pnl_usd": r2(total_pnl), "total_pnl_krw": int(round(total_pnl * USD_KRW)),
        "max_tickers": 4, "max_slots": 12,
        "account_blown": any(a["blown"] for a in accounts.values()),
        "max_loss_usd": -PROP["max_loss"],
        "prop_locked": PROP,
        "rules": {"stop_pct": STOP_PCT, "tp1_pct": TP1_PCT, "qty": QTY, "cost_per_contract": COST_PER_CONTRACT,
                  "entry": "MA2>4>8>16>32 + 일목(구름·전환/기준·선행스팬) 2봉 확인 + 거래량 + CVD(CLV 근사), 델타 과열 차단",
                  "exit": "손절 -0.6% / 1차 익절 +0.8%(1계약) → 본전 손절, 전환선 역전·구름 이탈 청산"},
        "news_status": news_status or journal.get("news_status", ""),
        "targets": targets, "scalp_skipped": skipped,
        "slots": plan,
        "positions": [],
        "days": days,
        "ledger": ledger,
    }
    absorption_v5 = {
        "version": VERSION, "date": now_kst.strftime("%Y-%m-%d"), "date_kst": now_kst.isoformat(),
        "week_of": week_of, "source": "absorption.json scalp_targets (주간 선정 4종목 중 선물 있는 티커)",
        "max_tickers": 4, "tf_list": TF_LIST,
        "topN_distinct": [t["ticker"] for t in targets],
        "targets": targets, "scalp_skipped": skipped, "slots": plan,
        "prop_locked": PROP,
        "note": f"{len(targets)}종목 × 3분봉 = {len(plan)}슬롯 (선물 없는 티커는 단타 제외, 하위 순위로 채우지 않음)",
    }
    best_file = {"date": now_kst.strftime("%Y-%m-%d"), "week_of": week_of,
                 "topN_distinct": [t["ticker"] for t in targets], "best_tf_per_ticker": best, "tf_stats": stats}

    for base in [out, out / "docs", out / "docs" / "v5-ma-delta"]:
        save_json(base / "journal_data_v5.json", journal)
        save_json(base / "absorption_v5.json", absorption_v5)
        save_json(base / "best_tf_per_ticker.json", best_file)
    print(f"저장 완료: 원장 {len(ledger)}건, 세션 {len(days)}일, 새로 재생 {len(new_days)}일")

    if new_days and not args.no_send:
        send_telegram(build_message(new_days, targets, journal))
        append_sheet(sheet_rows)
    elif not new_days:
        print("새로 재생한 세션 없음 → 텔레그램/시트 생략")


if __name__ == "__main__":
    main()
