"""새 단계 기준 (제보 1~4단계): 점수를 더하지 않고 '무엇이 확인됐나'로 단계를 정한다.

  제보 1단계 · 지켜볼 것  : 심각도 2 이상 제보자 2명 / 심각도 3 이상 1명 / (맞는 특보 지역) 체감 언급 포함 4명
  제보 2단계 · 확인 시작  : 심각도 2 이상 제보자 3명(30분 안) / 심각도 3 이상 제보자 2명 / 심각도 4 이상 1명
  제보 3단계 · 대응 판단  : 심각도 4 이상 제보자 2명 / 심각도 4 이상 1명 + 사진 확인(사진 심각도 4 이상) / 심각도 5 1명
  제보 4단계 · 즉시 대응  : 심각도 5 제보자 2명 / 심각도 5 1명 + 사진 확인(사진 심각도 5) + (맞는 특보 또는 공식 재난문자)

- 제보자는 서로 다른 사람 수. 같은 사람이 여러 번 올리면 1명. 신뢰도가 낮거나(0.4 미만) 전해 들은 말·장난·과거 사진 의심은 0.5명.
- 증거로 남는 시간: 심각도 1~2 는 30분, 심각도 3 이상(피해 관련)은 90분.
- 특보는 점수를 더하지 않고 같은 계열의 문턱만 한 명씩 낮춘다: 맞는 특보(주의보·경보)가 있으면 2단계의 '심각도 2 이상 3명'이 2명으로,
  경보면 2단계의 '심각도 3 이상 2명'도 1명으로. 3·4단계는 반드시 제보·사진으로 확인돼야 한다.
- 2026-11-05 사용자와 다시 정함: 제보톡은 한 지역에 30분 안 제보자가 많이 모이지 않는다(16일 기록에서 3명 이상 3번, 10명 이상 0번).
  그래서 1단계를 3명→2명으로 낮추고, 심각도 2 이상 3명이 모이면(갑작스러운 폭우처럼) 2단계 '확인 시작'으로 올린다.
- 3·4단계는 증거 시간이 끝나도 한꺼번에 사라지지 않고 일정 시간(기본 30분)마다 한 단계씩 내린다 (apply_step_down).
- 유형은 계열로 묶는다 (물·바람·추위·더위·지진·기타). 태풍 특보가 있으면 물과 바람을 '태풍' 하나로 합친다.
- 사회재난(화재·사고 등)은 사건 알림에서 다루므로 여기서는 보지 않는다.
"""
import re

from . import relay
from .analyzer import rules as _rules
from .external import region_level
from .incidents import SOCIAL
from .scoring import _resolve_weak

LEVEL_NAMES = ["기준 미만", "제보 1단계", "제보 2단계", "제보 3단계", "제보 4단계"]
LEVEL_MEANS = ["", "지켜볼 것", "확인 시작", "대응 판단", "즉시 대응"]
SEV_WORD = {1: "일상적 날씨", 2: "불편 수준", 3: "국지 피해 우려", 4: "피해 발생", 5: "생명 위협"}

FAMILIES = {"물": ("호우", "침수", "하천범람", "산사태"), "바람": ("강풍", "태풍"), "추위": ("한파", "대설"),
            "더위": ("폭염",), "지진": ("지진",), "기타": ("기타",)}
FAMILY_OF = {t: f for f, ts in FAMILIES.items() for t in ts}
TYPHOON = "태풍(비·바람)"
# 공식 재난문자가 이 계열의 일을 말하는지 (4단계 확인용)
SMS_WORDS = {"물": "호우|침수|홍수|범람|하천|산사태|급류|저지대", "바람": "강풍|태풍|돌풍", "추위": "한파|대설|폭설|동파|결빙",
             "더위": "폭염|열사병|온열", "지진": "지진", TYPHOON: "태풍|호우|강풍|침수|범람|산사태"}
LOW_CRED_FLAGS = re.compile(r"전언|장난|허위|과거|재업로드|합성|질문형|정보부족")
BAD_PHOTO_FLAGS = re.compile(r"과거|재업로드|합성|장난|허위")

