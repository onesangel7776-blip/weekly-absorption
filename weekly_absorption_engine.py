"""
weekly_absorption_engine.py — 주간 21티커 점수·선정 엔진 (V5.0)

[2026-12-09] weekly_absorption.yml 안의 인라인 Python을 이 파일로 옮기고 다시 작성.
- 티커 목록·심볼·선물·COT 대응은 tickers_21.json 하나만 기준으로 한다.
- 방향(LONG/SHORT)은 지난주 값을 이어받지 않고 매주 지표로 새로 정한다.
- 모든 지표는 "상승 우위 점수"(0~10, 5=중립)로 먼저 계산한다.
  가중 합계가 5 이상이면 LONG, 미만이면 SHORT. 점수(score)는 그 방향의 강도.
- 주간 선정 4개 고정. 단타는 선정 4개 중 선물이 있는 티커만 (빈자리 채우지 않음).

지표 (6개 기준 = 설계도):
  COT 보고서    : CFTC 공개 API, 비상업(투기) 순포지션의 3년 COT 지수
  ETF 세력      : 20일 Chaikin Money Flow (가격·거래량 기반 자금 유입 근사)
  델타          : 퀀타워 값 우선 → BTC/ETH 바이낸스 실제 델타 → 나머지 일봉 근사 델타(최근 5일)
  뉴스          : news_hybrid.get_news_score (Finnhub → GDELT)
  엘파·일목·하모닉: 일봉 기반 (엘리엇=고점·저점 구조, 일목=구름/전환선, 하모닉=피보 되돌림 근접)
  천장/바닥     : 1년 고저 범위 안의 위치 (바닥 근처일수록 상승 우위)

로컬 실행: python weekly_absorption_engine.py   (키가 없으면 해당 소스만 중립 처리)
"""

import importlib.util
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
NOW_KST = datetime.now(KST)
TODAY = NOW_KST.strftime("%Y-%m-%d")

VERSION = "V5.0 TICKERS21 + REAL COT + HYBRID DELTA"

# 6개 기준 가중치 (합계 1.0). 엘파·일목·하모닉은 평균을 하나의 "tech" 기준으로 쓴다.
WEIGHTS = {
    "cot": 0.20,
    "etf_flow": 0.15,
    "delta": 0.20,
    "news": 0.10,
    "tech": 0.20,
    "floor_ceiling": 0.15,
}
TECH_KEYS = ("ichimoku", "elliott", "harmonic")
BREAKDOWN_KEYS = ("cot", "floor_ceiling", "news", "etf_flow", "delta", "ichimoku", "elliott", "harmonic")

CFTC_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"  # Legacy Futures Only
BINANCE_KLINES = "https://api.binance.com/api/v3/klines"


# ---------------------------------------------------------------- 공통

def clamp(x, lo=0.0, hi=10.0):
    return max(lo, min(hi, x))


def r2(x):
    return None if x is None else round(float(x), 2)


def load_json(path, default):
    p = ROOT / path
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, obj):
    p = ROOT / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


_HIST = {}


def history(sym, period="1y"):
    """yfinance 일봉 (심볼별 1회만 조회). 실패하면 None."""
    key = (sym, period)
    if key in _HIST:
        return _HIST[key]
    df = None
    try:
        import yfinance as yf
        df = yf.Ticker(sym).history(period=period, interval="1d", auto_adjust=False)
        if df is not None:
            df = df.dropna(subset=["Close"])
            if df.empty:
                df = None
    except Exception as e:
        print(f"[yfinance] {sym} 실패: {e}")
        df = None
    _HIST[key] = df
    return df


def has_volume(df, rows=20):
    return df is not None and len(df) >= rows and float(df["Volume"].tail(rows).sum()) > 0


# ---------------------------------------------------------------- 매크로 (DXY·나스닥)

# DXY 공식 산식 (ICE): 50.14348112 × EURUSD^-0.576 × USDJPY^0.136 × GBPUSD^-0.119
#                       × USDCAD^0.091 × USDSEK^0.042 × USDCHF^0.036
DXY_FORMULA = (("EURUSD=X", -0.576), ("JPY=X", 0.136), ("GBPUSD=X", -0.119),
               ("CAD=X", 0.091), ("SEK=X", 0.042), ("CHF=X", 0.036))


