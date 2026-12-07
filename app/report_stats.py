"""통계 보고서의 숫자를 DB 에서 계산한다 (근무별·월별 보고서가 같이 쓴다). 읽기만 하고 아무것도 고치지 않는다.

용어 (보고서 맨 아래 '기준'에도 같은 말로 적는다)
  - 전체 제보: 제보톡에서 수집한 글 전부 (일상 글 포함, 상황판 수동 입력·시연 제보 제외)
  - 재난 관련: 판독 결과 재난과 관련 있다고 본 제보 (relevant)
  - 피해 관련: 재난 관련 중 심각도 3 이상 (국지 피해 우려 이상)
  - 체감 언급: "춥다·바람 분다"처럼 피해 없이 날씨를 느낀 대로 말한 제보
  - 제보자: 같은 사람이 여러 번 올려도 1명 (작성자 식별값을 되돌릴 수 없게 바꾼 값으로 센다)
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from .incidents import build_incidents
from .official import WARNING_MAP, parse_details

KST = timezone(timedelta(hours=9))
HOUR = 3600000
DAY = 24 * HOUR
LEVEL_WORD = ["몰린 제보 없음", "제보가 모임", "피해 우려", "피해 발생 확인", "생명 위협 확인"]   # 상황판 범례와 같은 이름
SHIFTS = {"주간": (8, 17), "야간": (17, 32)}          # 시작·끝 시각 (32 = 다음 날 08시)
TEST_SMS = ("(TEST", "TEST ALERT", "시험 발송", "훈련 문자")


def kst(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, KST)


def hm(ms: float) -> str:
    return kst(ms).strftime("%H:%M")


def mdhm(ms: float) -> str:
    return kst(ms).strftime("%m/%d %H:%M")


def shift_range(day: str, shift: str) -> tuple[float, float]:
    """('2026-11-20', '야간') → (11/20 17:00, 11/21 08:00) epoch ms."""
    d = datetime.fromisoformat(day).replace(tzinfo=KST)
    a, b = SHIFTS[shift]
    return (d + timedelta(hours=a)).timestamp() * 1000, (d + timedelta(hours=b)).timestamp() * 1000


def month_range(month: str) -> tuple[float, float]:
    """'2026-11' → (11/01 00:00, 12/01 00:00) epoch ms. 월보의 하루는 0~24시로 센다."""
    y, m = (int(x) for x in month.split("-"))
    a = datetime(y, m, 1, tzinfo=KST)
    b = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=KST)
    return a.timestamp() * 1000, b.timestamp() * 1000


def short_region(name: str) -> str:
    return name or "지역 미상"


# ── 제보 ──
def load_reports(db, start: float, end: float) -> list[dict]:
    rows = db._all("SELECT id, region, province, lat, lon, posted_at, analysis, analyzer, media, author, origin, status "
                   "FROM reports WHERE posted_at>=? AND posted_at<? ORDER BY posted_at", (start, end))
    out = []
    for r in rows:
        if r.get("origin") not in (None, "", "collector"):
            continue                                   # 수동 입력·시연 제보는 통계에서 뺀다
        r["analysis"] = json.loads(r["analysis"]) if r.get("analysis") else None
        r["media"] = json.loads(r.get("media") or "[]")
        out.append(r)
    return out


def _who(r: dict) -> str:
    return r.get("author") or f"#{r['id']}"


def is_rel(r: dict) -> bool:
    a = r.get("analysis") or {}
    return bool(a.get("relevant"))


def is_signal(r: dict) -> bool:
    """현장 신호로 볼 만한 제보: 재난 관련이고 심각도 2 이상, 체감 언급("춥다"·"바람 분다")이 아닌 것.
    특보보다 먼저 포착·특보 없이 몰린 사례처럼 '실제 상황'을 말할 때는 이것만 센다."""
    a = r.get("analysis") or {}
    return bool(a.get("relevant")) and int(a.get("severity") or 0) >= 2 and "체감언급" not in (a.get("flags") or [])


def sev(r: dict) -> int:
    return int((r.get("analysis") or {}).get("severity") or 0)


def dtype(r: dict) -> str:
    return (r.get("analysis") or {}).get("disaster_type") or "기타"


def report_summary(reps: list[dict]) -> dict:
    rel = [r for r in reps if is_rel(r)]
    dmg = [r for r in rel if sev(r) >= 3]
    flags = Counter(f for r in reps for f in ((r.get("analysis") or {}).get("flags") or []))
    return {
        "total": len(reps), "people_total": len({_who(r) for r in reps}),
        "rel": len(rel), "rel_people": len({_who(r) for r in rel}),
        "dmg": len(dmg), "dmg_people": len({_who(r) for r in dmg}),
        "feel": sum(1 for r in rel if "체감언급" in ((r.get("analysis") or {}).get("flags") or [])),
        "media": sum(1 for r in reps if r.get("media")),
        "ai": sum(1 for r in reps if r.get("analyzer") == "external"),
        "pending": sum(1 for r in reps if r.get("status") != "done"),
        "prank": flags.get("장난제보의심", 0), "oldphoto": flags.get("과거사진의심", 0),
    }


def by_type(reps: list[dict]) -> list[dict]:
    g: dict = defaultdict(list)
    for r in reps:
        if is_rel(r):
            g[dtype(r)].append(r)
    out = []
    for t, rs in g.items():
        regs = Counter(r["region"] for r in rs)
        out.append({"type": t, "n": len(rs), "people": len({_who(r) for r in rs}), "dmg": sum(1 for r in rs if sev(r) >= 3),
                    "max_sev": max(sev(r) for r in rs), "first": rs[0]["posted_at"], "last": rs[-1]["posted_at"],
                    "regions": [n for n, _ in regs.most_common(3)]})
    return sorted(out, key=lambda x: (-x["n"], x["type"]))


def by_region(reps: list[dict], limit: int = 10) -> list[dict]:
    g: dict = defaultdict(list)
    for r in reps:
        if is_rel(r):
            g[r["region"]].append(r)
    out = []
    for name, rs in g.items():
        types = Counter(dtype(r) for r in rs)
        out.append({"region": short_region(name), "n": len(rs), "people": len({_who(r) for r in rs}),
                    "dmg": sum(1 for r in rs if sev(r) >= 3), "max_sev": max(sev(r) for r in rs),
                    "type": types.most_common(1)[0][0], "types": dict(types), "first": rs[0]["posted_at"], "province": rs[0].get("province") or ""})
    out.sort(key=lambda x: (-x["people"], -x["n"], -x["max_sev"]))
    return out[:limit]


def series(reps: list[dict], start: float, end: float, step: float = HOUR) -> list[dict]:
    """step 간격 구간별 전체·재난 관련·피해 관련 건수."""
    n = max(1, int(round((end - start) / step)))
    out = [{"at": start + i * step, "total": 0, "rel": 0, "dmg": 0} for i in range(n)]
    for r in reps:
        i = int((r["posted_at"] - start) // step)
        if 0 <= i < n:
            out[i]["total"] += 1
            if is_rel(r):
                out[i]["rel"] += 1
                out[i]["dmg"] += sev(r) >= 3
    return out


# ── 상황판 판정 ──
def level_events(db, start: float, end: float) -> list[dict]:
    """새 기준 색이 '피해 우려' 이상으로 올라간 때 (지역마다 그 구간에서 가장 높았던 색과 처음 오른 시각)."""
    rows = db._all("SELECT at, region, new_level, family, reason FROM level_shadow WHERE at>=? AND at<? ORDER BY at", (start, end))
    best: dict = {}
    for r in rows:
        lv = int(r["new_level"] or 0)
        if lv < 2:
            continue
        b = best.get(r["region"])
        if not b or lv > b["level"]:
            best[r["region"]] = {"region": r["region"], "level": lv, "word": LEVEL_WORD[lv], "at": r["at"], "family": r["family"] or "",
                                 "reason": r["reason"] or "", "first": b["first"] if b else r["at"]}
    return sorted(best.values(), key=lambda x: (-x["level"], x["at"]))


def incident_list(db, reps: list[dict], start: float, end: float, cfg: dict) -> list[dict]:
    inc = (cfg or {}).get("incidents", {})
    marks: dict = {}
    for m in db._all("SELECT * FROM incident_marks WHERE at < ? ORDER BY id", (end + 6 * HOUR,)):   # 근무 뒤 조금 늦게 단 표시까지
        if m["status"] == "reset":
            marks.pop(m["key"], None)
        else:
            marks[m["key"]] = m
    done = [r for r in reps if r.get("status") == "done" and r.get("analysis")]
    out = build_incidents(done, marks, end, (end - start) / HOUR + 0.01, inc.get("gap_min", 180), inc.get("min_severity", 2))
    return sorted(({"key": i["key"], "type": i["type"], "region": i["region"], "first": i["first_at"], "severity": i["severity"],
                    "people": i["people"], "count": i["count"], "status": i["status"] or "미표시", "title": i["summary"],
                    "credibility": i["credibility"]} for i in out), key=lambda x: x["first"])


def feedback_count(db, start: float, end: float) -> int:
    return int(db._all("SELECT COUNT(*) AS n FROM report_feedback WHERE at>=? AND at<? AND label!='reset'", (start, end))[0]["n"])


# ── 공식 자료 ──
def warnings(db, start: float, end: float) -> dict:
    """구간 안의 특보 발표·해제와, 구간이 끝날 때 발효 중이던 특보."""
    from .records import kma_ms
    rows = db._all("SELECT * FROM warn_log WHERE at>=? AND at<? AND cancel=0 ORDER BY at", (start, end))
    for r in rows:                                     # at = 발효 시각(없으면 발표 시각), issued_at = 기상청이 발표한 시각
        r["issued_at"] = kma_ms(r["tm_fc"]) or r["at"]
    issued = [r for r in rows if r["cmd_name"] in ("발표", "변경발표") and r["kind"] not in ("풍랑", "폭풍해일", "지진해일")]
    lifted = [r for r in rows if r["cmd_name"] in ("해제", "변경해제") and r["kind"] not in ("풍랑", "폭풍해일", "지진해일")]
    sea = [r for r in rows if r["kind"] in ("풍랑", "폭풍해일", "지진해일")]
    # 끝날 때 발효 중: 그 전 7일치 발표·해제를 시간순으로 따라간다 (서버가 화면에 쓰는 계산과 같다)
    past = db._all("SELECT * FROM warn_log WHERE tm_fc>=? AND at<? ORDER BY tm_fc, tm_seq",
                   (int(kst(start - 7 * DAY).strftime("%Y%m%d%H%M")), end))
    items = [{"areaCode": r["area_code"], "areaName": r["area_name"], "warnVar": r["warn_var"], "command": r["command"],
              "warnStress": 1 if r["level"] == "경보" else 0, "tmFc": r["tm_fc"], "tmSeq": r["tm_seq"], "cancel": r["cancel"],
              "startTime": r["start_time"]} for r in past]
    active = [d for d in parse_details(items) if not d["ref"]]

    def group(rs):
        g: dict = defaultdict(list)
        for r in rs:
            g[r["kind"] + r["level"]].append(r)
        return [{"name": k, "n": len(v), "areas": sorted({x["area_name"] or x["key"] for x in v}), "first": min(x["issued_at"] for x in v),
                 "keys": sorted({x["key"] for x in v if x["key"]})}
                for k, v in sorted(g.items(), key=lambda kv: kv[1][0]["at"])]
    act: dict = defaultdict(set)
    for d in active:
        act[d["name"]].add(d["area"])
    return {"issued": group(issued), "lifted": group(lifted), "sea_n": len(sea), "rows": rows, "issued_rows": issued,
            "active": [{"name": k, "areas": sorted(v)} for k, v in sorted(act.items())],
            "active_keys": sorted({(d["key"], d["name"]) for d in active})}


def sms_list(db, start: float, end: float) -> list[dict]:
    rows = db._all("SELECT * FROM sms_log WHERE at>=? AND at<? ORDER BY at", (start, end))
    return [r for r in rows if not any(t in (r["text"] or "") for t in TEST_SMS)]


def hazard_list(db, start: float, end: float) -> list[dict]:
    rows = db._all("SELECT * FROM hazard_log WHERE at>=? AND at<? ORDER BY at", (start, end))
    out = []
    for r in rows:
        d = json.loads(r["data"] or "{}")
        if r["kind"] == "지진" and d.get("foreign"):
            continue                                   # 국외 지진은 빼고 국내만
        out.append(r)
    return out


def obs_top(db, days: list[str], n: int = 5) -> dict:
    """그 날들의 관측 최댓값 상위 관측소 (강수·순간풍속·최저기온·최고기온·적설)."""
    if not days:
        return {}
    q = ",".join("?" * len(days))
    out = {}
    for key, col, order, src in (("rain", "rain_day", "DESC", "aws"), ("rain1h", "rain_1h", "DESC", "aws"), ("gust", "gust", "DESC", "aws"),
                                 ("cold", "ta_min", "ASC", "aws"), ("hot", "ta_max", "DESC", "aws"), ("snow", "snow", "DESC", "snow")):
        rows = db._all(f"SELECT day, name, stn, {col} AS v FROM obs_daily WHERE src=? AND day IN ({q}) AND {col} IS NOT NULL "
                       f"AND name!='' ORDER BY {col} {order} LIMIT ?", (src, *days, n))
        out[key] = rows
    return out


def coverage(db, start: float, end: float) -> dict:
    """구간 중 서버가 켜져 있던 시간과 제보 수집이 된 시간(분), 수집이 안 된 빈 시간 목록."""
    segs = db._all("SELECT * FROM uptime WHERE end_at>=? AND start_at<? ORDER BY start_at", (start - 2 * 60000, end))
    if not segs:
        return {"known": False, "on_min": 0, "ok_min": 0, "total_min": (end - start) / 60000, "gaps": []}
    on, ok, covered = 0.0, 0.0, []
    for s in segs:
        a, b = max(start, s["start_at"]), min(end, s["end_at"] + 60000)     # 마지막 기록 뒤 1분까지는 켜져 있었다고 본다
        if b <= a:
            continue
        on += b - a
        if s["collect_ok"]:
            ok += b - a
            covered.append((a, b))
    gaps, cur = [], start
    for a, b in sorted(covered):
        if a - cur >= 10 * 60000:
            gaps.append((cur, a))
        cur = max(cur, b)
    if end - cur >= 10 * 60000:
        gaps.append((cur, end))
    return {"known": True, "on_min": on / 60000, "ok_min": ok / 60000, "total_min": (end - start) / 60000, "gaps": gaps}


# ── 비교·해석에 쓰는 값 ──
def baseline(db, start: float, end: float, k: int = 7) -> dict:
    """직전 k번의 같은 근무(같은 시간대) 평균. 집계가 없던 회차(제보 0건)는 평균에서 뺀다."""
    tot, rel, types, used = 0, 0, Counter(), 0
    for i in range(1, k + 1):
        reps = load_reports(db, start - i * DAY, end - i * DAY)
        if not reps:
            continue
        used += 1
        tot += len(reps)
        rr = [r for r in reps if is_rel(r)]
        rel += len(rr)
        types.update(dtype(r) for r in rr)
    if not used:
        return {"n": 0}
    return {"n": used, "total": tot / used, "rel": rel / used, "types": {t: c / used for t, c in types.items()}}


def lead_times(reps: list[dict], warn: dict) -> list[dict]:
    """특보가 발표된 지역에서 같은 종류의 첫 제보가 특보보다 앞섰는지 (앞서면 양수 분)."""
    out = []
    seen = set()
    for w in warn["issued_rows"]:
        name = w["kind"] + w["level"]
        types = set((WARNING_MAP.get(name) or ([], 0))[0])
        key = w["key"]
        if not types or not key or (key, name) in seen:
            continue
        seen.add((key, name))
        t = w.get("issued_at") or w["at"]              # 발효 시각이 아니라 발표 시각과 비교한다 (공식 정보가 나온 때)
        rs = [r for r in reps if is_signal(r) and dtype(r) in types and (r["region"] == key or r.get("province") == key)
              and t - 6 * HOUR <= r["posted_at"]]
        if not rs:
            continue
        first = min(r["posted_at"] for r in rs)
        out.append({"key": key, "warn": name, "warn_at": t, "first": first, "lead_min": round((t - first) / 60000)})
    return sorted(out, key=lambda x: -x["lead_min"])


def rising(reps: list[dict], end: float) -> list[dict]:
    """끝나기 전 1시간에 재난 관련 제보자가 2명 이상이고 그 전 1시간보다 늘어난 지역 (다음 근무자가 이어서 볼 곳)."""
    last = defaultdict(set)
    prev = defaultdict(set)
    for r in reps:
        if not is_rel(r):
            continue
        if end - HOUR <= r["posted_at"] < end:
            last[r["region"]].add(_who(r))
        elif end - 2 * HOUR <= r["posted_at"] < end - HOUR:
            prev[r["region"]].add(_who(r))
    out = [{"region": k, "now": len(v), "before": len(prev.get(k, ()))} for k, v in last.items() if len(v) >= 2 and len(v) > len(prev.get(k, ()))]
    return sorted(out, key=lambda x: -x["now"])
