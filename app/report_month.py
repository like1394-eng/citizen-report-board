"""월별 심층 보고서 블록 (report_doc 과 같은 블록 형식). 하루는 0~24시로 센다.

장 구성: 핵심 요약과 시사점(초안) → 운영 실적 → 제보 추이(날짜별 그래프·특보 띠·주야간) → 유형 → 지역 →
제보 급증일 분석(그날의 특보·재난문자·관측·선행) → 공식 자료와 비교(선행 포착·특보 없이 몰린 사례) → 부록(일자별)
시사점은 숫자로 확인되는 사실만 자동으로 쓰고, 해석·조치는 담당자가 한글 파일에서 보완한다.
"""
from collections import Counter, defaultdict
from datetime import datetime

from . import report_charts as ch
from . import report_stats as st
from .external import short_prov
from .levels import FAMILY_OF
from .official import WARNING_MAP
from .report_doc import WEEK, _mins, num, org_name, pct

OBS_ITEMS = (("rain", "일 강수", "mm"), ("gust", "순간풍속", "m/s"), ("cold", "최저기온", "℃"), ("snow", "적설", "cm"))


def day_key(ms: float) -> str:
    return st.kst(ms).strftime("%Y-%m-%d")


def md(day: str) -> str:
    d = datetime.fromisoformat(day)
    return f"{d.month}/{d.day}({WEEK[d.weekday()]})"


def day_ms(day: str) -> float:
    return datetime.fromisoformat(day).replace(tzinfo=st.KST).timestamp() * 1000


def warn_family_kinds(fam: str) -> set[str]:
    """계열(물·바람·추위·더위) → 그 계열 제보와 맞는 특보 종류(호우·강풍…)."""
    out = set()
    for name, (types, _w) in WARNING_MAP.items():
        kind = name[:-3] if name.endswith("주의보") else name[:-2]
        if any(FAMILY_OF.get(t) == fam for t in types):
            out.add(kind)
    return out


