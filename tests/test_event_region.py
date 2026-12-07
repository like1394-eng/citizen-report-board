"""제보를 올린 곳 ≠ 사건 지역 (app/places.event_region, Service._apply_event_region, DB reported_region) 시험.
실제 사례: 평창에서 '홍천군 두촌면 역내리 두촌교 10중 추돌' 안내문을 올림 → 점수·지도·사건 카드가 평창으로 잡혔음.
    python tests/test_event_region.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import places  # noqa: E402
from app.analyzer.prompt import normalize  # noqa: E402
from app.db import DB  # noqa: E402
from app.service import Service  # noqa: E402

HONGCHEON = ("현재 도로결빙으로 두촌면 역내리 두촌교 10중 추돌 교통사고 발생. 인제방향 도로 통제 중이오니 통행 시 참고하여 주시기 바라며, "
             "홍천읍 남면 월천리 며느리재터널 일부구간 도로 통제, 서면 백양치터널 인근 혼잡하오니, 차량 서행 및 안전사고 유의바랍니다. [홍천군]")


def test_event_region_rules():
    ev = lambda reg, a, t="": (places.event_region(reg, a, t) or {}).get("name")
    assert ev("강원 평창군", {"place": "홍천군 두촌면 역내리 두촌교"}) == "강원 홍천군"            # AI 가 읽은 장소
    assert ev("강원 평창군", {"place": ""}, HONGCHEON) == "강원 홍천군"                             # 글 끝 '[홍천군]' 기관 표시
    assert ev("강원 평창군", {"event_region": "강원 홍천군"}) == "강원 홍천군"                    # AI 가 적은 사건 지역
    assert ev("강원 평창군", {"place": "평창군 대관령면"}, "평창군 대관령면 눈") is None            # 제보 지역 이야기
    assert ev("강원 평창군", {"place": ""}, "홍천 가는 길인데 눈이 많이 와요") is None             # 가는 중이라는 말만으로는 안 옮김
    assert ev("경남 거제시", {"place": "고성군 어딘가"}) is None                                   # 여러 시도에 있는 이름은 추측 안 함
    assert ev("서울 강남구", {"place": "서초구 양재동"}) == "서울 서초구"
    assert ev("강원 평창군", {"place": "홍천군 일대", "event_region": ""}, "평창군도 눈") is None     # 글에 제보 지역도 나오면 그대로
    assert ev("경기 남양주시", {"place": "포천시 관인면 주말집 CCTV"}, "포천 관인면 CCTV 보니 진눈깨비, 거리가 있지만 남양주도 곧") is None   # '남양주'로 줄여 써도 제보 지역


def test_same_dong_name_in_two_regions():
    """2026-11-26 인천 남동공단 화재: 고잔동은 인천 남동구와 경기 안산시 단원구에 모두 있다."""
    ev = lambda reg, a, t="": (places.event_region(reg, a, t) or {}).get("name")
    # 남동구에서 올린 글, '안산'은 한 글자도 없는데 AI 가 안산으로 짐작 → 제보 지역에 고잔동이 있으므로 그대로
    assert ev("인천 남동구", {"place": "고잔동 257-38 인근", "event_region": "경기 안산시"}, "고잔동257-38 이라고하네요 ㅠ 회사근처인데 연기많이 나는데..") is None
    # 연수구에서 '고잔동 쪽' 연기를 본 제보 → 연수구엔 고잔동이 없고 가까운 고잔동은 남동구(2km, 안산은 17km)
    assert ev("인천 연수구", {"place": "고잔동"}, "먹구름 인줄알았는데 고잔동 쪽에 불났나봐요") == "인천 남동구"
    assert ev("인천 연수구", {"place": "연수구 고잔동"}, "고잔동 불이 크게 났나봐요???") == "인천 남동구"     # AI 가 붙인 '연수구'는 믿지 않는다
    # 글에 시군구까지 적혀 있으면 그곳
    assert ev("인천 남동구", {"place": "안산 고잔동"}, "안산 고잔동 공장 불났대요") == "경기 안산시"
    assert ev("인천 남동구", {"place": "고잔동", "event_region": "경기 안산시"}, "안산 고잔동에 불") == "경기 안산시"
    assert ev("인천 남동구", {"place": "고잔동"}, "고잔동 불") is None
    # 서버 DB(11월 재난 관련 6,136건)로 돌려 보다 찾은 잘못 옮김: 동 이름 속 '안동'·'성산'·'연수', 구 이름 속 '일산동', 먼 같은 이름
    assert ev("경남 진주시", {"place": ""}, "신안동  춥네요   겨울날씨 같네요") is None
    assert ev("서울 마포구", {"place": "서울 마포구 성산동"}, "미스트비 계속 내려요 성산동") is None
    assert ev("충북 충주시", {"place": "충주시 연수동"}, "연수동 바람엄청납니다.") is None
    assert ev("경기 고양시", {"place": "일산동구 디아뜨크리스탈"}, "일산동구 디아뜨크리스탈 정전이요") is None
    assert ev("경남 김해시", {"place": "경남 김해시 칠산동"}, "칠산동 비 많이 옵니다") is None          # 부산 동래구 칠산동은 19km
    assert ev("서울 노원구", {"place": "서울 노원구 방학동"}, "방학동 비 허발나게 퍼 붓네요") == "서울 도봉구"   # 방학동은 도봉구 (3km)
    # 낱말과 헷갈리는 두 글자 이름, '그러면' 같은 말은 동 이름으로 보지 않는다
    assert places.dongs_in("차로 이동 2시간, 그러면 남동쪽으로 출동") == []
    assert places.dongs_in("고잔동257-38 이라고하네요, 역삼동역 앞, 중동 257-38") == ["고잔동", "역삼동", "중동"]


def test_fix_wrong_region_word_before_dong():
    a = {"place": "연수구 고잔동", "summary": "고잔동 쪽 먹구름처럼 보이는 연기, 화재 추정"}
    assert places.fix_region_words(a, "인천 남동구") is True
    assert a["place"] == "남동구 고잔동" and a["place_ai"] == "연수구 고잔동" and "summary_ai" not in a
    a = {"place": "고잔동 257-38 인근", "summary": "안산 고잔동 인근 대형 연기 발생, 화재 추정"}
    assert places.fix_region_words(a, "인천 남동구") is True
    assert a["summary"] == "남동구 고잔동 인근 대형 연기 발생, 화재 추정" and a["place"] == "고잔동 257-38 인근"
    a = {"place": "단원구 고잔동", "summary": "안산 고잔동 화재"}
    assert places.fix_region_words(a, "경기 안산시") is False                                    # 맞게 적힌 것은 그대로
    a = {"place": "홍천군 두촌면 역내리 두촌교", "summary": "두촌교 10중 추돌"}
    assert places.fix_region_words(a, "강원 홍천군") is False


def test_namdong_fire_becomes_one_incident():
    """실제 4건 (화면 기준 39·33·27·24분 전): 고치기 전에는 남동구·안산시·연수구 카드 3장."""
    from app.incidents import build_incidents
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        now = time.time() * 1000

        class F:
            pass
        f = F()
        f.db = db
        rows = [  # (올린 곳, 몇 분 전, 글, AI 판독)
            ("인천광역시 연수구", 39, "먹구름 인줄알았는데 고잔동 쪽에 불났나봐요", {"place": "고잔동", "severity": 2, "summary": "고잔동 쪽 먹구름처럼 보이는 연기, 화재 추정"}),
            ("인천광역시 연수구", 33, "고잔동 불이 크게 났나봐요???", {"place": "연수구 고잔동", "severity": 2, "summary": "고잔동 화재 추정"}),
            ("인천광역시 남동구", 27, "고잔동257-38 이라고하네요 ㅠ 회사근처인데 연기많이 나는데..", {"place": "고잔동 257-38 인근", "severity": 3, "event_region": "경기 안산시",
                                                                          "summary": "안산 고잔동 인근 대형 연기 발생, 화재 추정"}),
            ("인천광역시 남동구", 24, "큰 불이네요", {"place": "", "severity": 4, "summary": "공장 밀집지 건물에서 검은 연기와 화염 치솟는 화재"}),
        ]
        ids = []
        for i, (raw, ago, text, extra) in enumerate(rows):
            from app import regions
            loc = regions.resolve(raw)
            rid = db.insert_report({"source_id": f"n{i}", "region_raw": raw, "region": loc["name"], "province": loc["province"], "lat": loc["lat"], "lon": loc["lon"],
                                    "text": text, "posted_at": now - ago * 60000, "collected_at": now, "media": [], "origin": "collector", "author": f"a{i}"})
            a = {"relevant": True, "disaster_type": "화재", "confidence": 0.5, "flags": [], **extra}
            db.set_analysis(rid, a, "external", None)
            ids.append(rid)
        # 고치기 전 상태 재현: 세 번째 제보는 AI 말대로 안산으로 옮겨져 있었다
        ansan = places.regions.resolve("경기 안산시")
        db.move_to_event_region(ids[2], ansan["name"], ansan["province"], ansan["lat"], ansan["lon"], "인천 남동구")

        for rid in ids:                                       # 서버를 켤 때 지난 제보 다시 보기와 같은 일
            r = db.get_report(rid)
            Service._apply_event_region(f, r, r["analysis"])
        got = [db.get_report(rid) for rid in ids]
        assert [r["region"] for r in got] == ["인천 남동구"] * 4
        assert [r["reported_region"] for r in got] == ["인천 연수구", "인천 연수구", None, None]    # 안산으로 갔던 것은 되돌림
        assert got[1]["analysis"]["place"] == "남동구 고잔동" and got[2]["analysis"]["summary"].startswith("남동구 고잔동")
        inc = build_incidents(got, {}, now)
        assert len(inc) == 1 and inc[0]["region"] == "인천 남동구" and inc[0]["key"] == ids[0]
        assert inc[0]["reported_from"] == ["인천 연수구"]
        assert all(Service._apply_event_region(f, r, r["analysis"]) is False for r in got)   # 다시 봐도 그대로
        db.conn.close()


def test_prompt_output_keeps_event_region():
    n = normalize({"relevant": True, "disaster_type": "교통사고", "severity": 4, "confidence": 0.8, "place": "홍천군 두촌면", "event_region": "강원 홍천군", "summary": "s"})
    assert n["event_region"] == "강원 홍천군"
    assert normalize({"relevant": False, "disaster_type": "없음", "severity": 0, "confidence": 0.5, "summary": "s"})["event_region"] == ""


def test_report_moves_to_event_region_and_keeps_where_it_was_posted():
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        now = time.time() * 1000
        rid = db.insert_report({"source_id": "x1", "region_raw": "강원특별자치도 평창군", "region": "강원 평창군", "province": "강원도",
                                "lat": 37.5, "lon": 128.4, "text": HONGCHEON, "posted_at": now, "collected_at": now, "media": [], "origin": "collector"})
        a = {"relevant": True, "disaster_type": "교통사고", "severity": 4, "confidence": 0.8, "place": "홍천군 두촌면 역내리 두촌교", "flags": [], "summary": "s"}
        db.set_analysis(rid, a, "external", None)

        class F:
            pass
        f = F()
        f.db = db
        assert Service._apply_event_region(f, db.get_report(rid), a) is True
        r = db.get_report(rid)
        assert r["region"] == "강원 홍천군" and r["reported_region"] == "강원 평창군" and abs(r["lat"] - 37.74) < 0.05
        assert Service._apply_event_region(f, r, a) is False                                    # 두 번 옮기지 않는다
        db.conn.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
