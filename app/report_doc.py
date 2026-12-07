"""보고서 내용(블록 목록)을 만든다. report_md 가 마크다운으로 바꾸고 kordoc 이 한글(hwpx)·PDF 로 만든다 (app/reports.py).

블록 종류
  {"t": "title", "text", "sub", "lead"}         문서 제목 (sub: 제목 아래 기간 줄, lead: 요약 상자 한 문장)
  {"t": "kpi", "items": [(이름, 값, 덧말)]}      한눈 요약 표 (2개씩 한 줄)
  {"t": "h", "text"}                            장 제목 (kordoc 이 Ⅰ·Ⅱ… 번호 띠로)
  {"t": "bullets", "items": [글 | (요지, [세부])]}  □ 요지 / ○ 세부 (공문서 개조식: 짧게, 명사형으로 끝맺음)
  {"t": "table", "head", "rows", "w", "align"}  표 (w: 열 너비 비율, align: 열마다 L/C/R)
  {"t": "img", "png", "w", "cap"}               그림 (w: 본문 폭 대비 비율 0~1)
  {"t": "note", "text"}                         작은 회색 글
  {"t": "break"}                                쪽 나눔
보고서에는 집계와 요약만 넣는다. 제보 원문과 작성자 정보는 넣지 않는다.
"""
from collections import Counter
from datetime import datetime

from . import report_charts as ch
from . import report_stats as st

WEEK = "월화수목금토일"
ORG = "중앙재난안전상황실 서울상황센터"          # 보고서 제목 아래 기관 이름 (config.yaml 의 reports.org 로 바꿀 수 있다)


def org_name(cfg: dict) -> str:
    return str(((cfg or {}).get("reports") or {}).get("org") or ORG)


def kdate(ms: float) -> str:
    d = st.kst(ms)
    return f"{d.year}. {d.month}. {d.day}.({WEEK[d.weekday()]})"


def pct(a: float, b: float) -> str:
    return f"{a / b * 100:.0f}%" if b else "-"


def num(v) -> str:
    return f"{int(v):,}"


def _mins(m: float) -> str:
    m = int(round(m))
    return f"{m // 60}시간 {m % 60}분" if m >= 60 else f"{m}분"


def sms_area(text: str) -> str:
    """재난문자 수신 지역 '충청남도 천안시 동남구 ,충청남도 천안시 서북구' → '충남 천안시 동남구 외 1'."""
    from .external import short_prov
    parts = [" ".join(short_prov(p).split()) for p in (text or "").split(",") if p.strip()]
    if not parts:
        return "-"
    return parts[0] + (f" 외 {len(parts) - 1}" if len(parts) > 1 else "")


def compact_warns(text: str) -> str:
    """'강풍주의보, 대설주의보, 호우경보' → '호우경보, 강풍·대설주의보' (공문서 표기, 표 칸에서 낱말이 갈라지지 않게 짧게)."""
    if not text or text == "-":
        return text
    by: dict = {}
    for w in [x.strip() for x in text.split(",") if x.strip()]:
        lv = "주의보" if w.endswith("주의보") else "경보" if w.endswith("경보") else ""
        by.setdefault(lv, []).append(w[:-len(lv)] if lv else w)
    out = [("·".join(by[lv]) + lv) for lv in ("경보", "주의보") if lv in by] + by.get("", [])
    return ", ".join(out)


def region_warn(region: str, province: str, warn: dict) -> str:
    names = set()
    for g in warn["issued"]:
        if region in g["keys"] or province in g["keys"]:
            names.add(g["name"])
    for a in warn.get("active_keys", []):
        if a[0] in (region, province):
            names.add(a[1])
    return ", ".join(sorted(names)) or "-"


