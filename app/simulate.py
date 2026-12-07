"""모의 상황 재연 엔진: 가상 제보를 시간 순서로 넣어 기존 점수 기준과 새 기준(제보 1~4단계)을 같은 입력으로 계산한다.
tools/run_scenario.py(표·보고서)와 서버의 /demo(시연 화면)가 같이 쓴다. 운영 DB는 건드리지 않고 메모리에서만 계산한다."""
import sys

from .analyzer import rules
from .levels import LEVEL_MEANS, LEVEL_NAMES, apply_step_down, evaluate_region
from .scenarios import SCENARIOS, WARN
from .scoring import LEVELS, score_regions

T0 = 1_800_000_000_000          # 가상의 시작 시각
MIN = 60_000


def make_report(i: int, sc: dict, minute: int, who: str, text: str, opt: dict) -> dict:
    """글을 실제 규칙으로 판독해 제보를 만든다. ai=(유형,심각도,신뢰도) 는 AI 판독을, photo 는 사진 심각도(사진 확인)를 흉내 낸다."""
    a = rules.analyze({"text": text})
    if opt.get("ai"):
        typ, sev, conf = opt["ai"]
        a = {**a, "relevant": True, "disaster_type": typ, "severity": sev, "confidence": conf, "flags": [f for f in a["flags"] if f != "체감언급"]}
    media = []
    if opt.get("photo"):
        media = [{"kind": "image"}]
        a = {**a, "media_severity": int(opt["photo"]), "confidence": max(float(a.get("confidence") or 0), 0.85),   # 사진을 AI가 확신해 읽은 경우를 흉내 (신뢰도 0.8 미만 사진은 사람 확인 대상)
             "flags": [f for f in a.get("flags", []) if f != "사진·영상 미판독"]}
        if not a.get("relevant"):
            a = {**a, "relevant": True, "severity": max(a.get("severity", 0), 1)}
    return {"id": i, "region": sc["region"], "province": sc["province"], "status": "done", "posted_at": T0 + minute * MIN, "author": who,
            "media": media, "text": text, "analysis": a, "lat": None, "lon": None}


def official_at(sc: dict, minute: int) -> dict:
    cur = None
    for m, name in sc["official"]:
        if m <= minute:
            cur = name
    return {sc["region"]: WARN[cur]} if cur else {}


def sms_at(sc: dict, minute: int) -> list[dict]:
    return [{"at": T0 + m * MIN, "regions": sc["province"] + " " + sc["region"].split(" ", 1)[1], "kind": "기타", "text": t} for m, t in sc["sms"] if m <= minute]


def run(sc: dict, cfg: dict, tail: tuple = (30, 60, 90, 100, 130, 160, 190), every: int = 0) -> list[dict]:
    reps = [make_report(i + 1, sc, m, w, t, o) for i, (m, w, t, o) in enumerate(sc["steps"])]
    ev_minutes = sorted({m for m, *_ in sc["steps"]} | {m for m, _ in sc["official"]} | {m for m, _ in sc["sms"]})
    last = ev_minutes[-1]
    points = ev_minutes + [last + t for t in tail]
    if every:                                           # 시연 화면용: 일정 간격(분)마다 모두 계산한다 (사건이 없는 분도)
        points = sorted(set(range(0, last + max(tail) + 1, every)) | set(points))
    scoring, lv = cfg["scoring"], cfg.get("levels", {})
    rows, peaks = [], {}
    for m in points:
        now = T0 + m * MIN
        seen = [r for r in reps if r["posted_at"] <= now]
        off = official_at(sc, m)
        old = score_regions([r for r in seen if now - r["posted_at"] <= scoring["window_min"] * MIN], off, scoring, {}, now)
        o = old[0] if old else {"level": 0, "score": 0.0, "type": "-", "gate": ""}
        n = evaluate_region(sc["region"], sc["province"], seen, off, now, lv, sms_at(sc, m))
        one = {sc["region"]: n}
        apply_step_down(one, peaks, now, lv.get("step_down_min", 30))   # 서버와 같이: 3·4단계는 한꺼번에 사라지지 않고 한 단계씩
        n = one.get(sc["region"], n)
        posted = [r for r in reps if int(round((r["posted_at"] - T0) / MIN)) == m]
        notes = [f"제보 {r['author']}: {r['text']}" + (f" (사진 심각도 {r['analysis']['media_severity']})" if r["media"] else "")
                 + f" → {r['analysis']['disaster_type']} 심각도 {r['analysis']['severity']}" for r in posted]
        for mm, name in sc["official"]:
            if mm == m:
                notes.append(f"기상청 {name} 발효" if name else "특보 해제")
        for mm, t in sc["sms"]:
            if mm == m:
                notes.append(f"재난문자: {t}")
        if m > last:
            notes.append(f"새 제보 없이 {m - last}분 지남")
        rows.append({"minute": m, "event": " / ".join(notes), "old_level": o["level"], "old_score": o["score"], "old_name": LEVELS[o["level"]],
                     "new_level": n["level"], "new_name": LEVEL_NAMES[n["level"]], "new_means": LEVEL_MEANS[n["level"]], "reason": n["reason"],
                     "held": bool(n.get("held")),
                     "crowd": (n.get("crowd") or {}).get("label", "몰린 제보 없음"),
                     "official": off.get(sc["region"], {}).get("name", "")})
    return rows


def first_reach(rows: list[dict], key: str, level: int):
    for r in rows:
        if r[key] >= level:
            return r["minute"]
    return None


def demo_payload(cfg: dict) -> dict:
    """시연 화면이 쓰는 자료: 시나리오마다 1분 간격 단계 변화와 제보 목록."""
    out = []
    for sc in SCENARIOS:
        reps = [make_report(i + 1, sc, m, w, t, o) for i, (m, w, t, o) in enumerate(sc["steps"])]
        rows = run(sc, cfg, every=1)
        out.append({"id": sc["id"], "title": sc["title"], "region": sc["region"], "about": sc["about"],
                    "official": [{"minute": m, "name": n} for m, n in sc["official"]],
                    "reports": [{"minute": int(round((r["posted_at"] - T0) / MIN)), "who": r["author"], "text": r["text"], "type": r["analysis"]["disaster_type"],
                                 "severity": r["analysis"]["severity"], "photo": r["analysis"].get("media_severity", 0) if r["media"] else 0} for r in reps],
                    "rows": [{k: r[k] for k in ("minute", "old_level", "old_score", "new_level", "new_means", "crowd", "reason", "official")} for r in rows],
                    "last": rows[-1]["minute"]})
    # primary: 지금 서버가 쓰는 판정 (new / old=기존 점수로 되돌림). 시연 화면이 경보음 기준 설명을 맞춘다
    return {"scenarios": out, "new_names": LEVEL_NAMES, "new_means": LEVEL_MEANS, "old_names": LEVELS,
            "primary": str(cfg.get("levels", {}).get("primary", "new"))}
