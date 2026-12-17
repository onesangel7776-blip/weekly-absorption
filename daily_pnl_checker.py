#!/usr/bin/env python3
"""
V4 Daily Auto PnL - FINAL - BALANCE 기준
- 한 주에 같은 티커 한 번만 (week+ticker 중복 제거)
- 자본금별 한 주 개수: 10M=3, 20M=4, 30M=5, 60M=6 - balance 기준으로 자동 증가
- 월요일에만 새 진입, 화~금 추가 진입 없음
- 무제한 누적 (자르기 없음, 6개월 78개 이상 계속 누적)
- V4 페이지가 자본금 늘어난 걸 아는 방법: balance = capital + total_pnl
- GitHub Actions main 실행에서는 스크립트가 직접 안전 푸시(fetch/rebase/retry)까지 수행
"""
import json
import os
import subprocess
import sys
import time
from collections import defaultdict

JOURNAL_PATHS = ["docs/journal_data.json", "journal_data.json"]
JOURNAL_FILES = ["docs/journal_data.json", "journal_data.json"]

MAX_PUSH_ATTEMPTS = 3

def parse_num(v,d=0):
    if v is None or v=="": return d
    if isinstance(v,(int,float)): return v
    if isinstance(v,str):
        s=v.replace(",","").replace("원","").replace("$","").replace(" ","").replace("+","").replace("KRW","").replace("USD","")
        try: return float(s) if "." in s else int(s)
        except: return d
    return d

WEEKLY_TICKERS = 4  # [2026-12-09] 주간 선정은 자본과 무관하게 4개 고정

def get_max_tickers(c):
    # 예전 자본 기준(10M=3, 20M=4 …)은 4번째 주간 거래를 잘라내므로 사용하지 않는다.
    return WEEKLY_TICKERS

def recompute_and_save():
    """journal_data.json을 읽어 PnL을 재계산하고 docs/ 와 루트 양쪽에 저장한다.

    푸시 충돌로 reset --hard 된 뒤에도 다시 실행할 수 있도록 함수로 분리했다.
    """
    journal_path = None
    for p in JOURNAL_PATHS:
        try:
            with open(p,"r",encoding="utf-8") as f:
                json.load(f)
            journal_path = p
            break
        except:
            continue
    if not journal_path:
        journal_path = "docs/journal_data.json"

    with open(journal_path,"r",encoding="utf-8") as f:
        data=json.load(f)

    ledger=data.get("ledger",[])
    print(f"Before: {len(ledger)} entries from {journal_path}")

    seen={}
    for e in ledger:
        week=str(e.get("week","")).strip()
        ticker=str(e.get("ticker","")).strip().upper()
        if not week or not ticker: continue
        key=f"{week}_{ticker}"
        seen[key]=e

    by_week=defaultdict(list)
    for e in seen.values():
        by_week[e.get("week","")].append(e)

    capital_krw=parse_num(data.get("capital_krw",10000000),10000000)
    capital_usd=parse_num(data.get("capital_usd",7407.41),7407.41)

    # Balance 기준으로 max_tickers 결정 - V4 페이지가 자본금 늘어난 걸 아는 방법
    temp_all=[]
    for week in sorted(by_week.keys()):
        temp_all.extend(by_week[week])
    temp_closed=[x for x in temp_all if str(x.get("status","")).upper()=="CLOSED"]
    temp_pnl_krw=sum(parse_num(x.get("pnl_krw",0),0) for x in temp_closed)
    temp_balance_krw=capital_krw+temp_pnl_krw
    max_per_week=get_max_tickers(temp_balance_krw)
    print(f"Balance {temp_balance_krw} -> max per week {max_per_week} (capital {capital_krw} + pnl {temp_pnl_krw})")

    final_entries=[]
    for week in sorted(by_week.keys()):
        entries=by_week[week]
        entries_sorted=sorted(entries, key=lambda x: parse_num(x.get("score",0),0), reverse=True)
        if len(entries_sorted)>max_per_week:
            print(f"Week {week}: {len(entries_sorted)} -> {max_per_week} (trim by score)")
            entries_sorted=entries_sorted[:max_per_week]
        final_entries.extend(entries_sorted)

    sorted_entries=sorted(final_entries, key=lambda x: (x.get("week",""), x.get("ticker","")))
    if len(sorted_entries)>2000:
        sorted_entries=sorted_entries[-2000:]

    print(f"After dedup: {len(sorted_entries)} entries, {len(by_week)} weeks, max per week {max_per_week}")

    closed=[x for x in sorted_entries if str(x.get("status","")).upper()=="CLOSED"]
    total_pnl_krw=sum(parse_num(x.get("pnl_krw",0),0) for x in closed)
    total_pnl_usd=sum(parse_num(x.get("pnl_usd",0),0) for x in closed)
    win_count=sum(1 for x in closed if parse_num(x.get("pnl_krw",0),0)>0)
    total_closed=len(closed)
    win_rate=round(win_count/total_closed*100,1) if total_closed else 0

    data["capital_krw"]=capital_krw
    data["capital_usd"]=capital_usd
    data["balance_krw"]=capital_krw+total_pnl_krw
    data["balance_usd"]=round(capital_usd+total_pnl_usd,2)
    data["total_pnl_krw"]=total_pnl_krw
    data["total_pnl_usd"]=round(total_pnl_usd,2)
    data["win_rate"]=win_rate
    data["win_count"]=win_count
    data["total_closed"]=total_closed
    data["total_weeks"]=len(by_week)
    data["total_entries"]=len(sorted_entries)
    data["max_tickers"]=max_per_week
    data["ledger"]=sorted_entries

    if len(sorted_entries)<3:
        print(f"ABORT too small {len(sorted_entries)}")
        exit(1)

    for out_path in JOURNAL_FILES:
        try:
            with open(out_path,"w",encoding="utf-8") as f:
                json.dump(data,f,ensure_ascii=False,indent=2)
            print(f"Saved {out_path}: {len(sorted_entries)} entries")
        except Exception as e:
            print(f"Skip {out_path}: {e}")

    print(f"FINAL: {len(sorted_entries)} entries, {len(by_week)} weeks, {max_per_week}/week, pnl {total_pnl_krw}, balance {data['balance_krw']}")
    return {"entries": len(sorted_entries), "weeks": len(by_week), "max_per_week": max_per_week,
            "pnl_krw": total_pnl_krw, "balance_krw": data["balance_krw"]}


