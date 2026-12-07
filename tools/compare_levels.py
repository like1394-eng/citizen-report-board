"""기존 단계(점수 방식)와 새 단계 기준(제보 1~4단계)을 비교한다.

    python tools/compare_levels.py               # 최근 1일 시험 운영 기록 요약 (서버가 남긴 level_shadow, 그때의 특보 반영)
    python tools/compare_levels.py --days 7
    python tools/compare_levels.py --replay      # 저장된 제보를 5분 간격으로 다시 계산 (특보 기록이 없어 특보 없이 계산)

요약 내용: 단계별로 머문 시간(지역×분), 새로 켜진 횟수, 두 기준이 다르게 판단한 사례.
"""
import argparse
import collections
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import load_config  # noqa: E402
from app.levels import LEVEL_NAMES, evaluate_regions  # noqa: E402
from app.scoring import LEVELS, score_regions  # noqa: E402

OLD = LEVELS                       # 기존 이름 (관심·주의·경계·심각)
NEW = LEVEL_NAMES                  # 새 이름 (제보 1~4단계)


def hm(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def summarize_log(db_path: str, days: float) -> None:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    now = time.time() * 1000
    rows = [dict(r) for r in con.execute("SELECT * FROM level_shadow WHERE at >= ? ORDER BY id", (now - days * 86400000,))]
    if not rows:
        print("시험 운영 기록이 아직 없습니다 (서버가 새 기준을 계산하기 시작한 뒤부터 쌓입니다).")
        return
    dur_old, dur_new = collections.Counter(), collections.Counter()
    up_old, up_new = collections.Counter(), collections.Counter()
    state: dict[str, tuple] = {}
    diffs = []
    for r in rows:
        prev = state.get(r["region"])
        if prev:
            mins = (r["at"] - prev[0]) / 60000
            dur_old[prev[1]] += mins
            dur_new[prev[2]] += mins
        if r["old_level"] > (prev[1] if prev else 0):
            up_old[r["old_level"]] += 1
        if r["new_level"] > (prev[2] if prev else 0):
            up_new[r["new_level"]] += 1
        if r["old_level"] != r["new_level"]:
            diffs.append(r)
        state[r["region"]] = (r["at"], r["old_level"], r["new_level"])
    for reg, (at, o, n) in state.items():                       # 아직 이어지는 상태는 지금까지로 계산
        dur_old[o] += (now - at) / 60000
        dur_new[n] += (now - at) / 60000
    print(f"기간: {hm(rows[0]['at'])} ~ 지금, 기록 {len(rows)}줄, 지역 {len(state)}곳")
    print("\n단계별로 머문 시간 (지역×분, 기준 미만 제외)")
    for k in (1, 2, 3, 4):
        print(f"  {OLD[k]:<4} {dur_old[k]:7.0f}분   |   {NEW[k]} {dur_new[k]:7.0f}분")
    print("\n새로 켜진(올라간) 횟수")
    for k in (1, 2, 3, 4):
        print(f"  {OLD[k]:<4} {up_old[k]:4d}회   |   {NEW[k]} {up_new[k]:4d}회")
    print(f"\n두 기준이 다르게 본 순간: {len(diffs)}번 (최근 20개)")
    for r in diffs[-20:]:
        print(f"  {hm(r['at'])} {r['region']:<10} 기존 {OLD[r['old_level']]:<6} 새 {NEW[r['new_level']]:<6} {r['family']} {r['reason']}")


def replay(cfg: dict, step_min: int = 5) -> None:
    con = sqlite3.connect(f"file:{cfg['database']}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    reps = []
    for r in con.execute("SELECT * FROM reports WHERE status='done' AND origin='collector' ORDER BY posted_at"):
        d = dict(r)
        d["analysis"] = json.loads(d["analysis"]) if d["analysis"] else None
        d["media"] = json.loads(d["media"] or "[]")
        reps.append(d)
    if not reps:
        print("저장된 제보가 없습니다.")
        return
    sc, lv = cfg["scoring"], cfg.get("levels", {})
    span = max(sc["window_min"], lv.get("high_window_min", 90)) * 60000
    t, t1 = reps[0]["posted_at"] + 3600000, reps[-1]["posted_at"]
    ticks_old, ticks_new = collections.Counter(), collections.Counter()
    ep_old, ep_new, diffs = 0, 0, []
    prev: dict[str, tuple[int, int]] = {}
    i0 = 0
    while t <= t1:
        while reps[i0]["posted_at"] < t - span:
            i0 += 1
        cur = [r for r in reps[i0:] if r["posted_at"] <= t]
        old = {s["name"]: s["level"] for s in score_regions([r for r in cur if r["posted_at"] >= t - sc["window_min"] * 60000], {}, sc, {}, t)}
        new = evaluate_regions(cur, {}, t, lv)
        for name in set(old) | set(new) | set(prev):
            o, n = old.get(name, 0), (new.get(name) or {}).get("level", 0)
            ticks_old[o] += 1
            ticks_new[n] += 1
            po, pn = prev.get(name, (0, 0))
            ep_old += o > po and o >= 1
            ep_new += n > pn and n >= 1
            if (o, n) != (po, pn) and o != n and (o or n):
                diffs.append((t, name, o, n, (new.get(name) or {}).get("reason", "")))
            prev[name] = (o, n)
        t += step_min * 60000
    print(f"다시 계산: {hm(reps[0]['posted_at'])} ~ {hm(t1)}, {step_min}분 간격 (특보 정보 없이)")
    print("\n단계별 '지역×5분' 횟수 (기준 미만 제외)")
    for k in (1, 2, 3, 4):
        print(f"  {OLD[k]:<4} {ticks_old[k]:6d}   |   {NEW[k]} {ticks_new[k]:6d}")
    print(f"\n새로 켜진 횟수: 기존 {ep_old}회 / 새 기준 {ep_new}회")
    print(f"두 기준이 다르게 본 순간: {len(diffs)}번 (최근 20개)")
    for t, name, o, n, why in diffs[-20:]:
        print(f"  {hm(t)} {name:<10} 기존 {OLD[o]:<6} 새 {NEW[n]:<6} {why}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=1)
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    c = load_config()
    replay(c) if a.replay else summarize_log(c["database"], a.days)