def shift_report(db, day: str, shift: str, cfg: dict, now_ms: float | None = None) -> dict:
    """근무별 보고서. day='2026-11-20', shift='주간'|'야간'. 돌려주는 값: {title, file_stem, blocks, stats}"""
    start, end = st.shift_range(day, shift)
    reps = st.load_reports(db, start, end)
    sm = st.report_summary(reps)
    types = st.by_type(reps)
    regs = st.by_region(reps, 10)
    lv = st.level_events(db, start, end)
    inc = st.incident_list(db, reps, start, end, cfg)
    fb = st.feedback_count(db, start, end)
    warn = st.warnings(db, start, end)
    sms = st.sms_list(db, start, end)
    haz = st.hazard_list(db, start, end)
    days = sorted({st.kst(start).strftime("%Y-%m-%d"), st.kst(end - 1).strftime("%Y-%m-%d")})
    obs = st.obs_top(db, days, 3)
    cov = st.coverage(db, start, end)
    base = st.baseline(db, start, end)
    leads = st.lead_times(reps, warn)
    rise = st.rising(reps, end)
    prev_s, prev_e = start - (st.DAY - (end - start)), start          # 바로 앞 근무 (주간 앞은 전날 야간)
    prev = st.report_summary(st.load_reports(db, prev_s, prev_e))
    level_by_region = {e["region"]: e for e in lv}

    a, b = st.SHIFTS[shift]
    period = f"{kdate(start)} {a:02d}:00 ~ " + (f"{kdate(end)} " if b > 24 else "") + f"{b % 24:02d}:00"
    blocks: list[dict] = [{"t": "title", "text": "제보톡 모니터링 보고",
                           "sub": f"({period}, {org_name(cfg)})"}]   # 제목 아래 파란 요약 상자(보고 목적 한 문장)는 사용자 요청으로 뺐다 (11-23)

    # Ⅰ. 주요 상황: 장 제목 아래에 한눈 요약 표(4줄), 그 아래 □ 항목, 맨 끝에 ※ 수집 공백 (사용자 레퍼런스 11-23)
    blocks.append({"t": "h", "text": "주요 상황"})
    top_t = types[0] if types else None
    top_r = regs[0] if regs else None
    alarm_n = sum(1 for e in lv if e["level"] >= 3)
    blocks.append({"t": "kpi", "items": [
        ("전체 제보", num(sm["total"]) + "건", f"제보자 {num(sm['people_total'])}명"),
        ("재난 관련", num(sm["rel"]) + "건", f"{pct(sm['rel'], sm['total'])} · {num(sm['rel_people'])}명"),
        ("피해 관련", num(sm["dmg"]) + "건", f"심각도 3 이상 {num(sm['dmg_people'])}명"),
        ("체감 언급", num(sm["feel"]) + "건", "피해 없는 날씨 언급"),
        ("가장 많은 유형", top_t["type"] if top_t else "-", f"{num(top_t['n'])}건" if top_t else ""),
        ("가장 몰린 지역", top_r["region"] if top_r else "-", f"{top_r['people']}명" if top_r else ""),
        ("특보 발표", f"{sum(g['n'] for g in warn['issued'])}구역", (warn["issued"][0]["name"] + (" 등" if len(warn["issued"]) > 1 else "")) if warn["issued"] else "없음"),
        ("상황판 알림", f"{alarm_n}곳", "피해 발생 확인 이상"),
    ]})

    # Ⅰ. 주요 상황: 숫자로 확인되는 사실만, □ 요지 한 줄 + ○ 세부 한두 줄 (해석은 담당자가 덧붙인다)
    notes: list = []
    if not sm["total"]:
        notes.append(("집계된 제보 없음", ["서버 가동 기록 없음(기록은 2026. 11. 19.부터)"] if not cov["known"] else []))
    else:
        sub = f"전체 {num(sm['total'])}건 중 {pct(sm['rel'], sm['total'])}, 체감 언급 {num(sm['feel'])}건"
        if prev["total"]:
            sub += f", 직전 근무 대비 재난 관련 {sm['rel'] - prev['rel']:+,}건"
        notes.append((f"재난 관련 {num(sm['rel'])}건, 피해 관련 {num(sm['dmg'])}건", [sub]))
    up = []
    for t in types:
        avg = (base.get("types") or {}).get(t["type"], 0)
        if t["n"] >= 5 and base.get("n") and ((avg >= 1 and t["n"] >= 2 * avg) or (avg < 1 and t["n"] >= 10)):
            up.append(f"{t['type']} {t['n']}건(평소 {avg:.1f}건)")
    if up:
        notes.append(("평소보다 크게 늘어난 유형", [", ".join(up[:3])]))
    hot = [r for r in regs[:3] if r["people"] >= 3]
    if hot:
        notes.append(("제보가 몰린 지역", [", ".join(f"{r['region']} {r['type']} {r['people']}명" for r in hot)]))
    lead = [x for x in leads if x["lead_min"] >= 10]
    if lead:
        notes.append((f"특보보다 제보가 먼저 들어온 지역 {len(lead)}곳",
                      [f"{x['key']}: 첫 제보 {st.hm(x['first'])}, {x['warn']} {st.hm(x['warn_at'])}({_mins(x['lead_min'])} 앞섬)" for x in lead[:2]]))
    hi = [e for e in lv if e["level"] >= 3]
    if hi:
        notes.append((f"상황판 '피해 발생 확인' 이상 {len(hi)}곳", [", ".join(f"{e['region']}({e['family'] or '-'}, {st.hm(e['at'])})" for e in hi[:3])]))
    big = [i for i in inc if i["severity"] >= 4]
    if big:
        notes.append((f"심각도 4 이상 사회재난 사건 {len(big)}건", [", ".join(f"{i['region']} {i['type']} {st.hm(i['first'])}({i['status']})" for i in big[:3])]))
    blocks.append({"t": "bullets", "items": notes})
    if cov["known"] and cov["gaps"]:
        blocks.append({"t": "note", "kind": "gap",
                       "text": f"[수집 공백 {len(cov['gaps'])}구간 (집계 없음)] " + ", ".join(f"{st.hm(g0)}~{st.hm(g1)}" for g0, g1 in cov["gaps"][:4])})

    # Ⅱ. 시간대별 제보 (그림 한 장 + 설명 한 줄)
    ser = st.series(reps, start, end)
    # 특보: 한 시간에 여러 개가 나올 수 있다 (한파경보·한파주의보·대설경보·건조주의보 동시). 그래프에는 그 시간에 경보가 있으면 빨간 세모,
    # 주의보가 있으면 노란 세모 (둘 다면 나란히 2개), 이름은 그래프 아래 한 줄에 시간별로 (같은 종류의 경보·주의보는 '한파경보·주의보'로 묶음)
    hours: dict = {}
    for w in warn["issued_rows"]:
        i = int((w["issued_at"] - start) // st.HOUR)
        if 0 <= i < len(ser):
            hours.setdefault(i, {}).setdefault(w["kind"], set()).add(w["level"])
    # 그 시간 아래에 특보 이름을 한 줄씩: 경보 먼저(빨강), 주의보(노랑). 같은 종류의 경보·주의보가 함께면 두 줄 (한파경보 / 한파주의보)
    marks = []
    for i, ks in sorted(hours.items()):
        words = [(k + "경보", True) for k in sorted(ks) if "경보" in ks[k]] + [(k + "주의보", False) for k in sorted(ks) if "주의보" in ks[k]]
        marks.append((i, any(w[1] for w in words), any(not w[1] for w in words), words))
    labels = [f"{(a + i) % 24:02d}시" for i in range(len(ser))]
    peak = max(ser, key=lambda p: p["rel"]) if ser else None
    # 세모가 하나도 없는 근무에 '세모 = 특보 발표'라고 쓰면 세모를 찾게 된다 (11-22 주간) → 있을 때만 설명
    cap = "막대 1개 = 1시간, " + ("세모 = 특보 발표" if marks else "이 시간 특보 발표 없음") +         (f", 재난 관련 최다 시간대: {st.hm(peak['at'])}시대({peak['rel']}건)".replace(":00시대", "시대") if peak and peak["rel"] else "")
    blocks += [{"t": "h", "text": "제보 현황"}, {"t": "img", "png": ch.bars(ser, labels, marks, 900, 175), "w": 1.0, "cap": cap,
                                                    "chart": {"points": ser, "labels": labels, "marks": marks, "width": 900, "height": 175}}]

    # Ⅲ. 유형·지역 (상위 5개씩)
    trows = []
    for t in types[:5]:
        avg = (base.get("types") or {}).get(t["type"])
        trows.append([t["type"], num(t["n"]), num(t["people"]), num(t["dmg"]), f"{avg:.1f}" if avg is not None else "-", ", ".join(t["regions"][:2])])
    rrows = []
    for r in regs[:5]:
        e = level_by_region.get(r["region"])
        rrows.append([r["region"], num(r["people"]), num(r["n"]), r["type"], e["word"] if e else "-", compact_warns(region_warn(r["region"], r["province"], warn))])
    all_regs = st.by_region(reps, 9999)
    n_regions = len(all_regs)
    # 상위 5 밖은 '그 밖' 한 줄로 합친다 — 표의 건수 합이 요약의 '재난 관련 N건'과 늘 같게 (11-22 주간: 6종 중 화재 1건이 빠져 44 ≠ 45)
    rel = [r for r in reps if st.is_rel(r)]
    rest_names = ""
    if len(types) > 5:
        rest_t = types[5:]
        names = {t["type"] for t in rest_t}
        rr = [r for r in rel if st.dtype(r) in names]
        avgs = [(base.get("types") or {}).get(t["type"]) for t in rest_t]
        avgs = [a_ for a_ in avgs if a_ is not None]
        rest_names = ", ".join(t["type"] for t in rest_t)          # 표 칸이 길면 표 글자가 작아지므로 이름은 안내문에
        trows.append([f"그 밖 {len(rest_t)}종", num(len(rr)), num(len({st._who(r) for r in rr})), num(sum(t["dmg"] for t in rest_t)),
                      f"{sum(avgs):.1f}" if avgs else "-", ", ".join(n for n, _ in Counter(r["region"] for r in rr).most_common(2))])
    if n_regions > 5:
        names = {r["region"] for r in all_regs[5:]}
        rr = [r for r in rel if st.short_region(r["region"]) in names]
        top_type = Counter(st.dtype(r) for r in rr).most_common(1)
        lv_words = Counter(level_by_region[r["region"]]["word"] for r in all_regs[5:] if r["region"] in level_by_region)
        warns = [region_warn(r["region"], r["province"], warn) for r in all_regs[5:]]
        warns = [w for w in warns if w and w != "-"]
        wkinds = Counter(k for w in warns for k in w.split(", "))
        lv_cell = ", ".join(f"{w} {n}곳" for w, n in lv_words.most_common()) or "-"
        w_cell = (f"{wkinds.most_common(1)[0][0]}{' 등' if len(wkinds) > 1 else ''} {len(warns)}곳") if warns else "-"
        rrows.append([f"그 밖 {n_regions - 5}곳", num(len({st._who(r) for r in rr})), num(len(rr)), top_type[0][0] if top_type else "-", lv_cell, w_cell])
    blocks += [{"t": "ttitle", "text": "<제보 유형별 상위 5개>"},
               {"t": "table", "head": ["유형", "건수", "제보자", "피해 관련", "평소", "주요 지역"],
                "rows": trows or [["없음", "-", "-", "-", "-", "-"]], "w": [14, 9, 9, 10, 9, 49], "align": "LRRRRL"},
               {"t": "note", "kind": "table", "text": f"재난 관련 제보 상위 5(유형 {len(types)}종, 지역 {n_regions}곳 중, 나머지는 '그 밖'으로 합침), 평소 = 직전 {base.get('n', 0)}회 같은 근무 평균"
                                       + (f", 그 밖 유형: {rest_names}" if rest_names else "")},
               {"t": "ttitle", "text": "<제보 지역별 상위 5개>"},
               {"t": "table", "head": ["지역", "제보자", "건수", "주 유형", "상황판 판정", "같은 시간 특보"],
                "rows": rrows or [["없음", "-", "-", "-", "-", "-"]], "w": [20, 9, 9, 11, 17, 34], "align": "LRRCCL"},
               {"t": "note", "kind": "table", "text": "상황판 판정 = 근무 중 상황판이 그 지역에 내린 가장 높은 단계(" + " → ".join(st.LEVEL_WORD[2:]) + " 순으로 높음), '-'는 피해 우려에 이르지 않음"}]

    # Ⅳ. 판정과 공식 자료 (표 없이 개조식)
    official: list = []
    official.append((f"상황판 '피해 우려' 이상 {len(lv)}곳" if lv else "상황판 '피해 우려' 이상 없음",
                     [", ".join(f"{e['region']} {e['word']}({st.hm(e['first'])})" for e in lv[:4])] if lv else []))
    if inc:
        cnt = Counter(i["status"] for i in inc)
        official.append((f"사회재난 사건 알림 {len(inc)}건(" + ", ".join(f"{k} {v}" for k, v in cnt.most_common()) + ")",
                         [", ".join(f"{i['region']} {i['type']} {st.hm(i['first'])}" for i in sorted(inc, key=lambda x: -x["severity"])[:3])]))
    sub = []                                          # 특보와 재난문자는 한 항목으로 (쪽 수를 줄인다)
    if warn["issued"]:
        sub.append("특보 발표: " + ", ".join(f"{g['name']} {g['n']}구역({st.hm(g['first'])}~)" for g in warn["issued"][:4]))
    if warn["lifted"]:
        sub.append("특보 해제: " + ", ".join(f"{g['name']} {g['n']}구역" for g in warn["lifted"][:4]))
    if sms:
        kinds = Counter(m["kind"] or "기타" for m in sms)
        sub.append("재난문자: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common(6)))
    official.append((f"특보 발표 {sum(g['n'] for g in warn['issued'])}구역, 재난문자 {len(sms)}건", sub))
    ob = []
    for key, label, unit in (("snow", "적설", "cm"), ("rain", "일 강수", "mm"), ("gust", "순간풍속", "m/s"), ("cold", "최저기온", "℃")):
        rs = obs.get(key) or []
        if rs and (key == "cold" or (rs[0]["v"] or 0) > 0):
            ob.append(f"{label} {rs[0]['name']} {rs[0]['v']:g}{unit}")
    if ob:
        official.append(("관측 최댓값", [", ".join(ob)]))
    if haz:
        official.append((f"지진·태풍·산사태 {len(haz)}건", [", ".join(f"{st.hm(h['at'])} {h['summary']}" for h in haz[:2])]))
    blocks += [{"t": "h", "text": "상황판 판정과 공식 자료"}, {"t": "bullets", "items": official}]

    # Ⅴ. 인계 사항
    hand: list = []
    open_inc = [i for i in inc if i["status"] in ("미표시", "확인중")]
    if open_inc:
        hand.append((f"확인이 끝나지 않은 사건 {len(open_inc)}건", [", ".join(f"{i['region']} {i['type']}({i['status']})" for i in open_inc[:4])]))
    if warn["active"]:
        hand.append((f"발효 중 특보 {len(warn['active'])}종", [", ".join(f"{a_['name']} {len(a_['areas'])}구역" for a_ in warn["active"][:5])]))
    if rise:
        hand.append(("근무 끝 무렵 제보가 늘고 있는 지역", [", ".join(f"{r['region']}(최근 1시간 {r['now']}명)" for r in rise[:4])]))
    if not hand:
        hand.append(("인계할 사건·특보 없음", []))
    blocks += [{"t": "h", "text": "다음 근무 인계 사항"}, {"t": "bullets", "items": hand}]

    stem = f"{day}_{shift}"
    return {"title": f"제보톡 모니터링 보고 {day} {shift}", "file_stem": stem, "blocks": blocks,
            "stats": {"summary": sm, "types": types, "regions": regs, "coverage": cov}}
