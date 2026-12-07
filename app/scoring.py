"""시군구 위험도 산정 (설계 문서 '위험도 산정과 경보 단계'와 같은 식).

제보 1건 가중치 w = 심각도 × 신뢰도 × 0.5^(경과분/반감기) × 감점
지역 점수 = 0.45×최고 w + 0.30×같은 유형 평균 w + 1.3×급증도 + 사진·영상 확인 가점 + 공식 특보 일치 가점
경계 이상은 같은 유형을 제보한 사람이 2명 이상 또는 사진·영상 심각도 4 이상일 때만 허용
같은 사람이 같은 유형을 여러 번 올려도 1명으로 센다 (사람마다 영향이 가장 큰 제보 1건만 합의·급증·교차 확인에 사용)
"""
import math
import re
import time

from .incidents import SOCIAL

LEVELS = ["경보기준미만","관심", "주의", "경계", "심각"]
WATER = {"호우", "침수", "하천범람"}


def report_breakdown(r: dict, now: float, sc: dict) -> dict | None:
    """제보 1건이 점수에 반영되는 과정: 심각도 × 신뢰도 × 시간 감쇠 × 감점. 반영 대상이 아니면 None."""
    a = r.get("analysis")
    if not a or not a.get("relevant"):
        return None
    age = (now - r["posted_at"]) / 60000
    if age > sc["window_min"]:
        return None
    decay = 0.5 ** (max(age, 0) / sc["half_life_min"])
    pen, reasons = 1.0, []
    flags = a.get("flags") or []
    if any(re.search(r"과거|재업로드|합성", f) for f in flags):
        pen *= 0.3
        reasons.append("과거 사진 의심 (영향 30%)")
    if any(re.search(r"장난|허위", f) for f in flags):
        pen *= 0.2
        reasons.append("장난·허위 의심 (영향 20%)")
    if any(re.search(r"정보부족|불명확", f) for f in flags):
        pen *= 0.75
        reasons.append("정보 부족 (영향 75%)")
    return {"id": r["id"], "sev": a["severity"], "conf": a["confidence"], "age": max(age, 0), "decay": decay,
            "pen": pen, "pen_reasons": reasons, "w": a["severity"] * a["confidence"] * decay * pen}


def report_weight(r: dict, now: float, sc: dict) -> float:
    b = report_breakdown(r, now, sc)
    return b["w"] if b else 0.0


def _same_type(a: str, b: str) -> bool:
    return a == b or (a in WATER and b in WATER)


def _who(r: dict) -> str:
    """제보자 구분 키. 작성자 값이 있으면 같은 사람끼리 묶고, 없으면(수동 입력 등) 제보마다 별개로 센다."""
    return r.get("author") or f"#{r['id']}"


def _resolve_weak(r: dict, off: dict | None) -> dict | None:
    """'체감언급'(추위·바람을 말한 일상 언급) 제보는 그 지역에 맞는 특보(한파·강풍 등)가 있을 때만 약한 신호로 센다.
    글이 추위와 바람을 같이 말하면 지역에 내린 특보 쪽 유형으로 본다. 특보가 없거나 맞지 않으면 점수에서 뺀다."""
    a = r["analysis"]
    if "체감언급" not in (a.get("flags") or []):
        return r
    if not off:
        return None
    for t in [a["disaster_type"], *(a.get("alt_types") or [])]:
        if t in off["types"]:
            return r if t == a["disaster_type"] else {**r, "analysis": {**a, "disaster_type": t}}
    return None


