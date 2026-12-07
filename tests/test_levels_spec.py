"""새 단계 기준(제보 1~4단계) 합의표 — 2026-10-21 사용자와 확정한 기대 단계.
2026-11-05 사용자와 다시 정함: 1단계는 심각도 2 이상 2명(3명→2명), 심각도 2 이상 3명이 30분 안에 모이면 2단계(확인 시작).
  (제보톡은 한 지역에 30분 안 제보자가 많이 모이지 않음: 16일 기록에서 3명 이상 3번, 10명 이상 0번)

이 표는 기준의 '약속'이다. 계산 방법을 고쳐도 이 시험이 깨지면 안 된다.
기준 자체를 바꾸기로 하면 사용자와 다시 정한 뒤 표를 고친다.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.analyzer import rules  # noqa: E402
from app.levels import evaluate_region  # noqa: E402

NOW = 1_800_000_000_000
HO_W = {"name": "호우경보", "types": ["호우", "침수", "하천범람", "산사태"], "weight": 0.7}
HO_A = {"name": "호우주의보", "types": ["호우", "침수", "하천범람", "산사태"], "weight": 0.4}
TY_W = {"name": "태풍경보", "types": ["태풍", "강풍", "호우", "침수", "하천범람"], "weight": 0.7}
COLD = {"name": "한파주의보", "types": ["한파"], "weight": 0.4}


def r(i, sev, conf=0.6, ago=2, typ="호우", media_sev=0, who=None, flags=None):
    return {"id": i, "region": "경기 파주시", "province": "경기도", "status": "done", "posted_at": NOW - ago * 60000,
            "author": who or f"u{i}", "media": [{"kind": "image"}] if media_sev else [],
            "analysis": {"relevant": True, "disaster_type": typ, "severity": sev, "confidence": conf,
                         "media_severity": media_sev, "flags": flags or []}}


def lv(reps, off=None, sms=None):
    return evaluate_region("경기 파주시", "경기도", reps, {"경기 파주시": off} if off else {}, NOW, None, sms)["level"]


# ── 합의표 (상황 → 기대 단계) ──
def test_agreed_table():
    assert lv([r(i, 1, .5) for i in range(5)]) == 0                         # 5명 "비 오네요" → 기준 미만
    assert lv([r(1, 2, .5)], HO_W) == 0                                      # "비 많이 와요" 1명 + 호우경보 → 기준 미만
    assert lv([r(1, 4)]) == 2                                                # 1명 무릎 침수 → 2단계
    assert lv([r(i, 3, .55) for i in range(3)]) == 2                         # 3명 발목 침수 → 2단계
    assert lv([r(1, 4), r(2, 4)]) == 3                                       # 2명 무릎 침수 → 3단계
    assert lv([r(i, 4) for i in range(4)]) == 3                              # 4명 무릎 침수 → 3단계
    assert lv([r(1, 5, .7), r(2, 5, .7)]) == 4                               # 2명 고립·급류 → 4단계
    assert lv([r(1, 5, .7, media_sev=5)]) == 3                               # 1명 고립 + 사진 → 3단계 (혼자 사진만으로 4단계 아님)
    assert lv([r(1, 4), r(2, 1, .5)]) == 2                                   # 무릎 침수 1명 + "비 와요" 1명 → 2단계 유지 (내려가지 않음)
    assert lv([r(1, 4, ago=31), r(2, 4, ago=31)]) == 3                       # 2명 무릎 침수, 31분 뒤 → 3단계 유지
    assert lv([r(1, 3, .55, typ="강풍"), r(2, 3, .55, typ="강풍"), r(3, 3, .55), r(4, 3, .55)]) == 2   # 태풍: 강풍 2 + 호우 2 → 2단계


# ── 단계별 조건 ──
def test_level1_paths():
    assert lv([r(i, 2, .5) for i in range(2)]) == 1                          # 심각도 2 이상 2명 → 1단계
    assert lv([r(1, 2, .5)]) == 0                                            # 1명은 부족
    assert lv([r(1, 3)]) == 1                                                # 심각도 3 이상 1명


def test_level2_by_many_people():
    assert lv([r(i, 2, .5) for i in range(3)]) == 2                          # 심각도 2 이상 3명(30분 안) → 2단계 확인 시작
    assert lv([r(i, 2, .5, who="same") for i in range(5)]) == 0              # 같은 사람 5번은 1명
    assert lv([r(i, 2, .5) for i in range(10)]) == 2                         # 사람 수만으로는 2단계까지 (3단계는 피해 제보·사진 필요)


def test_level4_single_life_threat_needs_photo_and_official_or_sms():
    assert lv([r(1, 5, .7, media_sev=5)], HO_W) == 4                         # 사진 + 맞는 특보
    sms = [{"at": NOW - 600000, "regions": "경기도 파주시", "kind": "기타", "text": "파주시 침수 위험 지역 주민 대피"}]
    assert lv([r(1, 5, .7, media_sev=5)], None, sms) == 4                    # 사진 + 공식 재난문자
    sms_other = [{"at": NOW - 600000, "regions": "강원도 춘천시", "kind": "기타", "text": "침수 위험 대피"}]
    assert lv([r(1, 5, .7, media_sev=5)], None, sms_other) == 3              # 다른 지역 문자는 인정 안 함
    assert lv([r(1, 5, .7, media_sev=4)], HO_W) == 3                         # 사진 심각도 4면 부족


# ── 특보: 점수를 더하지 않고 같은 계열 문턱만 낮춘다 ──
def test_official_lowers_thresholds_only():
    two_sev2 = [r(1, 2, .5), r(2, 2, .5)]
    assert lv(two_sev2) == 1 and lv(two_sev2, HO_A) == 2 and lv(two_sev2, HO_W) == 2   # 2단계 '심각도 2 이상 3명'이 맞는 특보면 2명
    one_sev3 = [r(1, 3)]
    assert lv(one_sev3) == 1 and lv(one_sev3, HO_A) == 1 and lv(one_sev3, HO_W) == 2   # 2단계: 경보만 2명→1명
    assert lv([r(1, 4)], HO_W) == 2                                          # 3단계는 특보로 낮추지 않음
    assert lv([r(1, 3, typ="강풍")], HO_W) == 1                              # 다른 계열 특보는 효과 없음


def test_typhoon_merges_water_and_wind():
    mixed = [r(1, 3, typ="강풍"), r(2, 3)]
    assert lv(mixed) == 1                                                    # 계열이 다르면 각 1명씩
    assert lv(mixed, TY_W) == 2                                              # 태풍경보: 물+바람 합쳐 2명 (그리고 경보라 1명으로도 충분)


def test_weak_feel_only_with_matching_warning():
    weak = [{**r(i, 1, .35, typ="한파"), "text": "바람때매추워요",
             "analysis": {**rules.analyze({"text": "바람때매추워요"})}} for i in range(4)]
    assert lv(weak) == 0                                                     # 특보 없으면 0
    assert lv(weak, COLD) == 1                                               # 한파주의보 + 4명 → 1단계
    assert lv(weak[:3], COLD) == 0                                           # 3명은 부족


# ── 신뢰도·같은 사람·시간 ──
def test_low_credibility_counts_half():
    assert lv([r(1, 4, .3), r(2, 4, .3)]) == 2                              # 낮은 신뢰도 2명 = 1명 → 2단계(교차 확인 전)
    assert lv([r(1, 4, flags=["전언"])]) == 0                                # 전해 들은 말 1건(0.5명)만으로는 단계 없음
    assert lv([r(1, 4, flags=["전언"]), r(2, 4, flags=["전언"])]) == 2       # 전언 2건 = 1명 → 2단계


def test_same_person_counts_once():
    assert lv([r(i, 4, who="same") for i in range(5)]) == 2                 # 같은 사람 5번 = 1명


def test_evidence_windows():
    assert lv([r(1, 2, .5, ago=29), r(2, 2, .5, ago=29), r(3, 2, .5, ago=29)]) == 2
    assert lv([r(1, 2, .5, ago=31), r(2, 2, .5, ago=31), r(3, 2, .5, ago=31)]) == 0   # 불편 수준은 30분
    assert lv([r(1, 4, ago=89), r(2, 4, ago=89)]) == 3
    assert lv([r(1, 4, ago=91), r(2, 4, ago=91)]) == 0                       # 피해 제보는 90분


def test_photo_flagged_as_old_is_ignored():
    assert lv([r(1, 4, media_sev=5, flags=["과거사진의심"])]) < 3


def test_social_types_ignored():
    assert lv([r(i, 5, typ="화재") for i in range(3)]) == 0                  # 화재는 사건 알림에서 다룸


def test_more_evidence_never_lowers_level():
    """증거가 늘면 단계가 절대 내려가지 않는다 (지금 점수 방식의 '목격자 추가 시 하락' 문제 방지)."""
    rnd = random.Random(7)
    types = ["호우", "침수", "강풍", "한파"]
    for _ in range(400):
        base = [r(i, rnd.randint(1, 5), rnd.choice([.3, .5, .7]), ago=rnd.randint(0, 80), typ=rnd.choice(types),
                  media_sev=rnd.choice([0, 0, 3, 4, 5])) for i in range(rnd.randint(0, 5))]
        extra = r(99, rnd.randint(1, 5), rnd.choice([.3, .5, .7]), ago=rnd.randint(0, 80), typ=rnd.choice(types))
        off = rnd.choice([None, HO_A, HO_W, TY_W])
        assert lv(base + [extra], off) >= lv(base, off), (base, extra, off)


# ── 다음 단계까지 남은 조건 ──
def test_next_conditions_follow_the_same_thresholds():
    from app.levels import evaluate_region
    n = evaluate_region("경기 파주시", "경기도", [r(1, 4)], {}, NOW, None, None)          # 피해 발생 1명 → 2단계
    assert n["level"] == 2
    conds = {x["cond"]: x["now"] for x in n["next"]}
    assert conds["피해 발생(심각도 4 이상) 제보자 2명"] == "지금 1명 (1명 더)"
    assert any("사진 확인" in k for k in conds)
    n0 = evaluate_region("경기 파주시", "경기도", [r(1, 2, .5)], {}, NOW, None, None)     # 1명 → 기준 미만, 1명 더면 1단계
    assert {x["cond"]: x["now"] for x in n0["next"]}["불편 수준 이상(심각도 2 이상) 제보자 2명"] == "지금 1명 (1명 더)"
    top = evaluate_region("경기 파주시", "경기도", [r(1, 5, .7), r(2, 5, .7)], {}, NOW, None, None)
    assert top["level"] == 4 and top["next"] == []


# ── 3·4단계 한 단계씩 내리기 ──
def test_step_down_one_level_at_a_time():
    from app.levels import apply_step_down
    peaks, M = {}, 60000
    four = {"파주": {"level": 4, "reason": "생명 위협 제보자 2명", "family": "물", "name": "제보 4단계"}}
    apply_step_down(four, peaks, NOW, 30)
    assert four["파주"]["level"] == 4 and not four["파주"]["held"]
    gone = {}                                                                # 증거 시간이 끝나 제보가 다 빠짐
    apply_step_down(gone, peaks, NOW + 1 * M, 30)
    assert gone["파주"]["level"] == 3 and gone["파주"]["held"] and gone["파주"]["level_now"] == 0
    for t, want in ((31, 2), (61, 1)):
        g = {}
        apply_step_down(g, peaks, NOW + t * M, 30)
        assert g["파주"]["level"] == want, (t, g)
    g = {}
    apply_step_down(g, peaks, NOW + 91 * M, 30)
    assert "파주" not in g and "파주" not in peaks                           # 다 내려오면 기록도 지운다
    # 내리는 중에 새 증거로 다시 3단계가 되면 바로 그 단계, 지금 계산이 더 높으면 그 값을 쓴다
    apply_step_down({"파주": {"level": 4, "reason": "x", "family": "물"}}, peaks, NOW, 30)
    back = {"파주": {"level": 2, "reason": "피해 발생 1명", "family": "물"}}
    apply_step_down(back, peaks, NOW + 31 * M, 30)
    assert back["파주"]["level"] == 2 and not back["파주"]["held"]          # 4→(3)→2 시점에 지금 계산도 2면 유지 없이 2
    lows = {"서울": {"level": 2, "reason": "y", "family": "물"}}
    apply_step_down(lows, {}, NOW, 30)
    assert lows["서울"]["level"] == 2 and not lows["서울"]["held"]          # 1·2단계는 손대지 않는다


def test_crowd_label_shows_people_and_window():
    """화면·음성에 단계 대신 보이는 몰림 표시 (2026-11-06): 서로 다른 제보자 수 + 시간창"""
    ev = lambda reps: evaluate_region("경기 파주시", "경기도", reps, {}, NOW)["crowd"]
    c = ev([r(1, 2, ago=5), r(2, 2, ago=10), r(3, 2, ago=20), r(4, 2, ago=3, who="u1")])
    assert c["label"] == "최근 30분 제보자 3명", c                    # 같은 사람은 1명
    assert ev([r(1, 4, ago=60), r(2, 4, ago=10)])["label"] == "최근 90분 제보자 2명"   # 30분보다 오래된 피해 제보가 섞이면 90분
    assert ev([r(1, 2, conf=0.2), r(2, 2)])["people"] == 2             # 신뢰도가 낮아도 사람 수는 그대로
    assert ev([])["label"] == "몰린 제보 없음"


def test_used_reports_for_feed():
    """제보 피드의 '판정에 반영 중' 표시 (2026-11-06): 판정에 실제로 쓴 제보만, 0.5명·같은 사람 표시와 함께"""
    used = evaluate_region("경기 파주시", "경기도", [r(1, 2, ago=5), r(2, 2, ago=40), r(3, 4, ago=60), r(4, 2, conf=0.2, ago=3),
                                                   r(5, 3, ago=10, who="u9"), r(6, 2, ago=4, who="u9")], {}, NOW)["used"]
    assert set(used) == {1, 3, 4, 5, 6}                                  # 40분 지난 심각도 2(2번)는 빠짐, 60분 지난 심각도 4(3번)는 남음
    assert used[4]["low"] and not used[1]["low"]                         # 신뢰도가 낮으면 0.5명
    assert used[5].get("dup") and used[6].get("dup") and not used[1].get("dup")   # 같은 사람의 두 제보
    assert used[1]["f"] == "물"


def test_photo_only_report_is_not_raised_automatically():
    """회귀(2026-11-16 강릉 제보 35973): 글은 '흐리고 비바람'(심각도 1)인데 AI가 창유리에 비친 실내+파도 사진을 침수 심각도 4로 읽음
    (신뢰도 0.6, flags 없음) → 예전에는 '피해 발생 1명 + 사진 확인'으로 3단계가 됐다.
    이제는 사진 판독만으로 단계를 올리지 않는다: 글에 피해 내용이 없거나 신뢰도가 0.8 미만이면 '사람 확인 필요'로 표시만 한다."""
    BAD = "도로가 침수됐어요 물이 무릎까지 차올랐어요"
    def gn(conf=0.6, text="ㅠㅠㅠ지금 흐리고 비바람 불오요 ㅠㅠ 주문진입니다", ts=None, ms=4, sev=4, cfg=None):
        rep = r(35973, sev, conf, typ="침수", media_sev=ms)
        rep.update(region="강원 강릉시", province="강원특별자치도", text=text)
        if ts is not None:
            rep["analysis"]["text_severity"] = ts
        return evaluate_region("강원 강릉시", "강원특별자치도", [rep], {}, NOW, cfg, None)
    g = gn()
    assert g["level"] == 1 and "사람 확인 필요" in g["reason"], g          # 3단계가 아니라 가장 옅은 색 + 이유
    assert g["review"] and g["review"][0]["id"] == 35973 and g["used"][35973].get("review")
    assert g["review"][0]["why"] == ["text", "conf"] and g["photo"] == 0   # 이 사진은 판정에 쓰지 않는다
    # 글이 약하면 신뢰도가 높아도(0.9) 사진만으로는 올리지 않는다
    g9 = gn(conf=0.9)
    assert g9["level"] == 1 and g9["review"][0]["why"] == ["text"]
    # 글에 피해 내용이 있어도 신뢰도가 0.8 미만이면 사진으로 3단계가 되지 않는다 (글만으로 가는 2단계까지)
    gb = gn(conf=0.6, text=BAD)
    assert gb["level"] == 2 and gb["review"][0]["why"] == ["conf"] and gb["photo"] == 0
    # 글에 피해 내용이 있고 신뢰도 0.8 이상이면 예전처럼 사진 확인으로 3단계
    ok = gn(conf=0.85, text=BAD)
    assert ok["level"] == 3 and not ok["review"]
    # AI가 글만 본 심각도를 적어 준 경우도 같다 (4면 글에 피해 내용 있음 / 1이면 없음)
    assert gn(conf=0.85, ts=4)["level"] == 3 and gn(conf=0.85, ts=1)["level"] == 1
    # 글을 모르면(없으면) 보호하지 않는다
    assert gn(text="")["level"] == 3
    # 설정으로 끄거나 문턱을 바꿀 수 있다
    assert gn(cfg={"photo_guard": {"enabled": False}})["level"] == 3
    assert gn(conf=0.6, text=BAD, cfg={"photo_guard": {"conf_below": 0.5}})["level"] == 3
    assert gn(conf=0.85, cfg={"photo_guard": {"text_max": 0}})["level"] == 3     # 글 심각도 1이 '피해 없음' 기준(0 이하)을 넘으면 보호 안 함


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
