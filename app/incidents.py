"""사회재난 '사건 알림'.

자연재난(호우·강풍 등)은 같은 지역에서 여러 명이 몰릴 때 점수로 경보를 낸다. 사회재난(화재·붕괴·사고 등)은
한 곳에서 한 건이 터지는 일이라 제보가 1건뿐이어도 중요할 수 있다. 그래서 점수 대신, 같은 지역·같은 종류의 제보를
'사건' 하나로 묶어 목록으로 보여 주고, 담당자가 확인 중 / 사실 / 오보로 표시한다.
"""

import re

# 사건 알림으로 다루는 유형 (판독 결과의 disaster_type). 지진은 자연재난이라 기존 점수 방식에 둔다.
SOCIAL = ("화재", "폭발", "붕괴", "교통사고", "가스화학누출", "정전단수통신", "인명사고", "다중운집")
STATUSES = ("확인중", "사실", "오보", "종료", "삭제")   # 삭제 = 사건으로 잘못 잡은 것 (목록·지도에서 지운다. 제보 원문 기록은 남는다)   # 종료 = 사실이었지만 상황이 끝남 (지도 핀과 위쪽 목록에서 내린다)


def _places(rs: list) -> list[str]:
    """사건에 묶인 제보들의 서로 다른 장소 (구체적인 것부터, 최대 4곳)."""
    from .places import specificity
    seen = []
    for r in rs:
        p = (r["analysis"].get("place") or "").strip()
        if p and p not in seen:
            seen.append(p)
    return sorted(seen, key=lambda p: -specificity(p))[:4]


def _best_place(rs: list) -> str:
    ps = _places(rs)
    return ps[0] if ps else ""


def _who(r: dict) -> str:
    return r.get("author") or f"#{r['id']}"


def build_incidents(reports: list[dict], marks: dict, now: float, window_h: float = 24, gap_min: float = 180,
                    min_sev: int = 2) -> list[dict]:
    """판독이 끝난 사회재난 제보를 사건으로 묶는다.

    같은 지역·같은 유형에서 마지막 제보 뒤 gap_min 분 안에 올라온 제보는 같은 사건으로 본다.
    사건 번호(key)는 그 사건의 가장 이른 제보 번호이고, 담당자의 표시(marks)는 이 번호로 찾는다.
    """
    cand = []
    for r in reports:
        a = r.get("analysis")
        if r.get("status") != "done" or not a or not a.get("relevant"):
            continue
        if a.get("disaster_type") not in SOCIAL or a.get("severity", 0) < min_sev:
            continue
        if now - r["posted_at"] > window_h * 3600000:
            continue
        cand.append(r)
    cand.sort(key=lambda r: r["posted_at"])

    open_by: dict[tuple, dict] = {}
    done: list[dict] = []
    for r in cand:
        a = r["analysis"]
        k = (r["region"], a["disaster_type"])
        c = open_by.get(k)
        if c is None or (r["posted_at"] - c["last_at"]) / 60000 > gap_min:
            c = {"key": r["id"], "region": r["region"], "province": r.get("province") or "", "lat": r.get("lat"),
                 "lon": r.get("lon"), "type": a["disaster_type"], "first_at": r["posted_at"],
                 "last_at": r["posted_at"], "_rs": [], "_who": set()}
            open_by[k] = c
            done.append(c)
        c["_rs"].append(r)
        c["_who"].add(_who(r))
        c["last_at"] = max(c["last_at"], r["posted_at"])

    out = []
    for c in done:
        rs = c.pop("_rs")
        people = len(c.pop("_who"))
        best = max(rs, key=lambda r: (r["analysis"]["severity"] * r["analysis"].get("confidence", 0.5), r["posted_at"]))
        ba = best["analysis"]
        flags = sorted({f for r in rs for f in (r["analysis"].get("flags") or []) if f != "사진·영상 미판독"})
        media = any(r.get("media") for r in rs)
        conf = max(r["analysis"].get("confidence", 0.5) for r in rs)
        # 확인 정도: 여러 명이 올렸거나 사진이 있으면 높음, 전해 들은 말이나 낮은 신뢰도만 있으면 낮음
        if people >= 2 or (media and conf >= 0.5):
            cred = "높음"
        elif "전언" in flags or conf < 0.4 or any(re.search(r"장난|허위", f) for f in flags):
            cred = "낮음"
        else:
            cred = "보통"
        m = marks.get(c["key"])
        newer = bool(m) and c["last_at"] > m["at"]
        status = m["status"] if m else ""
        if status == "삭제" and not newer:      # 삭제한 사건은 보이지 않는다. 삭제한 뒤 같은 사건에 새 제보가 오면 다시 올라온다 (놓치지 않게)
            continue
        out.append(c | {
            "people": people, "count": len(rs), "severity": max(r["analysis"]["severity"] for r in rs),
            "confidence": round(conf, 2), "credibility": cred, "photo": media, "flags": flags,
            # 여러 제보 중 가장 구체적인 장소 (주소 > 건물·시설 이름 > 그 밖) — CCTV·상세 지도·네이버 지도가 이곳 기준
            "place": _best_place(rs),
            "places": _places(rs),
            # 사건 지역과 다른 곳에서 올라온 제보 (예: 홍천 사고를 평창에서 올림) — 카드에 '평창군에서 올림'으로 보인다
            "relayed": sum(1 for r in rs if "공식안내전달" in (r["analysis"].get("flags") or []) or r["analysis"].get("relayed")),
            "reported_from": sorted({r["reported_region"] for r in rs if r.get("reported_region") and r["reported_region"] != c["region"]}),
            "wildfire": any("산불" in ((r.get("text") or "") + (r["analysis"].get("summary") or "")) for r in rs),   # 산불로 보이는 화재 (뉴스는 '산불'로 검색)
            "summary": ba.get("summary") or (best.get("text") or "")[:40],
            "status": status, "memo": (m or {}).get("memo", ""), "marked_at": (m or {}).get("at"),
            # 표시한 뒤에 새 제보가 더 올라왔으면 담당자가 다시 보도록 알린다 (오보로 닫은 사건이 커지는 경우 등)
            "resurfaced": newer and status in ("오보", "사실", "종료", "삭제"),
            "reports": [{"id": r["id"], "text": r.get("text") or "", "posted_at": r["posted_at"],
                         "summary": r["analysis"].get("summary", ""), "severity": r["analysis"]["severity"],
                         "confidence": r["analysis"].get("confidence"), "flags": r["analysis"].get("flags") or [],
                         "media": [{"kind": x.get("kind"), "file": x.get("file"), "frames": x.get("frames", [])}
                                   for x in r.get("media") or []]}
                        for r in sorted(rs, key=lambda r: r["posted_at"], reverse=True)[:6]],
        })

    # 정렬: 아직 확인하지 않았거나 다시 올라온 사건 → 사실 확인된 사건 → 오보 사건. 같은 묶음 안에서는 심각도·최근순
    def rank(i):
        return 0 if (not i["status"] or i["status"] == "확인중" or i["resurfaced"]) else 1 if i["status"] == "사실" else 2   # 오보·종료는 맨 아래
    out.sort(key=lambda i: (rank(i), -i["severity"], -i["last_at"]))
    return out