# photo_guard: 사진 판독만으로 단계를 올리는 것을 막는다. 사진 심각도가 media_min 이상인 제보라도
#   · 글에 피해 내용이 없거나(글만 본 심각도 text_max 이하) · 판독 신뢰도가 conf_below 미만이면
# 단계를 올리지 않고(그 제보의 심각도를 글 기준으로 묶고 사진은 쓰지 않음) '사람 확인 필요'로 표시한다.
# 사진 판독으로 3단계가 되려면 글에도 피해 내용이 있고 신뢰도가 conf_below 이상이어야 한다. 글을 모르면(글이 없으면) 보호하지 않는다.
# (2026-11-16 강릉: 창유리에 비친 실내+파도 사진을 침수 심각도 4로 읽은 사례)
PHOTO_GUARD = {"enabled": True, "text_max": 2, "media_min": 4, "conf_below": 0.8}
DEFAULTS = {"low_window_min": 30, "high_window_min": 90, "low_cred_conf": 0.4, "low_cred_weight": 0.5, "sms_window_min": 120,
            "photo_guard": PHOTO_GUARD}
EPS = 1e-9


def _fmt_n(n: float) -> str:
    return f"{int(n)}" if abs(n - round(n)) < EPS else f"{n:g}"


def _official(official: dict, name: str, province: str) -> dict | None:
    return official.get(name) or official.get(province)


def _typhoon_mode(off: dict | None) -> bool:
    return bool(off) and "태풍" in off["name"]


def family_of(dtype: str, typhoon: bool) -> str | None:
    fam = FAMILY_OF.get(dtype)
    if fam in ("물", "바람") and typhoon:
        return TYPHOON
    return fam


def official_strength(off: dict | None, family: str) -> int:
    """이 계열에 맞는 특보가 있으면 1(주의보) 또는 2(경보), 없으면 0."""
    if not off:
        return 0
    fams = {family_of(t, _typhoon_mode(off)) for t in off["types"]}
    if family not in fams:
        return 0
    return 2 if "경보" in off["name"] else 1


def sms_confirms(name: str, province: str, family: str, sms: list[dict] | None, now: float, window_min: float) -> bool:
    """같은 지역(시군구 또는 시도 전체)에 이 계열의 공식 재난문자가 최근에 나갔는가."""
    words = SMS_WORDS.get(family)
    if not sms or not words:
        return False
    inc = {"region": name, "province": province}
    for m in sms:
        if now - m["at"] > window_min * 60000:
            continue
        if region_level(inc, m.get("regions", "")) and re.search(words, (m.get("kind") or "") + " " + (m.get("text") or "")):
            return True
    return False


def _family_level(people: dict, photo: int, strength: int, off: dict | None, sms_ok: bool) -> tuple[int, str, dict]:
    """한 계열의 증거 → (단계, 사유, 심각도별 제보자 수)."""
    def n(k):  # 심각도 k 이상을 말한 제보자 수 (사람마다 그 조건을 만족하는 가장 믿을 만한 제보 1건의 무게)
        return sum(max((w for s, w, *_ in reps if s >= k), default=0.0) for reps in people.values())
    c = {k: n(k) for k in (1, 2, 3, 4, 5)}
    offn = off["name"] if off else ""
    has = lambda k, need: c[k] + EPS >= need
    # 4단계 · 즉시 대응
    if has(5, 2):
        return 4, f"생명 위협(심각도 5) 제보자 {_fmt_n(c[5])}명", c
    if has(5, 1) and photo >= 5 and (strength or sms_ok):
        why = offn if strength else "공식 재난문자"
        return 4, f"생명 위협 제보 1명 + 사진으로 확인(사진 심각도 5) + {why}", c
    # 3단계 · 대응 판단
    if has(4, 2):
        return 3, f"피해 발생(심각도 4 이상) 제보자 {_fmt_n(c[4])}명", c
    if has(4, 1) and photo >= 4:
        return 3, "피해 발생(심각도 4 이상) 제보 1명 + 사진으로 확인(사진 심각도 4 이상)", c
    if has(5, 1):
        return 3, "생명 위협(심각도 5) 제보 1명 — 두 번째 확인 전", c
    # 2단계 · 확인 시작
    need3 = 1 if strength >= 2 else 2
    if has(3, need3):
        eased = f" · {offn} 지역이라 1명으로 완화" if need3 == 1 and not has(3, 2) else ""
        return 2, f"국지 피해 우려(심각도 3 이상) 제보자 {_fmt_n(c[3])}명{eased}", c
    if has(4, 1):
        return 2, "피해 발생(심각도 4 이상) 제보 1명 — 교차 확인 전", c
    need2b = 2 if strength >= 1 else 3
    if has(2, need2b):     # 갑작스러운 폭우처럼 여러 사람이 30분 안에 같은 일을 알림 (심각도 1~2 는 30분만 증거로 남는다)
        eased = f" · {offn} 지역이라 2명으로 완화" if need2b == 2 and not has(2, 3) else ""
        return 2, f"불편 수준 이상(심각도 2 이상) 제보자 {_fmt_n(c[2])}명이 30분 안에 같은 일을 알림{eased}", c
    # 1단계 · 지켜볼 것
    if has(2, 2):
        return 1, f"불편 수준 이상(심각도 2 이상) 제보자 {_fmt_n(c[2])}명", c
    if has(3, 1):
        return 1, "국지 피해 우려(심각도 3 이상) 제보 1명", c
    if strength and has(1, 4):
        return 1, f"{offn} 지역에서 날씨·체감 언급 제보자 {_fmt_n(c[1])}명", c
    return 0, "색 기준에 못 미침", c


