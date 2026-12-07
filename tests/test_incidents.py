"""사회재난 '사건 알림' 시험.
    python tests/test_incidents.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.analyzer import rules  # noqa: E402
from app.db import DB  # noqa: E402
from app.incidents import SOCIAL, build_incidents  # noqa: E402
from app.scoring import score_regions  # noqa: E402

NOW = 1_000_000_000_000.0
SC = {"window_min": 90, "half_life_min": 30, "spike_window_min": 30, "thresholds": {"관심": 1.4, "주의": 2.4, "경계": 3.2, "심각": 4.0},
      "dismiss_rearm": 0.6}


def judge(text):
    return rules.analyze({"text": text, "media": []})


# 규칙: (글, 기대 유형 또는 None=사회재난 아님)
CASES = [
    ("한양빌딩 신명빌딩 화재라네요", "화재"),
    ("아파트 지하주차장에서 불이 났어요 검은 연기가 올라와요", "화재"),
    ("지금 산불 번지고 있어요", "화재"),
    ("방금 쾅 하는 폭발음 들렸어요", "폭발"),
    ("공장에서 폭발했대요 지금 난리", "폭발"),
    ("공사장 크레인이 무너졌어요", "붕괴"),
    ("건물이 붕괴됐어요", "붕괴"),
    ("도로가 꺼졌어요 싱크홀이에요", "붕괴"),
    ("지금 터널 안에서 다중추돌 났어요", "교통사고"),
    ("버스가 전복됐어요", "교통사고"),
    ("앞에서 승용차 두 대 추돌했어요", "교통사고"),
    ("집 근처에서 가스 냄새가 너무 심해요", "가스화학누출"),
    ("화학물질 누출됐다고 나가지 말래요", "가스화학누출"),
    ("우리 동네 정전됐어요", "정전단수통신"),
    ("아침부터 단수라 물이 안나와요", "정전단수통신"),
    ("지금 통신 장애인가요 전화가 먹통이에요", "정전단수통신"),
    ("사람이 쓰러져 있어요 의식이 없어요", "인명사고"),
    ("옆 건물에서 사망사고 났대요", "인명사고"),
    ("인파에 밀려 넘어져서 압사 위험해요", "다중운집"),
    # 사회재난이 아니어야 하는 글 (오탐 방지)
    ("오늘 날씨 좋아서 사람 많이 나왔네요", None),
    ("방화동 쪽 지금 비 오나요", None),
    ("이 가게 인기 폭발이네요", None),
    ("어제 빌딩에서 불이 났었대요", None),            # 과거
    ("정전기 때문에 옷이 따갑네요", None),
    ("교통사고 조심하세요 비 올 때는 서행", None),      # 당부
]


def test_rules_social_types():
    bad = []
    for text, want in CASES:
        a = judge(text)
        got = a["disaster_type"] if a["relevant"] and a["disaster_type"] in SOCIAL else None
        if got != want:
            bad.append((text, want, got, a["disaster_type"], a["severity"], a["evidence"]))
    for b in bad:
        print("틀림", b)
    assert not bad


def test_flood_rules_unchanged():
    # 예전에 '붕괴'를 침수로 읽던 규칙을 옮겼지만 물 관련 판단은 그대로여야 한다
    assert judge("지하차도가 물에 잠겼어요")["disaster_type"] == "침수"
    assert judge("축대가 무너졌어요")["disaster_type"] in ("산사태", "붕괴")
    assert judge("제방이 터졌어요 하천 넘쳐요")["disaster_type"] == "하천범람"


def rep(i, dtype="화재", region="서울 중구", ago=5, sev=4, conf=0.7, author=None, flags=(), media=False, relevant=True, status="done"):
    return {"id": i, "region": region, "province": "서울특별시", "lat": 37.5, "lon": 127.0, "status": status,
            "author": author, "posted_at": NOW - ago * 60000, "media": [{"kind": "image", "file": "x.jpg"}] if media else [],
            "text": f"제보{i}",
            "analysis": {"relevant": relevant, "disaster_type": dtype, "severity": sev, "confidence": conf,
                         "media_severity": 0, "flags": list(flags), "summary": f"요약{i}", "place": ""}}


def build(reps, marks=None):
    return build_incidents(reps, marks or {}, NOW)


def test_single_report_makes_an_incident():
    inc = build([rep(1)])
    assert len(inc) == 1 and inc[0]["key"] == 1 and inc[0]["people"] == 1 and inc[0]["type"] == "화재"


def test_same_region_type_grouped_and_people_counted():
    inc = build([rep(1, author="A", ago=30), rep(2, author="A", ago=20), rep(3, author="B", ago=10)])
    assert len(inc) == 1
    i = inc[0]
    assert i["key"] == 1 and i["count"] == 3 and i["people"] == 2 and i["credibility"] == "높음"


def test_different_region_or_type_or_long_gap_separate():
    inc = build([rep(1, ago=5), rep(2, region="서울 강남구", ago=5), rep(3, dtype="폭발", ago=5), rep(4, ago=600)])
    assert len(inc) == 4                                                   # 4번은 10시간 전: 같은 지역·유형이라도 간격이 멀어 별개


def test_ignores_weather_irrelevant_pending_and_old():
    inc = build([rep(1, dtype="호우"), rep(2, relevant=False), rep(3, status="pending"), rep(4, ago=60 * 25), rep(5, sev=1)])
    assert inc == []


def test_credibility_low_for_hearsay():
    i = build([rep(1, conf=0.3, flags=["전언"])])[0]
    assert i["credibility"] == "낮음"
    j = build([rep(2, conf=0.8, media=True)])[0]
    assert j["credibility"] == "높음" and j["photo"]


def test_marks_sort_and_resurface():
    reps = [rep(1, region="서울 중구", sev=3, ago=50), rep(2, region="서울 강남구", sev=5, ago=40), rep(3, region="서울 종로구", sev=4, ago=30)]
    # 표시 없음: 심각도 높은 순
    assert [i["key"] for i in build(reps)] == [2, 3, 1]
    # 2번을 오보로 표시하면 맨 아래, 1번 사실이면 그 위
    marks = {2: {"status": "오보", "memo": "", "at": NOW}, 1: {"status": "사실", "memo": "소방 확인", "at": NOW}}
    inc = build(reps, marks)
    assert [i["key"] for i in inc] == [3, 1, 2] and inc[1]["memo"] == "소방 확인"
    # 오보로 닫은 뒤 같은 사건에 새 제보가 올라오면 다시 위로
    reps2 = reps + [rep(9, region="서울 강남구", sev=5, ago=-1)]
    marks2 = {2: {"status": "오보", "memo": "", "at": NOW - 5 * 60000}}
    inc2 = build(reps2, marks2)
    top = next(i for i in inc2 if i["key"] == 2)
    assert top["resurfaced"] and inc2[0]["key"] == 2


def test_ended_incident_sinks_and_resurfaces():
    reps = [rep(1, region="서울 중구", sev=3, ago=50), rep(2, region="서울 강남구", sev=5, ago=40)]
    inc = build(reps, {2: {"status": "종료", "memo": "", "at": NOW}})
    assert [i["key"] for i in inc] == [1, 2] and not inc[1]["resurfaced"]               # 종료는 맨 아래
    reps2 = reps + [rep(9, region="서울 강남구", sev=5, ago=-1)]
    inc2 = build(reps2, {2: {"status": "종료", "memo": "", "at": NOW - 5 * 60000}})
    assert inc2[0]["key"] == 2 and inc2[0]["resurfaced"]                                # 종료한 뒤 새 제보가 오면 다시 위로


def test_deleted_incident_hidden_until_new_report():
    reps = [rep(1, region="서울 중구", sev=3, ago=50), rep(2, region="서울 강남구", sev=5, ago=40)]
    inc = build(reps, {2: {"status": "삭제", "memo": "", "at": NOW}})
    assert [i["key"] for i in inc] == [1]                                                # 삭제한 사건은 목록에서 빠진다
    reps2 = reps + [rep(9, region="서울 강남구", sev=5, ago=-1)]
    inc2 = build(reps2, {2: {"status": "삭제", "memo": "", "at": NOW - 5 * 60000}})
    assert [i["key"] for i in inc2][0] == 2 and inc2[0]["resurfaced"]                    # 삭제한 뒤 새 제보가 오면 다시 올라온다


def test_social_excluded_from_region_score():
    reps = [rep(1, dtype="화재", author="A"), rep(2, dtype="화재", author="B"), rep(3, dtype="침수", sev=3, author="C")]
    out = score_regions(reps, {}, SC, {}, NOW)
    assert len(out) == 1 and out[0]["type"] == "침수" and out[0]["report_ids"] == [3]
    only_fire = score_regions([rep(1, dtype="화재")], {}, SC, {}, NOW)
    assert only_fire and only_fire[0]["score"] == 0 and only_fire[0]["level"] == 0


def test_db_marks_roundtrip():
    db = DB(str(Path(tempfile.mkdtemp()) / "m.db"))
    db.add_incident_mark(7, "확인중", "소방서에 문의", "kim")
    db.add_incident_mark(7, "사실", "소방서 확인")
    db.add_incident_mark(8, "오보")
    db.add_incident_mark(9, "종료")
    db.add_incident_mark(10, "삭제")
    m = db.latest_incident_marks()
    assert m[7]["status"] == "사실" and m[7]["memo"] == "소방서 확인" and m[8]["status"] == "오보"
    db.add_incident_mark(8, "reset")
    assert 8 not in db.latest_incident_marks()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