def month_report(db, month: str, cfg: dict) -> dict:
    start, end = st.month_range(month)
    y, m = (int(x) for x in month.split("-"))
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
    cov = st.coverage(db, start, end)
    rec_from, cov_rec = start, cov                      # 수집률은 가동 기록이 시작된 때부터 센다 (기록 전 기간을 '공백'으로 세지 않게)
    if cov["known"]:
        first = db._all("SELECT MIN(start_at) AS a FROM uptime WHERE end_at>=? AND start_at<?", (start - 2 * 60000, end))[0]["a"]
        if first and first > start:
            rec_from = first
            cov_rec = st.coverage(db, rec_from, end)
    leads = [x for x in st.lead_times(reps, warn) if x["lead_min"] >= 10]
    pm = f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"
    prev_reps = st.load_reports(db, *st.month_range(pm))
    prev_types = Counter(st.dtype(r) for r in prev_reps if st.is_rel(r))

    # 날짜별
    n_days = int(round((end - start) / st.DAY))
    days = [st.kst(start + i * st.DAY).strftime("%Y-%m-%d") for i in range(n_days)]
    by_day: dict = defaultdict(list)
    for r in reps:
        by_day[day_key(r["posted_at"])].append(r)
    daily = []
    for d in days:
        rs = by_day.get(d, [])
        ds = day_ms(d)
        tt = Counter(st.dtype(r) for r in rs if st.is_rel(r))
        wi = [w for w in warn["issued_rows"] if ds <= w["issued_at"] < ds + st.DAY]
        daily.append({"day": d, "s": st.report_summary(rs), "types": tt, "top": tt.most_common(1)[0][0] if tt else "-",
                      "warn_n": len(wi), "warn_names": sorted({w["kind"] + w["level"] for w in wi}),
                      "sms_n": sum(1 for x in sms if ds <= x["at"] < ds + st.DAY),
                      "cov": st.coverage(db, ds, ds + st.DAY) if cov["known"] else None})
    rel_vals = sorted(x["s"]["rel"] for x in daily if x["s"]["total"])
    median = rel_vals[len(rel_vals) // 2] if rel_vals else 0
    spikes = sorted([x for x in daily if x["s"]["rel"] >= max(10, 2 * median)], key=lambda x: -x["s"]["rel"])[:5]
    act_days = sum(1 for x in daily if x["s"]["total"])

    # 주간(08~17시)·야간
    shift_tot = {"주간": Counter(), "야간": Counter()}
    for r in reps:
        k = "주간" if 8 <= st.kst(r["posted_at"]).hour < 17 else "야간"
        shift_tot[k]["total"] += 1
        if st.is_rel(r):
            shift_tot[k]["rel"] += 1
            shift_tot[k]["dmg"] += st.sev(r) >= 3
    hours = Counter(st.kst(r["posted_at"]).hour for r in reps if st.is_rel(r))
    peak_hours = sorted(h for h, _ in hours.most_common(2))

    # 특보 없이 제보가 몰린 사례: 같은 날 같은 시군구에서 같은 계열 재난 제보자 3명 이상, 그 지역·시도에 그 계열 특보 발표가 없음
    warn_day = defaultdict(set)
    for w in warn["rows"]:
        if w["cmd_name"] in ("발표", "변경발표", "연장") and w["key"]:
            warn_day[(day_key(w["at"]), w["key"])].add(w["kind"])
    grp, prov_of = defaultdict(set), {}
    for r in reps:
        fam = FAMILY_OF.get(st.dtype(r)) if st.is_signal(r) else None      # 체감 언급·심각도 1 은 빼고 센다
        if not fam or fam == "기타":
            continue
        k = (day_key(r["posted_at"]), r["region"], fam)
        grp[k].add(st._who(r))
        prov_of[k] = r.get("province") or ""
    blind = []
    for (d, region, fam), who in grp.items():
        if len(who) < 3:
            continue
        kinds = warn_day.get((d, region), set()) | warn_day.get((d, prov_of[(d, region, fam)]), set())
        if not kinds & warn_family_kinds(fam):
            blind.append({"day": d, "region": region, "fam": fam, "people": len(who)})
    blind.sort(key=lambda x: (-x["people"], x["day"]))

    # 특보가 발표된 지역에 같은 종류 제보가 있었는가 (지역·특보·날짜 단위)
    hit, tot_w, seen = 0, 0, set()
    for w in warn["issued_rows"]:
        name = w["kind"] + w["level"]
        ts = set((WARNING_MAP.get(name) or ([], 0))[0])
        k = (w["key"], name, day_key(w["at"]))
        if not ts or not w["key"] or k in seen:
            continue
        seen.add(k)
        tot_w += 1
        if any(st.is_rel(r) and st.dtype(r) in ts and w["key"] in (r["region"], r.get("province")) for r in by_day.get(k[2], [])):
            hit += 1

    title = f"제보톡 모니터링 월간 분석 보고 ({y}년 {m}월)"
    # 2026-11-30 사용자가 고친 레퍼런스(app/report_templates/month.hwpx)대로: 요약 상자 없음, Ⅰ 장 제목 아래 요약 표, 담당자 의견 칸 없음
    blocks: list[dict] = [{"t": "title", "text": title, "sub": f"({y}. {m}. 1. ~ {y}. {m}. {n_days}., {org_name(cfg)})"},
                          {"t": "h", "text": "핵심 요약과 시사점"}]
    top_t = types[0] if types else None
    avg_lead = sum(x["lead_min"] for x in leads) / len(leads) if leads else 0
    blocks.append({"t": "kpi", "items": [
        ("전체 제보", num(sm["total"]) + "건", f"하루 평균 {num(sm['total'] / max(act_days, 1))}건"),
        ("재난 관련", num(sm["rel"]) + "건", f"전체의 {pct(sm['rel'], sm['total'])} · {num(sm['rel_people'])}명"),
        ("피해 관련", num(sm["dmg"]) + "건", f"심각도 3 이상 · {num(sm['dmg_people'])}명"),
        ("가장 많은 유형", top_t["type"] if top_t else "-", f"{num(top_t['n'])}건" if top_t else ""),
        ("제보 급증일", f"{len(spikes)}일", f"평소({median}건)의 2배 이상"),
        ("특보보다 먼저 포착", f"{len(leads)}곳", f"평균 {_mins(avg_lead)} 앞섬" if leads else "해당 없음"),
        ("상황판 피해 우려", f"{len(lv)}곳", f"피해 발생 확인 이상 {sum(1 for e in lv if e['level'] >= 3)}곳"),
        ("사회재난 사건", f"{len(inc)}건", f"사실 확인 {sum(1 for i in inc if i['status'] == '사실')}건"),
    ]})

    # 1. 핵심 요약과 시사점(초안)
    impl: list = []
    if leads:
        best = max(leads, key=lambda x: x["lead_min"])
        impl.append((f"특보보다 제보가 먼저 들어온 지역 {len(leads)}곳",
                     [f"평균 {_mins(avg_lead)}, 최대 {_mins(best['lead_min'])}({best['key']} {best['warn']}) 앞섬",
                      "공식 발표 전 현장 상황을 먼저 알리는 초기 인지 수단으로 활용 가능"]))
    if sm["rel"]:
        impl.append((f"재난 관련 제보의 {pct(sm['feel'], sm['rel'])}가 체감 언급",
                     [f"피해 관련(심각도 3 이상)은 {num(sm['dmg'])}건({pct(sm['dmg'], sm['rel'])})",
                      "건수보다 피해 관련 제보와 제보자 수를 핵심 지표로 볼 필요"]))
    if blind:
        impl.append((f"특보 없이 제보가 몰린 사례 {len(blind)}건",
                     [", ".join(f"{md(b['day'])} {b['region']}({b['fam']}, {b['people']}명)" for b in blind[:3]),
                      "국지 상황(도로 결빙·국지성 비 등) 확인 대상"]))
    if peak_hours:
        impl.append((f"재난 관련 제보는 {'·'.join(f'{h:02d}시' for h in peak_hours)}대에 가장 많음", ["시간대별 모니터링 인력 배치 검토 자료"]))
    if shift_tot["야간"]["rel"] and shift_tot["주간"]["rel"]:
        dn = shift_tot["야간"]["dmg"] / shift_tot["야간"]["rel"]
        dd = shift_tot["주간"]["dmg"] / shift_tot["주간"]["rel"]
        if dn > dd * 1.3 and shift_tot["야간"]["dmg"] >= 3:
            impl.append(("야간은 제보가 적지만 피해 관련 비율이 높음", [f"재난 관련 중 피해 관련: 야간 {dn * 100:.0f}%, 주간 {dd * 100:.0f}%"]))
    blocks.append({"t": "bullets", "items": impl or [("특기할 시사점 없음", [])]})

    # 2. 운영 실적
    marks_n = Counter(i["status"] for i in inc)
    run: list = []
    if cov["known"] and rec_from > start:
        t = st.kst(rec_from)
        run.append((f"제보 수집 {_mins(cov_rec['ok_min'])}(가동 기록 기간의 {pct(cov_rec['ok_min'], cov_rec['total_min'])})",
                    [f"서버 가동 {_mins(cov_rec['on_min'])}, 수집 공백 {len(cov_rec['gaps'])}구간",
                     f"가동 기록은 {t.year}. {t.month}. {t.day}. {t:%H:%M}부터(그 전은 기록 없음)"]))
    elif cov["known"]:
        run.append((f"제보 수집 {_mins(cov['ok_min'])}(이 달의 {pct(cov['ok_min'], cov['total_min'])})",
                    [f"서버 가동 {_mins(cov['on_min'])}, 수집 공백 {len(cov['gaps'])}구간"]))
    else:
        run.append(("서버 가동 기록 없음(가동 기록은 2026. 11. 19.부터)", []))
    run.append((f"제보 {num(sm['total'])}건 수집·판독", [f"AI 판독 {num(sm['ai'])}건, 나머지 규칙 판독", f"사진·영상 포함 {num(sm['media'])}건"]))
    run.append((f"상황판 '피해 우려' 이상 {len(lv)}곳", [f"'피해 발생 확인' 이상 {sum(1 for e in lv if e['level'] >= 3)}곳"]))
    run.append((f"사회재난 사건 알림 {len(inc)}건", ["담당자 표시: " + (", ".join(f"{k} {v}" for k, v in marks_n.most_common()) or "-")]))
    run.append((f"판독 오류 표시 {fb}건", [f"장난 의심 {sm['prank']}건, 과거 사진 의심 {sm['oldphoto']}건"]))
    blocks += [{"t": "h", "text": "운영 실적"}, {"t": "bullets", "items": run}]

    # 3. 제보 추이
    ser = [{"total": x["s"]["total"], "rel": x["s"]["rel"], "dmg": x["s"]["dmg"]} for x in daily]
    band_rows = []
    for kind in ("호우", "대설", "한파", "강풍", "폭염", "태풍", "건조"):
        vals = []
        for d in days:
            ds = day_ms(d)
            lvls = [2 if w["level"] == "경보" else 1 for w in warn["issued_rows"] if w["kind"] == kind and ds <= w["issued_at"] < ds + st.DAY]
            vals.append(max(lvls) if lvls else 0)
        if any(vals):
            band_rows.append((kind, vals))
    blocks += [{"t": "h", "text": "제보 추이"},
               {"t": "img", "png": ch.bars(ser, [str(int(d[-2:])) for d in days], None, 900, 260), "w": 1.0,
                "cap": "날짜별 제보(막대 하나 = 하루). 회색 전체, 남색 재난 관련, 주황 피해 관련"}]
    if band_rows:
        blocks.append({"t": "img", "png": ch.bands([str(int(d[-2:])) for d in days], band_rows, 900), "w": 1.0,
                       "cap": "같은 날 특보 발표(노랑 주의보, 빨강 경보). 위 그래프와 날짜 칸이 같음"})
    blocks.append({"t": "ttitle", "text": "< 근무별 비교 (주간 08~17시, 야간 17~다음 날 08시) >",
                   "parts": [" < 근무별 비교 ", "(주간 08~17시, 야간 17~다음 날 08시)", " >"]})    # 틀의 글 묶음 3개(굵게·작게·굵게)
    blocks.append({"t": "table", "head": ["근무", "전체", "재난 관련", "재난 관련 비율", "피해 관련", "피해 관련 비율"],
                   "rows": [[k + (" 08~17시" if k == "주간" else " 17~08시"), num(v["total"]), num(v["rel"]), pct(v["rel"], v["total"]),
                             num(v["dmg"]), pct(v["dmg"], v["rel"])] for k, v in shift_tot.items()],
                   "w": [20, 14, 14, 18, 14, 20], "align": "CRRRRR"})

    # 4. 유형
    rows = []
    for t in types:
        dd = max(daily, key=lambda x: x["types"].get(t["type"], 0))
        pv = prev_types.get(t["type"], 0)
        rows.append([t["type"], num(t["n"]), num(t["people"]), num(t["dmg"]), f"{t['n'] - pv:+,}" if prev_reps else "-",
                     f"{md(dd['day'])} {dd['types'].get(t['type'], 0)}건", t["regions"][0] if t["regions"] else "-"])
    blocks += [{"t": "h", "text": "유형별 분석 (재난 관련 제보)"},
               {"t": "table", "head": ["유형", "건수", "제보자", "피해 관련", "전월 대비", "가장 많은 날", "가장 많은 지역"],
                "rows": rows or [["재난 관련 제보 없음", "", "", "", "", "", ""]], "w": [12, 8, 8, 9, 10, 18, 35], "align": "LRRRRCL"}]

    # 5. 지역
    prov = defaultdict(Counter)
    for r in reps:
        if st.is_rel(r):
            p = short_prov(r.get("province") or "").strip() or "미상"
            prov[p]["rel"] += 1
            prov[p]["dmg"] += st.sev(r) >= 3
    prow = sorted(prov.items(), key=lambda kv: -kv[1]["rel"])
    blocks += [{"t": "h", "text": "지역별 분석"},
               {"t": "table", "head": ["시도", "재난 관련", "피해 관련", "비중"],
                "rows": [[p, num(v["rel"]), num(v["dmg"]), pct(v["rel"], sm["rel"])] for p, v in prow[:17]] or [["-", "", "", ""]],
                "w": [25, 25, 25, 25], "align": "CRRR"},
               {"t": "table", "head": ["순위", "시군구", "재난 관련", "제보자", "주 유형", "피해 관련"],
                "rows": [[str(k), r["region"], num(r["n"]), num(r["people"]), r["type"], num(r["dmg"])] for k, r in enumerate(regs, 1)] or [["-", "", "", "", "", ""]],
                "w": [8, 30, 15, 15, 16, 16], "align": "CLRRCR"},
               {"t": "note", "kind": "table", "text": "인구가 많은 지역일수록 제보가 많으므로 제보 수가 곧 피해 규모를 뜻하지는 않음"}]

    # 6. 제보 급증일
    sp_items: list = []
    for x in spikes:
        d = x["day"]
        ds = day_ms(d)
        rs = by_day[d]
        reg_d = st.by_region(rs, 3)
        hrs = Counter(st.kst(r["posted_at"]).hour for r in rs if st.is_rel(r)).most_common(1)
        subs = ["주요 유형: " + ", ".join(f"{k} {v}건" for k, v in x["types"].most_common(3)),
                "몰린 지역: " + (", ".join(f"{r['region']}({r['people']}명)" for r in reg_d) or "-")]
        if hrs:
            subs.append(f"가장 많은 시간: {hrs[0][0]:02d}시대({hrs[0][1]}건)")
        subs.append("같은 날 특보: " + (", ".join(x["warn_names"]) + f"({x['warn_n']}구역)" if x["warn_n"] else "없음"))
        ss = [s for s in sms if ds <= s["at"] < ds + st.DAY]
        if ss:
            subs.append(f"재난문자 {len(ss)}건: " + ", ".join(f"{k} {v}" for k, v in Counter(s["kind"] or "기타" for s in ss).most_common(3)))
        hz = [h for h in haz if ds <= h["at"] < ds + st.DAY]
        if hz:
            subs.append("지진·태풍·산사태: " + ", ".join(h["summary"] for h in hz[:2]))
        ob = st.obs_top(db, [d], 1)
        obs_txt = [f"{lab} {o[0]['name']} {o[0]['v']:g}{u}" for key, lab, u in OBS_ITEMS
                   for o in [ob.get(key) or []] if o and (key == "cold" or (o[0]["v"] or 0) > 0)]
        if obs_txt:
            subs.append("관측 최댓값: " + ", ".join(obs_txt))
        ld = [x_ for x_ in leads if ds <= x_["warn_at"] < ds + st.DAY]
        if ld:
            subs.append("특보보다 먼저 포착: " + ", ".join(f"{x_['key']} {_mins(x_['lead_min'])}" for x_ in ld[:3]))
        ratio = f"평소의 {x['s']['rel'] / median:.1f}배" if median else "평소 거의 없음"
        sp_items.append((f"{md(d)} 재난 관련 {num(x['s']['rel'])}건({ratio})", subs))
    blocks += [{"t": "h", "text": "제보 급증일 분석"},
               {"t": "bullets", "items": sp_items or [(f"제보 급증일 없음(재난 관련이 평소 {median}건의 2배 이상이고 10건 이상인 날)", [])]},
               {"t": "note", "text": f"제보 급증일: 재난 관련 제보가 이 달 하루 중앙값({median}건)의 2배 이상이고 10건 이상인 날(많은 순 5일)"}]

    # 7. 공식 자료와 비교
    blocks += [{"t": "h", "text": "공식 자료와 비교"},
               {"t": "bullets", "items": [(f"특보 발표 지역 중 같은 종류 제보가 있던 곳 {pct(hit, tot_w)}",
                                           [f"특보 발표 {tot_w}건(지역·특보·날짜 기준) 중 {hit}건"])]}]
    if leads:
        blocks.append({"t": "note", "kind": "desc", "text": "특보보다 먼저 포착한 사례: 특보가 발표된 지역에서 같은 종류의 첫 제보(심각도 2 이상, 체감 언급 제외)가 발표보다 10분 이상 앞선 경우(발표 6시간 전 이내 제보만)"})
        blocks.append({"t": "table", "head": ["지역", "특보", "특보 발표", "첫 제보", "앞선 시간"],
                       "rows": [[x["key"], x["warn"], st.mdhm(x["warn_at"]), st.mdhm(x["first"]), _mins(x["lead_min"])]
                                for x in sorted(leads, key=lambda x: -x["lead_min"])[:10]],
                       "w": [22, 18, 20, 20, 20], "align": "LCCCR"})
    if blind:
        blocks.append({"t": "note", "kind": "desc", "text": "특보 없이 제보가 몰린 사례: 같은 날 같은 시군구에서 같은 계열 재난 제보자(심각도 2 이상, 체감 언급 제외) 3명 이상인데 그 지역·시도에 해당 계열 특보 발표가 없던 경우"})
        blocks.append({"t": "table", "head": ["날짜", "시군구", "계열", "제보자", "같은 날 특보"],
                       "rows": [[md(b["day"]), b["region"], b["fam"], f"{b['people']}명", "없음"] for b in blind[:10]],
                       "w": [16, 30, 14, 14, 26], "align": "CLCRC"})
    sk = Counter(s["kind"] or "기타" for s in sms)
    blocks.append({"t": "note", "kind": "desc", "text": f"긴급재난문자 구분별 건수(시험 발송 제외, 모두 {len(sms)}건)"})
    blocks.append({"t": "table", "head": ["재난문자 구분", "건수", "비중"],
                   "rows": [[k, num(v), pct(v, len(sms))] for k, v in sk.most_common(10)] or [["재난문자 기록 없음", "", ""]],
                   "w": [40, 30, 30], "align": "CRR"})

    # 8. 부록
    arow = []
    for x in daily:
        c = x["cov"]
        arow.append([md(x["day"]), num(x["s"]["total"]), num(x["s"]["rel"]), num(x["s"]["dmg"]), x["top"],
                     num(x["warn_n"]), num(x["sms_n"]), pct(c["ok_min"], c["total_min"]) if c and c["known"] else "-"])
    blocks.append({"t": "note", "kind": "basis", "text":
                   "[기준] 제보톡 공개 게시물 자동 집계(담당자 확인 전). 재난 관련·유형·심각도는 자동 판독 결과로 오차가 있을 수 있음. "
                   "피해 관련은 심각도 3(국지 피해 우려) 이상. 제보자는 같은 사람을 1명으로 셈. 특보 발표 수는 구역 단위. "
                   "수집률은 그날 제보 수집이 된 시간 비율(-는 기록 없음). 시험 발송 재난문자 제외. 제보 원문·작성자 정보는 싣지 않음."})
    # 기준 설명은 부록 앞에 (부록 표 뒤에 두면 마지막 쪽에 혼자 남는다). 부록은 새 쪽 '붙임 | 일자별 현황' 머리 + 표 + 표 아래 오른쪽 설명
    blocks += [{"t": "break"}, {"t": "annex", "label": "붙임", "text": "일자별 현황"},
               {"t": "table", "head": ["날짜", "전체", "재난 관련", "피해 관련", "주요 유형", "특보 발표", "재난문자", "수집률"],
                "rows": arow, "w": [14, 11, 12, 12, 14, 12, 12, 13], "align": "CRRRCRRR"},
               {"t": "note", "kind": "annex", "text": "(수집률: 그날 제보 수집이 된 시간 비율, - 는 기록 없음)"}]
    return {"title": title, "file_stem": f"{month}_월보", "blocks": blocks,
            "stats": {"summary": sm, "spikes": [x["day"] for x in spikes], "leads": len(leads), "blind": len(blind)}}