S2, S3, S4, S5 = "불편 수준 이상(심각도 2 이상)", "국지 피해 우려(심각도 3 이상)", "피해 발생(심각도 4 이상)", "생명 위협(심각도 5)"


def _need(k: int, need: float, label: str, c: dict) -> dict:
    have = float(c.get(k, 0.0))
    more = max(0.0, need - have)
    return {"cond": f"{label} 제보자 {_fmt_n(need)}명",
            "now": f"지금 {_fmt_n(round(have, 2))}명" + (f" ({_fmt_n(round(more, 2))}명 더)" if more > EPS else "")}


def next_conditions(level: int, c: dict, photo: int, strength: int, sms_ok: bool = False) -> list[dict]:
    """다음 단계가 되려면 무엇이 더 확인돼야 하는지 (_family_level 과 같은 문턱). 이 가운데 하나만 맞으면 된다.
    [{"cond": 조건, "now": 지금 상태}, ...] — 4단계면 빈 목록."""
    if level >= 4:
        return []
    if level == 0:
        out = [_need(2, 2, S2, c), _need(3, 1, S3, c)]
        if strength:
            out.append(_need(1, 4, "특보 지역의 날씨·체감 언급", c))
        return out
    if level == 1:
        return [_need(2, 2 if strength >= 1 else 3, S2, c) | {"cond": f"{S2} 제보자 {2 if strength >= 1 else 3}명 (30분 안)"},
                _need(3, 1 if strength >= 2 else 2, S3, c), _need(4, 1, S4, c)]
    if level == 2:
        ph = "사진 확인됨" if photo >= 4 else "사진 확인 없음"
        return [_need(4, 2, S4, c),
                {"cond": f"{S4} 제보 1명 + 사진 확인(사진 심각도 4 이상)", "now": f"지금 {_fmt_n(round(float(c.get(4, 0)), 2))}명 · {ph}"},
                _need(5, 1, S5, c)]
    ph = "사진 확인됨" if photo >= 5 else "사진 확인 없음"
    ok = "특보·재난문자 있음" if (strength or sms_ok) else "같은 종류 특보·재난문자 없음"
    return [_need(5, 2, S5, c),
            {"cond": f"{S5} 제보 1명 + 사진 확인(사진 심각도 5) + 같은 종류 특보 또는 공식 재난문자",
             "now": f"지금 {_fmt_n(round(float(c.get(5, 0)), 2))}명 · {ph} · {ok}"}]


NO_CROWD = {"people": 0, "window": 0, "label": "몰린 제보 없음"}


def crowd_of(ppl: dict, low_win: float, high_win: float) -> dict:
    """화면에 '단계' 대신 보여 줄 몰림: 서로 다른 제보자 수와 그 제보들이 들어온 시간창 ("최근 30분 제보자 3명").
    심각도 1~2 는 30분만 증거로 남으므로 보통 '최근 30분', 30분보다 오래된 피해 제보(심각도 3 이상)가 섞이면 '최근 90분'.
    제보자 수는 실제 사람 수다 (신뢰도가 낮아 단계 계산에서 0.5명으로 센 사람도 여기서는 1명)."""
    if not ppl:
        return NO_CROWD
    oldest = max((t[2] for reps in ppl.values() for t in reps if len(t) > 2), default=0.0)
    win = low_win if oldest <= low_win + EPS else high_win
    n = len(ppl)
    return {"people": n, "window": win, "label": f"최근 {win:g}분 제보자 {n}명"}