def dxy_from_fx():
    """6개 통화 환율로 DXY를 직접 계산 (최근 2일)."""
    closes = []
    for sym, _ in DXY_FORMULA:
        df = history(sym, "1mo")
        if df is None or len(df) < 2:
            return None
        closes.append([float(df["Close"].iloc[-2]), float(df["Close"].iloc[-1])])
    vals = []
    for i in range(2):
        v = 50.14348112
        for (_, w), c in zip(DXY_FORMULA, closes):
            v *= c[i] ** w
        vals.append(v)
    return vals[0], vals[1]


def fetch_dxy(symbol):
    """DXY 현물 조회 → 실패하면 6개 통화 환율로 계산.
    FRED DTWEXBGS(광의 달러지수, 약 120대)는 DXY(약 100대)와 다른 지수라서
    국면 기준값(101.5 / 106)에 쓰면 항상 '하락장'으로 잘못 나온다. 대체값으로 쓰지 않는다."""
    for attempt in range(2):
        _HIST.pop((symbol, "1mo"), None)
        df = history(symbol, "1mo")
        if df is not None and len(df) >= 2:
            last_px, prev_px = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
            chg = round((last_px - prev_px) / prev_px * 100, 2) if prev_px else 0.0
            return round(last_px, 2), chg, f"yfinance ({symbol})"
        time.sleep(3)
    fx = dxy_from_fx()
    if fx:
        prev_px, last_px = fx
        return round(last_px, 2), round((last_px - prev_px) / prev_px * 100, 2), "환율 6종 계산 (DXY 산식)"
    return None, 0.0, "unavailable"


def fetch_nasdaq():
    for sym in ("^IXIC", "NQ=F"):
        df = history(sym, "1mo")
        if df is not None and len(df) >= 2:
            last_px, prev_px = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
            chg = round((last_px - prev_px) / prev_px * 100, 2) if prev_px else 0.0
            return {"price": round(last_px, 2), "change_pct": chg, "source": f"yfinance ({sym})"}
    return {"price": None, "change_pct": None, "source": None}


def classify_regime(dxy_price, dxy_chg_pct):
    if dxy_price is None:
        return "중립장", "NEUTRAL_MARKET"
    if dxy_chg_pct <= -0.50 or dxy_price <= 101.50:
        return "상승장", "LONG_MARKET"
    if dxy_chg_pct >= 0.50 or dxy_price >= 106.00:
        return "하락장", "SHORT_MARKET"
    return "중립장", "NEUTRAL_MARKET"


# ---------------------------------------------------------------- COT

def fetch_cot_history(codes):
    """CFTC 공개 API에서 최근 3년치 비상업 순포지션을 한 번에 받는다. {code: [(date, net), ...]}"""
    out = {c: [] for c in codes}
    if not codes:
        return out
    since = (datetime.utcnow() - timedelta(days=3 * 365 + 14)).strftime("%Y-%m-%dT00:00:00")
    params = {
        "$select": "cftc_contract_market_code,report_date_as_yyyy_mm_dd,"
                   "noncomm_positions_long_all,noncomm_positions_short_all",
        "$where": "cftc_contract_market_code in(" + ",".join(f"'{c}'" for c in codes) + ")"
                  f" AND report_date_as_yyyy_mm_dd >= '{since}'",
        "$order": "report_date_as_yyyy_mm_dd ASC",
        "$limit": 10000,
    }
    try:
        rows = requests.get(CFTC_URL, params=params, timeout=40).json()
        for r in rows:
            code = r.get("cftc_contract_market_code")
            if code not in out:
                continue
            net = float(r.get("noncomm_positions_long_all", 0)) - float(r.get("noncomm_positions_short_all", 0))
            out[code].append((r["report_date_as_yyyy_mm_dd"][:10], net))
    except Exception as e:
        print(f"[COT] CFTC 조회 실패: {e}")
    return out


def score_cot(t, cot_hist):
    cot = t.get("cot") or {}
    code = cot.get("code")
    if not code:
        return 5.0, {"source": "COT 보고서 없음 (중립 5.0)"}
    rows = cot_hist.get(code) or []
    if len(rows) < 26:
        return 5.0, {"source": f"CFTC {code} 데이터 부족 (중립)", "weeks": len(rows)}
    nets = [n for _, n in rows[-156:]]
    lo, hi = min(nets), max(nets)
    idx = 5.0 if hi == lo else (nets[-1] - lo) / (hi - lo) * 10.0
    if cot.get("inverse"):
        idx = 10.0 - idx
    return r2(clamp(idx)), {
        "source": f"CFTC {code} {cot.get('name', '')}",
        "report_date": rows[-1][0],
        "noncomm_net": int(nets[-1]),
        "cot_index_3y": r2(idx),
    }