def score_regions(reports: list[dict], official: dict, sc: dict, decisions: dict, now: float | None = None) -> list[dict]:
    now = now or time.time() * 1000
    th = sc["thresholds"]
    by_region: dict[str, list[dict]] = {}
    for r in reports:
        by_region.setdefault(r["region"], []).append(r)

    out = []
    for name, rs in by_region.items():
        off0 = official.get(name) or official.get(rs[0].get("province", ""))
        done = [x for x in (_resolve_weak(r, off0) for r in rs if r["status"] == "done") if x]
        live = [r for r in rs if (now - r["posted_at"]) / 60000 <= sc.get("window_min", 90)]   # 카드의 '제보 N건': 판정에 쓰는 시간(90분)과 같게
        # 사회재난(화재·사고 등)은 지역 점수에 섞지 않고 '사건 알림'에서 따로 다룬다 (app/incidents.py)
        rel = [(r, report_weight(r, now, sc)) for r in done if r["analysis"]["disaster_type"] not in SOCIAL]
        rel = [(r, w) for r, w in rel if w > 0.05]
        base = {"name": name, "province": rs[0].get("province", ""), "lat": rs[0].get("lat"), "lon": rs[0].get("lon"),
                "count": len(live), "score": 0.0, "level": 0, "raw_level": 0, "type": "-", "same": 0, "repeat_n": 0, "gate": "", "parts": [],
                "items": [], "spike_n": 0, "off_name": "",
                "summary": "", "report_ids": []}
        if not rel:
            if live:
                out.append(base)
            continue
        top_r, top_w = max(rel, key=lambda x: x[1])
        dtype = top_r["analysis"]["disaster_type"]
        same = [(r, w) for r, w in rel if _same_type(r["analysis"]["disaster_type"], dtype)]
        # 같은 사람이 여러 번 올려도 1명으로 센다: 사람마다 가장 영향이 큰 제보 1건만 합의·급증·교차 확인에 쓴다
        best_of: dict[str, tuple[dict, float]] = {}
        for r, w in same:
            k = _who(r)
            if k not in best_of or w > best_of[k][1]:
                best_of[k] = (r, w)
        people = list(best_of.values())
        consensus = sum(w for _, w in people) / len(people)
        n_recent = len({_who(r) for r, _ in same if (now - r["posted_at"]) / 60000 <= sc["spike_window_min"]})
        spike = min(1.0, math.log2(1 + n_recent) / math.log2(9))
        visual = [r for r, _ in rel if r.get("media") and r["analysis"].get("media_severity", 0) >= 3]
        vis_people = len({_who(r) for r in visual})
        vis_bonus = min(0.6, 0.25 + 0.1 * vis_people) if visual else 0.0
        # 시·군 단위 특보는 그 지역 이름으로, 권역·시도 단위 특보는 시도 이름으로 찾는다
        off = official.get(name) or official.get(base["province"])
        off_bonus = off["weight"] if off and dtype in off["types"] else 0.0
        parts = [
            {"k": "최고 제보 심각도", "v": 0.45 * top_w, "max": 2.25},
            {"k": "같은 유형 제보 합의", "v": 0.30 * consensus, "max": 1.5},
            {"k": "30분 내 제보 급증", "v": 1.3 * spike, "max": 1.3},
            {"k": "사진·영상 판독 확인", "v": vis_bonus, "max": 0.6},
            {"k": "공식 특보 일치" + (f" ({off['name']})" if off_bonus else ""), "v": off_bonus, "max": 0.7},
        ]
        score = sum(p["v"] for p in parts)
        level = 4 if score >= th["심각"] else 3 if score >= th["경계"] else 2 if score >= th["주의"] else 1 if score >= th["관심"] else 0
        gate = ""
        strong_visual = any(r["analysis"].get("media_severity", 0) >= 4 for r in visual)
        if level >= 3 and len(people) < 2 and not strong_visual:
            level, gate = 2, "같은 종류를 제보한 사람이 1명뿐이라 '주의'로 제한 (교차 확인 대기)"
        # 점수에 들어간 제보별 계산 내용 (상황판의 '왜 이 점수인가' 설명용). 같은 유형이면 same=True
        same_ids = {r["id"] for r, _ in same}
        counted_ids = {r["id"] for r, _ in people}
        items = []
        for r, w in sorted(rel, key=lambda x: x[1], reverse=True):
            b = report_breakdown(r, now, sc)
            items.append({k: (round(v, 3) if isinstance(v, float) else v) for k, v in b.items()}
                         | {"same": r["id"] in same_ids, "top": r is top_r, "type": r["analysis"]["disaster_type"],
                            "photo": bool(r.get("media")) and r["analysis"].get("media_severity", 0) >= 3,
                            # 같은 사람이 같은 유형을 여러 번 올린 경우, 가장 영향이 큰 1건 외에는 True
                            "author_dup": r["id"] in same_ids and r["id"] not in counted_ids})
        base.update(score=round(score, 3), level=level, raw_level=(4 if score >= th["심각"] else 3 if score >= th["경계"] else
                                                                  2 if score >= th["주의"] else 1 if score >= th["관심"] else 0),
                    type=dtype, same=len(people), repeat_n=len(same) - len(people), gate=gate, parts=parts, items=items,
                    spike_n=n_recent,
                    off_name=off["name"] if off_bonus else "", summary=top_r["analysis"].get("summary", ""),
                    report_ids=[r["id"] for r, _ in same])
        out.append(base)

    # 관리자 판정 반영: 오탐 처리 후 점수가 기준 이상 다시 오르면 판정을 풀고 다시 알린다
    for s in out:
        d = decisions.get(s["name"])
        if d and d["decision"] == "dismissed" and s["score"] > (d["score"] or 0) + sc["dismiss_rearm"]:
            d = None
        s["decision"] = {"decision": d["decision"], "at": d["at"], "score": d["score"]} if d else None
    out.sort(key=lambda s: s["score"], reverse=True)
    return out