def text_severity(r: dict) -> int | None:
    """글만 본 심각도. AI 판독이 text_severity 를 적어 주면 그것을, 없으면 글 키워드 규칙(사진은 못 봄)으로 가늠한다. 글이 없으면 None(모름)."""
    a = r.get("analysis") or {}
    if a.get("text_severity") is not None:
        return int(a["text_severity"])
    t = (r.get("text") or "").strip()
    if not t:
        return None
    try:
        return int(_rules.analyze({"text": t, "media": []}).get("severity") or 0)
    except Exception:
        return None


def evaluate_region(name: str, province: str, reports: list[dict], official: dict, now: float,
                    cfg: dict | None = None, sms: list[dict] | None = None) -> dict:
    p = {**DEFAULTS, **(cfg or {})}
    pg = {**PHOTO_GUARD, **(p.get("photo_guard") or {})}
    off = _official(official, name, province)
    typhoon = _typhoon_mode(off)
    review: dict[str, list] = {}       # 계열 → 사람 확인이 필요한 사진 단독 제보들
    people: dict[str, dict] = {}       # 계열 → 제보자 → [(심각도, 무게, 지난 분, 제보 번호), ...]
    photo: dict[str, int] = {}         # 계열 → 사진 심각도 최댓값 (의심 사진 제외)
    used: dict = {}                    # 판정에 쓴 제보: 번호 → {계열 f, 0.5명으로 셌나 low, 같은 사람의 다른 제보와 합쳐 셌나 dup} (제보 목록 표시용)
    relayed: dict[str, int] = {}       # 계열 → 옮겨 적은 글(공식 안내·재난문자·뉴스) 수: 제보자 수에 넣지 않는다 (상황실이 이미 아는 내용)
    for r in reports:
        a = r.get("analysis")
        if r.get("status") != "done" or not a or not a.get("relevant") or a.get("disaster_type") in SOCIAL:
            continue
        r = _resolve_weak(r, off)      # 체감 언급은 맞는 특보가 있을 때만, 그 특보 쪽 유형으로
        if not r:
            continue
        a = r["analysis"]
        fam = family_of(a["disaster_type"], typhoon)
        if not fam:
            continue
        sev = int(a.get("severity") or 0)
        age = (now - r["posted_at"]) / 60000
        if sev <= 0 or age < -1 or age > (p["high_window_min"] if sev >= 3 else p["low_window_min"]):
            continue
        if relay.is_relayed(a):
            used[r.get("id")] = {"f": fam, "relay": True}
            relayed[fam] = relayed.get(fam, 0) + 1
            continue
        flags = " ".join(a.get("flags") or [])
        ms = int(a.get("media_severity") or 0)
        guarded = False
        if pg["enabled"] and r.get("media") and ms >= pg["media_min"]:
            ts = text_severity(r)
            conf = float(a.get("confidence") or 0)
            why = ([] if ts is None else (["text"] if ts <= pg["text_max"] else [])) + (["conf"] if ts is not None and conf < pg["conf_below"] else [])
            if why:                                           # 사진 판독만 심각하다: 글에 피해 내용이 없거나 신뢰가 낮다 → 자동으로 올리지 않는다
                guarded = True
                sev = min(sev, max(ts, int(pg["text_max"])))   # 심각도는 글 기준으로 묶는다 (글이 심각하면 그 심각도까지는 인정)
                review.setdefault(fam, []).append({"id": r.get("id"), "text_sev": ts, "media_sev": ms, "conf": round(conf, 2), "why": why})
        # 체감 언급은 일부러 낮은 신뢰도(0.35)로 남긴 약한 신호라 0.5명 감점을 하지 않는다 (특보 지역 4명 규칙이 그대로 4명이 되게)
        low = "체감언급" not in flags and ((a.get("confidence") or 0) < p["low_cred_conf"] or bool(LOW_CRED_FLAGS.search(flags)))
        who = r.get("author") or f"#{r['id']}"
        people.setdefault(fam, {}).setdefault(who, []).append((sev, p["low_cred_weight"] if low else 1.0, age, r.get("id")))
        used[r.get("id")] = {"f": fam, "low": bool(low)}
        if guarded:
            used[r.get("id")]["review"] = True
        if r.get("media") and ms and not guarded and not BAD_PHOTO_FLAGS.search(flags) and age <= p["high_window_min"]:
            photo[fam] = max(photo.get(fam, 0), ms)
    best = {"level": 0, "family": "", "reason": f"지금 반영할 제보 없음 (심각도 1~2는 {p['low_window_min']:g}분, 3 이상은 {p['high_window_min']:g}분까지 반영)",
            "counts": {}, "official": "", "lowered": False, "photo": 0, "next": next_conditions(0, {}, 0, 0), "crowd": NO_CROWD}
    fams = []
    for fam, ppl in people.items():
        st = official_strength(off, fam)
        sms_ok = sms_confirms(name, province, fam, sms, now, p["sms_window_min"])
        lv, why, c = _family_level(ppl, photo.get(fam, 0), st, off, sms_ok)
        item = {"level": lv, "family": fam, "reason": why, "counts": {k: round(v, 2) for k, v in c.items()},
                "crowd": crowd_of(ppl, p["low_window_min"], p["high_window_min"]),
                "official": off["name"] if st else "", "sms": sms_ok, "lowered": "완화" in why, "photo": photo.get(fam, 0),
                "next": next_conditions(lv, c, photo.get(fam, 0), st, sms_ok), "relayed": relayed.get(fam, 0)}
        if review.get(fam):
            rv = review[fam]
            item["review"] = rv
            if item["level"] < 1:          # 단계는 올리지 않되, 목록에서 눈에 띄도록 가장 옅은 색으로 올리고 이유를 적는다
                item["level"], item["lowered"] = 1, False
                w = rv[0]["why"]
                cause = ("글에 피해 내용이 없고 " if "text" in w else "") + (f"판독 신뢰도가 낮아({rv[0]['conf']:g}) " if "conf" in w else "")
                item["reason"] = f"사진 판독만 심각(사진 심각도 {rv[0]['media_sev']})한데 {cause}자동으로 올리지 않음 — 사람 확인 필요"
                item["next"] = next_conditions(1, c, photo.get(fam, 0), st, sms_ok)
        fams.append(item)
        if (item["level"], c[3], c[2], c[1]) > (best["level"], best["counts"].get(3, 0), best["counts"].get(2, 0), best["counts"].get(1, 0)):
            best = item
    for ppl in people.values():        # 같은 사람이 같은 계열로 여러 번 올렸으면 합쳐 1명으로 센다
        for reps in ppl.values():
            if len(reps) > 1:
                for t in reps:
                    used[t[3]]["dup"] = True
    if not people and relayed:          # 옮겨 적은 글만 있다: 단계는 없지만 왜 없는지 알려 준다
        best["reason"] = f"공식 안내·재난문자·뉴스를 옮겨 적은 제보만 {sum(relayed.values())}건 있어 단계에 넣지 않음 (제보 목록·사건 알림에는 보임)"
        best["relayed"] = sum(relayed.values())
    allrev = [x for f in fams for x in f.get("review", [])]
    return {**best, "review": allrev, "name": LEVEL_NAMES[best["level"]], "means": LEVEL_MEANS[best["level"]], "used": used,
            "others": [f for f in sorted(fams, key=lambda x: -x["level"]) if f is not best and f["level"] >= 1]}