# ---------------------------------------------------------------- 델타 / ETF 세력

def clv_volume_ratio(df, rows):
    """종가 위치(CLV) × 거래량의 합 / 거래량 합 → -1(매도 우위) ~ +1(매수 우위)."""
    part = df.tail(rows)
    num, den = 0.0, 0.0
    for _, b in part.iterrows():
        h, l, c, v = float(b["High"]), float(b["Low"]), float(b["Close"]), float(b["Volume"])
        if h <= l or v <= 0:
            continue
        clv = ((c - l) - (h - c)) / (h - l)
        num += clv * v
        den += v
    return (num / den) if den > 0 else None


def quantower_value(t, deltas):
    for key in (t["ticker"], (t.get("futures") or {}).get("symbol")):
        if key and key in deltas:
            try:
                v = float(deltas[key])
                if v != 0 and not math.isnan(v):
                    return v
            except (TypeError, ValueError):
                pass
    return None


def binance_delta_ratio(symbol, days=5):
    try:
        k = requests.get(BINANCE_KLINES, params={"symbol": symbol, "interval": "1d", "limit": days + 1},
                         timeout=15).json()
        k = k[:-1]  # 진행 중인 오늘 봉 제외
        vol = sum(float(x[5]) for x in k)
        taker_buy = sum(float(x[9]) for x in k)
        return (2 * taker_buy - vol) / vol if vol > 0 else None
    except Exception as e:
        print(f"[Binance] {symbol} 실패: {e}")
        return None


def score_delta(t, deltas):
    d = t.get("delta") or {}
    q = quantower_value(t, deltas)
    if q is not None:
        adj = clamp(q / 10000.0, -1.0, 1.0)
        return r2(clamp(5.0 + adj * 5.0)), {"source": "Quantower (data/weekly_delta.json)", "raw": q}
    if d.get("source") == "binance":
        ratio = binance_delta_ratio(d["symbol"])
        if ratio is not None:
            return r2(clamp(5.0 + ratio * 25.0)), {"source": f"Binance {d['symbol']} 실제 델타 5일", "raw": round(ratio, 4)}
        return 5.0, {"source": f"Binance {d['symbol']} 실패 (중립)"}
    sym = d.get("symbol") or t["yf_symbol"]
    df = history(sym)
    if not has_volume(df, 5):
        return 5.0, {"source": f"{sym} 거래량 없음 (중립)"}
    ratio = clv_volume_ratio(df, 5)
    if ratio is None:
        return 5.0, {"source": f"{sym} 계산 불가 (중립)"}
    score = clamp(5.0 + ratio * 10.0)
    if d.get("inverse"):
        score = 10.0 - score
    return r2(score), {"source": f"yfinance {sym} 근사 델타 5일", "raw": round(ratio, 4)}


def score_etf_flow(t):
    sym = t["yf_symbol"]
    inverse = False
    df = history(sym)
    if not has_volume(df, 20):
        sym = (t.get("delta") or {}).get("symbol") or sym
        inverse = bool((t.get("delta") or {}).get("inverse"))
        df = history(sym)
    if not has_volume(df, 20):
        return 5.0, {"source": f"{sym} 거래량 없음 (중립)"}
    cmf = clv_volume_ratio(df, 20)
    if cmf is None:
        return 5.0, {"source": f"{sym} 계산 불가 (중립)"}
    score = clamp(5.0 + cmf * 12.5)
    if inverse:
        score = 10.0 - score
    return r2(score), {"source": f"yfinance {sym} CMF 20일", "raw": round(cmf, 4)}


# ---------------------------------------------------------------- 천장/바닥 · 엘파·일목·하모닉

def score_floor_ceiling(t):
    df = history(t["yf_symbol"])
    if df is None or len(df) < 60:
        return 5.0, {"source": "데이터 부족 (중립)"}
    part = df.tail(252)
    hi, lo = float(part["High"].max()), float(part["Low"].min())
    c = float(part["Close"].iloc[-1])
    if hi <= lo:
        return 5.0, {"source": "범위 없음 (중립)"}
    pos = (c - lo) / (hi - lo)
    return r2(clamp(10.0 * (1.0 - pos))), {
        "source": f"yfinance {t['yf_symbol']} 1년 범위 위치",
        "range_pos_pct": round(pos * 100, 1),
    }