HOLD_MAX_LEVEL = 2     # 유지는 '관심'(1)·'주의'(2)까지만. '경계' 이상은 관리자가 확인해야 하는 경보라 점수가 내려가면 바로 내린다


def apply_hold(scores: list[dict], peaks: dict, now: float, hold_min: float) -> None:
    """점수가 기준선 근처에서 오르내릴 때 단계가 켜졌다 꺼졌다 하지 않도록, 한 번 오른 단계를 hold_min 분 동안 유지한다.

    peaks: 지역 → (유지할 단계, 그 단계를 마지막으로 본 시각). 서버가 켜져 있는 동안 계속 들고 있는 값이다.
    각 지역의 s["level"]을 max(지금 단계, 유지 중인 단계)로 바꾸고, 실제 단계는 s["level_now"], 유지 중이면 s["held"]=True,
    유지가 끝나는 시각은 s["held_until"] 에 남긴다. 오탐 처리(decision)는 건드리지 않는다. hold_min <= 0 이면 아무것도 하지 않는다.
    """
    hold = (hold_min or 0) * 60000
    seen = set()
    for s in scores:
        name = s["name"]
        seen.add(name)
        cur = s["level"]
        s["level_now"], s["held"], s["held_until"] = cur, False, None
        if hold <= 0:
            continue
        peak = peaks.get(name)
        if peak and now - peak[1] > hold:                    # 유지 시간이 지났다
            peak = None
            peaks.pop(name, None)
        want = cur if 1 <= cur <= HOLD_MAX_LEVEL else 0       # 관심·주의일 때만 기록한다 (경계 이상은 기록도 유지도 하지 않음)
        if want >= 1 and (peak is None or want >= peak[0]):  # 같거나 더 높은 단계를 지금 보고 있으면 그 시각으로 갱신
            peaks[name] = peak = (want, now)
        if peak and peak[0] > cur:                           # 지금은 그보다 낮지만 아직 유지 시간 안
            s["level"], s["held"], s["held_until"] = peak[0], True, peak[1] + hold
    for name in [n for n, (_, at) in peaks.items() if n not in seen and now - at > hold]:
        peaks.pop(name, None)                                # 더는 목록에 없는 지역의 오래된 기록 정리
