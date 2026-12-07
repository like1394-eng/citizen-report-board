"""도로 CCTV 기준점(app/places.py) 시험: 제보 장소의 읍면동·리·역 → 시군구청 → 시군구 경계 중심.
지명 사전(app/geo_places.json)을 그대로 쓴다. 외부 서버에 접속하지 않는다.
    python tests/test_places.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import places  # noqa: E402
from app import regions  # noqa: E402


def test_region_only_uses_town_hall_not_boundary_center():
    b = places.basis("제주 제주시")
    assert b["kind"] == "hall" and b["label"] == "제주시청"
    c = regions.resolve("제주 제주시")
    assert places.km(c["lat"], c["lon"], b["lat"], b["lon"]) > 5      # 경계 중심은 한라산 쪽으로 7km 남쪽
    assert 33.49 < b["lat"] < 33.51                                    # 제주시청은 해안 시가지


def test_place_names_narrow_to_dong_ri_station():
    cases = {
        ("전북 익산시", "전북 익산시 모현동"): "모현동",
        ("충북 청주시", "충북 청주시 복대1동"): "복대1동",
        ("충남 천안시", "천안시 두정역 일대"): "두정역",
        ("전북 임실군", "전북 임실군 관촌면 상월리"): "상월리",       # 면보다 리가 더 구체적
        ("제주 제주시", "제주 제주시 함덕"): "함덕리",                # 끝말(리) 없이 써도
    }
    for (reg, place), want in cases.items():
        b = places.basis(reg, place)
        assert b["kind"] == "place" and b["label"] == want, (reg, place, b)
        h = places.hall(reg)
        assert places.km(h["lat"], h["lon"], b["lat"], b["lon"]) <= places.MAX_KM


def test_same_name_elsewhere_is_not_chosen():
    # 상월리는 전남·전북·경북에 다 있다 → 임실 제보는 임실 것
    b = places.basis("전북 임실군", "관촌면 상월리")
    assert 35.6 < b["lat"] < 35.9 and 127.1 < b["lon"] < 127.4


def test_vague_place_falls_back_to_hall_and_unknown_region_to_none():
    for p in ("전북 정읍시 도로변", "충남 서산시 주택 마당(감나무)", "", "산방산"):
        assert places.basis("전북 정읍시", p)["kind"] == "hall"
    assert places.basis("어딘지 모름") is None
    for p in ("아파트 거실 통창문", "우리집 베란다 창문"):        # 집 안·사물은 지명이 아님: 시군구청 기준, '못 찾음' 안내도 없음 (2026-11-30)
        b = places.basis("부산 강서구", p)
        assert b["kind"] == "hall" and "missed" not in b, b


def test_regions_without_hall_use_boundary_center():
    b = places.basis("인천 옹진군")              # 군청이 군 밖(육지)에 있는 섬 지역
    assert b["kind"] == "center"


def test_point_to_district_for_same_place_names():
    """좌표 → 시군구 (CCTV 이름 일치 확인용): 고잔 = 인천 남동구 고잔동 · 안산 고잔동 · 평택 청북읍 고잔리"""
    assert places.sgg_at(37.3995, 126.6935) == ("인천광역시", "남동구")
    assert places.sgg_at(37.3166, 126.8346) == ("경기도", "안산시")
    assert places.sgg_at(37.0637, 126.889) == ("경기도", "평택시")
    assert places.sgg_at(36.48, 127.289) == ("세종특별자치시", None)
    chk = places.area_check("인천 남동구")
    assert chk(37.3995, 126.6935) is True and chk(37.0637, 126.889) is False
    assert places.area_check("세종")(36.48, 127.289) is True
    assert places.sgg_at(35.0, 125.0) is None                      # 바다 위


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