# ---------------------------------------------------------------------------
# 안전 푸시: GitHub Actions 의 main 브랜치 실행에서만 동작한다.
# 여러 워크플로/크론이 동시에 journal_data.json 을 밀어 non-fast-forward 로
# 실패하던 문제를, fetch → pull --rebase → push 재시도로 흡수한다.
# 로컬 실행(GITHUB_ACTIONS != "true")에서는 git 명령을 전혀 실행하지 않는다.
# ---------------------------------------------------------------------------

class GitError(RuntimeError):
    pass

def _git(args, allow_fail=False):
    cmd = ["git"] + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except Exception as e:
        msg = f"{' '.join(cmd)} 실행 실패: {e}"
        if allow_fail:
            print(f"[safe-push] {msg}")
            return False
        raise GitError(msg)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if out:
        print(f"[safe-push] $ {' '.join(cmd)}\n{out}")
    else:
        print(f"[safe-push] $ {' '.join(cmd)}")
    if r.returncode != 0:
        if allow_fail:
            return False
        raise GitError(f"{' '.join(cmd)} (exit {r.returncode}): {out}")
    return True


def is_ci_main_run():
    return (os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("GITHUB_REF") == "refs/heads/main")


def commit_journal(msg):
    """journal 두 파일에 변경이 있으면 커밋한다. 커밋했으면 True."""
    _git(["add", "--"] + JOURNAL_FILES, allow_fail=True)
    r = subprocess.run(["git", "diff", "--cached", "--quiet"] + ["--"] + JOURNAL_FILES,
                       capture_output=True, text=True)
    if r.returncode == 0:
        print("[safe-push] journal 변경 없음 - 커밋 생략")
        return False
    _git(["commit", "-m", msg])
    return True


def safe_push_main(max_attempts=MAX_PUSH_ATTEMPTS):
    """main 브랜치 실행에서 journal 변경을 커밋하고 origin/main 으로 안전하게 푸시한다."""
    if not is_ci_main_run():
        print("[safe-push] 로컬 실행 - git 커밋/푸시 생략")
        return True

    _git(["config", "user.name", "v4-bot"])
    _git(["config", "user.email", "v4-bot@users.noreply.github.com"])

    stamp = time.strftime("%Y-%m-%dT%H:%M", time.gmtime())
    msg = f"V4 auto PnL {stamp} FULL AUTO - preserve all weeks"
    if not commit_journal(msg):
        print("[safe-push] 푸시할 변경 없음 - no-op 통과")
        return True

    sleep_s = float(os.environ.get("SAFE_PUSH_SLEEP", "5"))

    for attempt in range(1, max_attempts + 1):
        try:
            _git(["fetch", "origin", "main"])
            _git(["pull", "--rebase", "--autostash", "origin", "main"])
            _git(["push", "origin", "HEAD:main"])
            print(f"[safe-push] origin/main 푸시 성공 (시도 {attempt}/{max_attempts})")
            if _git(["fetch", "origin", "main"], allow_fail=True):
                local = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
                remote = subprocess.run(["git", "rev-parse", "origin/main"], capture_output=True, text=True).stdout.strip()
                if local and local == remote:
                    print(f"[safe-push] 확인: origin/main == {local}")
                else:
                    print(f"[safe-push] 경고: origin/main({remote}) 이 HEAD({local}) 와 다름 - 이후 실행에서 재계산됨")
            return True
        except GitError as e:
            print(f"[safe-push] 시도 {attempt}/{max_attempts} 실패: {e}")
            _git(["rebase", "--abort"], allow_fail=True)
            _git(["reset", "--hard", "origin/main"], allow_fail=True)
            print("[safe-push] reset 완료 - PnL 재계산/저장 재실행")
            recompute_and_save()
            commit_journal(msg)
            if attempt < max_attempts:
                print(f"[safe-push] {sleep_s:g}초 후 재시도")
                time.sleep(sleep_s)

    print(f"[safe-push] {max_attempts}회 모두 실패 - exit 1")
    sys.exit(1)


if __name__ == "__main__":
    recompute_and_save()
    safe_push_main()