def score_tech(t):
    """엘리엇·일목·하모닉 (+ 단타용 일봉 추세). 모두 상승 우위 점수."""
    df = history(t["yf_symbol"])
    empty = {k: None for k in TECH_KEYS + ("daily_trend",)}
    if df is None or len(df) < 60:
        return empty
    highs = [float(x) for x in df["High"]]
    lows = [float(x) for x in df["Low"]]
    closes = [float(x) for x in df["Close"]]
    c = closes[-1]

    tenkan = (max(highs[-9:]) + min(lows[-9:])) / 2
    kijun = (max(highs[-26:]) + min(lows[-26:])) / 2
    senkou_a = (tenkan + kijun) / 2
    senkou_b = (max(highs[-52:]) + min(lows[-52:])) / 2
    ichi = 5.0
    ichi += 1.8 if c > max(senkou_a, senkou_b) else (-1.8 if c < min(senkou_a, senkou_b) else 0)
    ichi += 1.2 if tenkan > kijun else (-1.2 if tenkan < kijun else 0)

    rh, rl = max(highs[-20:]), min(lows[-20:])
    ph, pl = max(highs[-40:-20]), min(lows[-40:-20])
    elli = 5.0
    if rh > ph and rl > pl:
        elli += 2.0
    elif rh < ph and rl < pl:
        elli -= 2.0

    # 하모닉: 최근 20일 범위에서 피보나치 되돌림(0.382~0.786) 근접도. 방향은 엘리엇 구조를 따른다.
    pos = (c - rl) / max(rh - rl, 1e-9)
    near = max(0.0, 0.15 - min(abs(pos - f) for f in (0.382, 0.5, 0.618, 0.786))) / 0.15
    direction = 1 if elli > 5 else (-1 if elli < 5 else 0)
    harm = 5.0 + direction * near * 4.0

    ma_now = sum(closes[-20:]) / 20
    ma_prev = sum(closes[-25:-5]) / 20
    trend = 5.0
    trend += 1.5 if c > ma_now else (-1.5 if c < ma_now else 0)
    trend += 1.5 if ma_now > ma_prev else (-1.5 if ma_now < ma_prev else 0)

    return {"ichimoku": r2(clamp(ichi)), "elliott": r2(clamp(elli)),
            "harmonic": r2(clamp(harm)), "daily_trend": r2(clamp(trend))}


# ---------------------------------------------------------------- 뉴스

def load_news_fn():
    p = ROOT / "news_hybrid.py"
    if p.exists():
        try:
            spec = importlib.util.spec_from_file_location("news_hybrid_mod", str(p))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "get_news_score"):
                return mod.get_news_score
        except Exception as e:
            print(f"[뉴스] news_hybrid.py 로드 실패: {e}")
    return lambda ticker, micro="", finnhub_key=None: {"source": "fallback_neutral", "score": 5.0, "buzz": 0}


# ---------------------------------------------------------------- 선정 · 단타

def select_by_regime(regime_code, scored, n):
    longs = [x for x in scored if x["bias"] == "LONG"]
    shorts = [x for x in scored if x["bias"] == "SHORT"]
    if regime_code in ("LONG_MARKET", "SHORT_MARKET"):
        first = longs if regime_code == "LONG_MARKET" else shorts
        picked = first[:n]
        for item in scored:
            if len(picked) >= n:
                break
            if item not in picked:
                picked.append(item)
        return picked
    picked, li, si = [], 0, 0
    while len(picked) < n and (li < len(longs) or si < len(shorts)):
        if (len(picked) % 2 == 0 and li < len(longs)) or si >= len(shorts):
            picked.append(longs[li]); li += 1
        else:
            picked.append(shorts[si]); si += 1
    return picked[:n]


