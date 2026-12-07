"""건물 정보(app/building.py) 시험. 공공데이터포털·브이월드에 접속하지 않는다 (호출 부분은 가짜로 바꿔 끼움).
    python tests/test_building.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import building as bd  # noqa: E402

# 2026-12-07 실제 응답(인천 남동구 고잔동 257-38)에서 필요한 칸만 옮김
GOJAN = {"platPlc": "인천광역시 남동구 고잔동 257-38번지", "newPlatPlc": "인천광역시 남동구 청능대로458번길 51 (고잔동)", "bldNm": "소망코딩",
         "dongNm": " ", "mainAtchGbCd": "0", "regstrKindCdNm": "일반건축물", "strctCdNm": "일반철골구조", "etcStrct": "일반철골구조",
         "mainPurpsCdNm": "공장", "etcPurps": "공장", "roofCdNm": "기타지붕", "etcRoof": "기타지붕", "grndFlrCnt": 3, "ugrndFlrCnt": 0,
         "totArea": 618.75, "heit": 15.2, "hhldCnt": 0, "emgenUseElvtCnt": 0, "useAprDay": "20050914", "pmsDay": "20050421",
         "rserthqkDsgnApplyYn": "0"}


def apt(dong, floors, hh, area, year="19940620", quake="0"):
    return {"bldNm": "흰돌마을", "dongNm": dong, "mainAtchGbCd": "0", "mainPurpsCdNm": "공동주택", "etcPurps": "아파트", "strctCdNm": "철근콘크리트구조",
            "grndFlrCnt": floors, "ugrndFlrCnt": 1, "totArea": area, "heit": 39.2, "hhldCnt": hh, "useAprDay": year, "rserthqkDsgnApplyYn": quake}


def test_pnu_to_query():
    assert bd.pnu_parts("2820011100102570038") == {"sigunguCd": "28200", "bjdongCd": "11100", "platGbCd": "0", "bun": "0257", "ji": "0038"}
    assert bd.pnu_parts("4146125021200120000")["platGbCd"] == "1"          # 필지 '2'(산) → 대장 '1'(산)
    assert bd.pnu_parts("28200") is None and bd.pnu_parts("") is None


def test_one_building_line():
    b = bd.parse_titles([GOJAN])
    assert b[0]["approved"] == "2005-09-14" and b[0]["quake"] is False and b[0]["panel"] is False
    s = bd.summary(b)
    assert s["line"] == "소망코딩 · 공장 · 일반철골구조 · 지상 3층 · 연면적 619㎡ · 높이 15.2m · 2005년 사용승인 · 내진설계 미적용"
    assert s["count"] == 1


def test_several_buildings_are_grouped_and_attached_ones_left_out():
    items = [apt("301동", 15, 90, 9000), apt("302동", 14, 84, 8758), apt("303동", 12, 70, 7000, year="20030101"),
             {"bldNm": "흰돌마을", "dongNm": "관리동", "mainAtchGbCd": "1", "mainPurpsCdNm": "부대시설", "totArea": 300, "etcRoof": "샌드위치판넬"}]
    s = bd.summary(bd.parse_titles(items))
    assert s["count"] == 3 and len(s["lines"]) == 3                       # 부속 건축물(관리동)은 동 수에 넣지 않는다
    assert s["line"] == "흰돌마을 건물 3동 · 공동주택 · 최고 지상 15층·지하 1층 · 연면적 합계 24,758㎡ · 244세대 · 1994~2003년 사용승인 · 내진설계 미적용"
    assert s["panel"] is True                                             # 부속 건물이라도 샌드위치 패널이 적혀 있으면 알린다
    assert s["lines"][0].startswith("흰돌마을 301동 · 공동주택(아파트)") and s["lines"][2].startswith("흰돌마을 303동")


class FakeVW:
    def __init__(self, lot):
        self.lot, self.last_error, self.asked = lot, "", 0

    def parcel(self, lat, lon):
        self.asked += 1
        return self.lot


def _bld(tmp, rows):
    b = bd.Building({"building": {"cache": str(Path(tmp) / "b.json")}})
    b.key = lambda: "test"
    b.calls = 0

    def fetch(parts):
        b.calls += 1
        return rows
    b._fetch = fetch
    return b


def test_only_address_or_unique_building_name_is_looked_up():
    lot = {"pnu": "2820011100102570038", "addr": "인천광역시 남동구 고잔동 257-38", "jimok": "장"}
    with tempfile.TemporaryDirectory() as tmp:
        b, vw = _bld(tmp, [GOJAN]), FakeVW(lot)
        base = {"lat": 37.3967, "lon": 126.7086, "kind": "place", "label": "고잔동 257-38", "detail": "제보에 적힌 주소", "src": "address"}
        r = b.for_basis(base, vw)
        assert r["state"] == "ok" and r["line"].startswith("소망코딩 · 공장") and r["lot"] == lot["addr"]
        assert b.for_basis(base, vw)["state"] == "ok" and b.calls == 1        # 같은 필지는 저장해 둔 것으로
        # 동 이름·역(사전 지명)·시군구청 기준은 어느 건물인지 모른다
        assert b.for_basis({**base, "src": None, "label": "고잔동"}, vw)["state"] == "vague"
        assert b.for_basis({**base, "kind": "hall", "src": None}, vw)["state"] == "vague"
        # 브이월드 검색: 같은 이름이 여러 곳이거나 넓은 구역 이름이면 묻지 않는다 ('남동공단' → 그 안의 초등학교가 잡혔음)
        srch = {**base, "src": "search", "label": "남동공단", "same_name": 1}
        assert b.for_basis(srch, vw)["state"] == "vague"
        assert b.for_basis({**srch, "label": "디아뜨크리스탈", "same_name": 3}, vw)["state"] == "vague"
        assert b.for_basis({**srch, "label": "디아뜨크리스탈"}, vw)["state"] == "ok"
        assert b.for_basis(None, vw)["state"] == "vague"


def test_empty_lot_and_errors():
    lot = {"pnu": "2820011100100010000", "addr": "인천광역시 남동구 고잔동 1", "jimok": "도"}
    base = {"lat": 37.39, "lon": 126.70, "kind": "place", "label": "고잔동 1", "detail": "제보에 적힌 주소", "src": "address"}
    with tempfile.TemporaryDirectory() as tmp:
        b = _bld(tmp, [])
        assert b.for_basis(base, FakeVW(lot))["state"] == "none"
        assert b.for_basis(base, FakeVW(None))["state"] == "none"             # 필지를 못 찾음 (바다 등)
        b2 = _bld(tmp, [])

        def boom(parts):
            raise RuntimeError("건축물대장 조회 실패 (HTTP 503)")
        b2._fetch = boom
        b2._cache.pop(lot["pnu"], None)
        r = b2.for_basis(base, FakeVW({**lot, "pnu": "2820011100100020000"}))
        assert r["state"] == "error" and "503" in r["error"]
        b3 = bd.Building({"building": {"enabled": False, "cache": str(Path(tmp) / "c.json")}})
        assert b3.for_basis(base, FakeVW(lot))["state"] == "off"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