def evaluate_regions(reports: list[dict], official: dict, now: float, cfg: dict | None = None,
                     sms: list[dict] | None = None) -> dict[str, dict]:
    by: dict[str, list[dict]] = {}
    for r in reports:
        by.setdefault(r["region"], []).append(r)
    return {name: evaluate_region(name, rs[0].get("province") or "", rs, official, now, cfg, sms) for name, rs in by.items()}


# ── 3·4단계 한 단계씩 내리기: 증거 시간이 끝나 '대응 판단·즉시 대응'이 한꺼번에 사라지면 상황이 끝난 것처럼 보이므로 ──
STEP_STUB = {"counts": {}, "official": "", "lowered": False, "photo": 0, "others": [], "next": []}


def apply_step_down(new: dict, peaks: dict, now: float, step_min: float = 30) -> None:
    """new(지역 → evaluate_region 결과)를 제자리에서 고친다. 3단계 이상이던 지역이 지금 계산으로는 낮아졌으면
    step_min 분마다 한 단계씩만 내린다 (4 → 3 → 2 → 1 → 지금 단계). 새 증거로 다시 오르면 바로 그 단계가 된다.
    고친 항목에는 level=보여 줄 단계, level_now=지금 계산된 단계, held=True, held_next=다음에 내려가는 시각, reason_now=지금 계산의 근거.
    peaks: 지역 → {"level", "at", "family", "reason"} (마지막으로 본 3단계 이상의 기록). 서버가 켜져 있는 동안 들고 있는 값이다."""
    step = max(1.0, float(step_min or 30)) * 60000
    for name in list(set(new) | set(peaks)):
        n = new.get(name)
        cur = int(n["level"]) if n else 0
        if n is not None:
            n["level_now"], n["held"] = cur, False
        if cur >= 3:                                  # 지금도 3단계 이상: 기록만 새로 한다
            peaks[name] = {"level": cur, "at": now, "family": n.get("family", ""), "reason": n.get("reason", ""),
                           "crowd": (n.get("crowd") or NO_CROWD)["label"]}
            continue
        pk = peaks.get(name)
        if not pk:
            continue
        k = int((now - pk["at"]) // step)
        shown = int(pk["level"]) - 1 - k
        if shown <= cur:                              # 다 내려왔다
            peaks.pop(name, None)
            continue
        now_crowd = (n.get("crowd") if n else None) or NO_CROWD
        prev = pk.get("crowd") or ""
        label = (now_crowd["label"] if now_crowd["people"] else "새 제보 없음") + (f" (직전 {prev})" if prev else "")
        held = {"level": shown, "level_now": cur, "held": True, "held_next": pk["at"] + (k + 1) * step,
                "crowd": {**now_crowd, "label": label},
                "reason": f"{pk['reason']} — 증거 시간이 지나 {float(step_min or 30):g}분마다 색을 한 칸씩 옅게 하는 중",
                "family": pk.get("family", ""), "name": LEVEL_NAMES[shown], "means": LEVEL_MEANS[shown], "next": []}
        if n is None:
            new[name] = {**STEP_STUB, **held, "reason_now": "지금 반영할 제보 없음"}
        else:
            n.update(held, reason_now=n.get("reason", ""))


# ── 시험 운영 진행 상황: 비교할 자료가 충분히 모였는지 (상황판 상태줄에 표시) ──
TRIAL_DEFAULTS = {"min_days": 14, "min_events": 5, "early_days": 7, "early_events": 10}


def trial_status(rows: list[dict], decisions: int, started_ms: float | None, now: float, cfg: dict | None = None,
                 reverted: bool = False) -> dict:
    """rows: level_shadow 기록(오래된 순). 두 기준 중 하나라도 2단계(화면 이름 '피해 우려') 이상으로 '올라간' 사례 수를 센다.
    14일·5건(또는 7일·10건)이 되면 전환 검토 준비, 14일이 지났는데 사례가 적으면 '근거 부족'으로 알린다.
    reverted: 새 기준으로 바꾼 뒤(2026-11-05) 다시 기존 점수로 되돌린 상태 — 전환 검토를 권하지 않고 비교 계산만 계속한다고 알린다."""
    p = {**TRIAL_DEFAULTS, **(cfg or {})}
    if not started_ms:
        return {"state": "off", "days": 0, "events2": 0, "events3": 0, "decisions": decisions, "message": "시험 운영 시작일이 설정되지 않음"}
    prev: dict[str, int] = {}
    ev2 = ev3 = 0
    for r in rows:
        m = max(int(r["old_level"]), int(r["new_level"]))
        before = prev.get(r["region"], 0)
        if m > before:
            ev2 += m >= 2 and before < 2
            ev3 += m >= 3 and before < 3
        prev[r["region"]] = m
    days = max(0.0, (now - started_ms) / 86400000)
    d = int(days)
    if reverted:
        state, msg = "reverted", f"기존 점수로 되돌린 상태 · 새 기준은 비교용으로 계속 계산 중 (시험 시작 {d + 1}일째 · 피해 우려 이상 사례 {ev2}건)"
    elif days >= p["min_days"] and ev2 >= p["min_events"]:
        state, msg = "ready", f"전환 검토 준비됨 · {d}일 · 피해 우려 이상 사례 {ev2}건 — Claude에게 '새 기준 비교 보고'를 요청하세요"
    elif days >= p["early_days"] and ev2 >= p["early_events"]:
        state, msg = "ready", f"전환 검토 준비됨(사례가 많아 조기) · {d}일 · 피해 우려 이상 사례 {ev2}건 — Claude에게 '새 기준 비교 보고'를 요청하세요"
    elif days >= p["min_days"]:
        state, msg = "thin", f"{d + 1}일째 · 기존 점수와 새 기준을 나란히 운영 중 · 피해 우려 이상 사례 {ev2}건"
    else:
        state, msg = "running", f"{d + 1}일째 · 피해 우려 이상 사례 {ev2}건 ({p['min_days']}일·{p['min_events']}건이 모이면 전환 검토)"
    return {"state": state, "days": round(days, 1), "events2": ev2, "events3": ev3, "decisions": decisions, "message": msg}