def scalp_snapshot(t, bias, daily_trend):
    """선정 티커 중 단타 대상의 선물 1분봉 요약 (V5 단타 엔진이 다시 계산할 기초값)."""
    fut = t["futures"]
    sym = fut["data_symbol"]
    empty_bd = {"delta_cvd": None, "volume_flow": None, "short_structure": None, "daily_trend": daily_trend}
    empty_tfs = {"tf_1m": None, "tf_2m": None, "tf_3m": None}
    try:
        import yfinance as yf
        df = yf.Ticker(sym).history(period="1d", interval="1m")
        if df is None or len(df) < 4:
            return empty_bd, empty_tfs
        df = df.iloc[:-1]

        def tf(rule):
            a = df.resample(rule).agg({"Open": "first", "High": "max", "Low": "min",
                                       "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])
            if len(a) < 2:
                return None
            last, prev = a.iloc[-1], a.iloc[-2]
            return {"bar_time": str(a.index[-1]), "open": round(float(last["Open"]), 6),
                    "high": round(float(last["High"]), 6), "low": round(float(last["Low"]), 6),
                    "close": round(float(last["Close"]), 6), "prev_close": round(float(prev["Close"]), 6),
                    "volume": float(last["Volume"]), "bars_count": int(len(a))}

        tfs = {"tf_1m": tf("1min"), "tf_2m": tf("2min"), "tf_3m": tf("3min")}
        vols = [float(x) for x in df["Volume"].fillna(0)]
        avg = sum(vols[-15:]) / max(len(vols[-15:]), 1)
        vol_score = r2(clamp(5.0 + (vols[-1] / avg - 1.0) * 3.0, 1.0, 9.5)) if avg > 0 else None
        rh, rl = float(df["High"].tail(15).max()), float(df["Low"].tail(15).min())
        pos = (float(df["Close"].iloc[-1]) - rl) / max(rh - rl, 1e-9)
        struct = clamp(pos * 10.0)
        if fut.get("inverse"):
            struct = 10.0 - struct
        if bias == "SHORT":
            struct = 10.0 - struct
        cvd_ratio = clv_volume_ratio(df, 60)
        cvd = None if cvd_ratio is None else clamp(5.0 + cvd_ratio * 10.0)
        if cvd is not None and fut.get("inverse"):
            cvd = 10.0 - cvd
        if cvd is not None and bias == "SHORT":
            cvd = 10.0 - cvd
        return {"delta_cvd": r2(cvd), "volume_flow": vol_score, "short_structure": r2(struct),
                "daily_trend": daily_trend}, tfs
    except Exception as e:
        print(f"[단타] {sym} 1분봉 실패: {e}")
        return empty_bd, empty_tfs


# ---------------------------------------------------------------- 텔레그램

def send_telegram(text):
    token = os.getenv("TG_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TG_CHAT_ID", "").strip()
    thread_id = os.getenv("TG_THREAD_ID", "").strip()
    if not token or not chat_id:
        print("[텔레그램] 토큰/채팅 ID 없음 → 전송 생략")
        return
    payload = {"chat_id": chat_id, "text": text}
    if thread_id:
        payload["message_thread_id"] = int(thread_id)
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=15)
        print(f"[텔레그램] 전송 결과 {r.status_code}")
    except Exception as e:
        # 전송 실패가 absorption.json 커밋을 막지 않도록 예외를 삼킨다
        print(f"[텔레그램] 전송 실패: {e}")


# ---------------------------------------------------------------- 메인

def main():
    cfg = load_json("tickers_21.json", None)
    if not cfg or not cfg.get("tickers"):
        raise SystemExit("tickers_21.json 없음 또는 비어 있음")
    tickers = cfg["tickers"]
    pick_n = int(cfg.get("rules", {}).get("weekly_pick_count", 4))
    ref = cfg.get("reference", {})

    delta_file = load_json("data/weekly_delta.json", {})
    deltas = delta_file.get("deltas", {}) if isinstance(delta_file, dict) else {}

    dxy_price, dxy_chg, dxy_src = fetch_dxy(ref.get("yf_symbol", "DX-Y.NYB"))
    nasdaq = fetch_nasdaq()
    regime_ko, regime_code = classify_regime(dxy_price, dxy_chg)
    print(f"DXY {dxy_price} ({dxy_chg:+.2f}%) → {regime_ko}")

    cot_hist = fetch_cot_history(sorted({t["cot"]["code"] for t in tickers if (t.get("cot") or {}).get("code")}))
    get_news = load_news_fn()
    finnhub_key = (os.getenv("FINNHUB_API_KEY") or os.getenv("FINNHUB_KEY") or "").strip()

    scored, meta = [], {}
    for t in tickers:
        sym = t["ticker"]
        cot_s, cot_d = score_cot(t, cot_hist)
        delta_s, delta_d = score_delta(t, deltas)
        flow_s, flow_d = score_etf_flow(t)
        fc_s, fc_d = score_floor_ceiling(t)
        tech = score_tech(t)
        news = get_news(sym, micro=(t["futures"].get("symbol") or ""), finnhub_key=finnhub_key) or {}
        news_s = r2(clamp(float(news.get("score", 5.0))))
        if finnhub_key:
            time.sleep(1.0)  # Finnhub 무료 한도 60회/분

        bull = {"cot": cot_s, "floor_ceiling": fc_s, "news": news_s, "etf_flow": flow_s, "delta": delta_s,
                "ichimoku": tech["ichimoku"], "elliott": tech["elliott"], "harmonic": tech["harmonic"]}
        tech_vals = [tech[k] for k in TECH_KEYS if tech[k] is not None]
        parts = {"cot": cot_s, "etf_flow": flow_s, "delta": delta_s, "news": news_s, "floor_ceiling": fc_s,
                 "tech": (sum(tech_vals) / len(tech_vals)) if tech_vals else None}
        wsum = sum(WEIGHTS[k] for k, v in parts.items() if v is not None)
        composite = sum(WEIGHTS[k] * v for k, v in parts.items() if v is not None) / wsum if wsum else 5.0
        composite = round(composite, 2)

        bias = "LONG" if composite >= 5.0 else "SHORT"
        score = composite if bias == "LONG" else round(10.0 - composite, 2)
        # 표시용 breakdown은 "선택된 방향을 얼마나 지지하는지" (SHORT면 10 - 상승 우위)
        aligned = {k: (None if v is None else (v if bias == "LONG" else r2(10.0 - v))) for k, v in bull.items()}
        d_trend = tech["daily_trend"]
        d_trend_aligned = None if d_trend is None else (d_trend if bias == "LONG" else r2(10.0 - d_trend))

        sources = {
            "dxy": dxy_src, "nasdaq": nasdaq.get("source"),
            "cot": cot_d.get("source"), "floor_ceiling": fc_d.get("source"),
            "news": news.get("source", "fallback_neutral"), "etf_flow": flow_d.get("source"),
            "delta": delta_d.get("source"),
            "ichimoku": f"yfinance {t['yf_symbol']} 1d" if tech["ichimoku"] is not None else None,
            "elliott": f"yfinance {t['yf_symbol']} 1d" if tech["elliott"] is not None else None,
            "harmonic": f"yfinance {t['yf_symbol']} 1d" if tech["harmonic"] is not None else None,
            "daily_trend": f"yfinance {t['yf_symbol']} 1d" if d_trend is not None else None,
        }
        scalp_bd = {"delta_cvd": None, "volume_flow": None, "short_structure": None, "daily_trend": d_trend_aligned}
        fut = t["futures"]
        meta[sym] = {
            "name_ko": t.get("name_ko"), "group": t.get("group"),
            "yf_symbol": t["yf_symbol"],
            "micro_symbol": fut.get("symbol") or "NO_MICRO",
            "has_micro": bool(fut.get("scalp_eligible")),
            "scalp_eligible": bool(fut.get("scalp_eligible")),
            "scalp_reason": fut.get("reason"),
            "confidence_pct": int(round(score * 10)),
            "raw_score": composite,
            "breakdown": aligned,
            "breakdown_bullish": bull,
            "scalp_breakdown": scalp_bd,
            "news_buzz": news.get("buzz", 0),
            "delta_raw": delta_d.get("raw"),
            "cot_detail": cot_d,
            "floor_ceiling_detail": fc_d,
            "etf_flow_detail": flow_d,
            "sources": sources,
        }
        scored.append({"ticker": sym, "name_ko": t.get("name_ko"), "score": score, "bias": bias,
                       "breakdown": aligned, "scalp_breakdown": scalp_bd, "sources": sources})
        print(f"  {sym:7s} {bias:5s} {score:5.2f} (상승우위 {composite:5.2f}) COT {cot_s} 델타 {delta_s} "
              f"ETF {flow_s} 천바 {fc_s} 뉴스 {news_s} tech {parts['tech'] and round(parts['tech'], 2)}")

    scored.sort(key=lambda x: x["score"], reverse=True)
    selected = select_by_regime(regime_code, scored, pick_n)

    # 단타: 선정 4개 중 선물 있는 티커만, 빈자리 채우지 않음
    by_cfg = {t["ticker"]: t for t in tickers}
    scalp_sim, scalp_targets, scalp_skipped = {}, [], []
    for item in selected:
        t = by_cfg[item["ticker"]]
        if not t["futures"].get("scalp_eligible"):
            scalp_skipped.append({"ticker": item["ticker"], "reason": t["futures"].get("reason", "선물 없음")})
            continue
        bd, tfs = scalp_snapshot(t, item["bias"], item["scalp_breakdown"]["daily_trend"])
        item["scalp_breakdown"] = bd
        meta[item["ticker"]]["scalp_breakdown"] = bd
        meta[item["ticker"]]["scalp_123m"] = tfs
        scalp_targets.append({"ticker": item["ticker"], "bias": item["bias"],
                              "futures": t["futures"]["symbol"], "data_symbol": t["futures"]["data_symbol"]})
        scalp_sim[item["ticker"]] = {"futures": t["futures"]["symbol"], "yf_symbol": t["futures"]["data_symbol"],
                                     **tfs, "scalp_breakdown": bd}

    result = {
        "date": TODAY,
        "updated_at_kst": NOW_KST.isoformat(),
        "delta_week_date": delta_file.get("week_date", "-") if isinstance(delta_file, dict) else "-",
        "market_regime": regime_ko,
        "market_regime_code": regime_code,
        "reference": {"ticker": ref.get("ticker", "DXY"), "role": ref.get("role")},
        "dxy": {"price": dxy_price, "change_pct": dxy_chg, "source": dxy_src},
        "nasdaq": nasdaq,
        "max_tickers": pick_n,
        "weights": WEIGHTS,
        "selected": selected,
        "all_scored": scored,
        "bottom": [x for x in scored if x["bias"] == "LONG"],
        "top": [x for x in scored if x["bias"] == "SHORT"],
        "ticker_meta": meta,
        "scalp_targets": scalp_targets,
        "scalp_skipped": scalp_skipped,
        "scalp_123m": scalp_sim,
        "engine": "weekly_absorption_engine.py",
        "version": VERSION,
    }
    save_json("absorption.json", result)
    save_json("docs/absorption.json", result)
    save_json("data/scalp_123m_sim.json", {
        "date": TODAY, "updated_at_kst": NOW_KST.isoformat(),
        "selected_tickers": [x["ticker"] for x in selected],
        "scalp_targets": scalp_targets, "scalp_skipped": scalp_skipped, "data": scalp_sim,
    })
    print(f"[저장] absorption.json · 선정 {[x['ticker'] for x in selected]} · 단타 {[x['ticker'] for x in scalp_targets]}")

    # 텔레그램 (4. 주간 롱숏 점수표)
    sel_lines = []
    for s in selected:
        bd = s["breakdown"]
        sel_lines.append(
            f"• {s['ticker']} [{s['bias']}] {s['score']:.2f} "
            f"(COT {bd['cot']:.1f} / 천바 {bd['floor_ceiling']:.1f} / 뉴스 {bd['news']:.1f} / "
            f"ETF {bd['etf_flow']:.1f} / 델타 {bd['delta']:.1f})")
    top_lines = [f"{i + 1}. {x['ticker']} [{x['bias']}] {x['score']:.2f}" for i, x in enumerate(scored[:10])]
    scalp_line = ", ".join(f"{x['ticker']}→{x['futures']}" for x in scalp_targets) or "없음"
    skip_line = ", ".join(x["ticker"] for x in scalp_skipped) or "없음"
    dxy_txt = f"{dxy_price:.2f} ({dxy_chg:+.2f}%)" if dxy_price is not None else "조회 실패"
    text = (
        f"📊 주간 롱숏 점수표 ({TODAY})\n"
        f"- 시장 상황: {regime_ko}\n"
        f"- DXY: {dxy_txt} [{dxy_src}]\n"
        f"- 델타 기준일: {result['delta_week_date']}\n\n"
        f"⭐ 주간 선정 4종목 (스윙)\n" + ("\n".join(sel_lines) or "- 없음") +
        f"\n\n⚡ 단타 대상 (선물): {scalp_line}\n"
        f"   단타 제외 (선물 없음): {skip_line}\n\n"
        f"🏆 상위 10개\n" + "\n".join(top_lines) +
        "\n\nhttps://onesangel7776-blip.github.io/weekly-absorption/"
    )
    send_telegram(text)


if __name__ == "__main__":
    main()
