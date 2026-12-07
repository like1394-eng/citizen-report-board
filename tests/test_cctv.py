"""도로 CCTV(app/cctv.py) 시험. ITS 서버에 접속하지 않는다 (호출 부분은 가짜로 바꿔 끼움).
    python tests/test_cctv.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import cctv as cc  # noqa: E402

ITS_SAMPLE = [
    {"coordx": 126.7766, "coordy": 37.8445, "cctvtype": 4, "cctvformat": "HLS", "cctvname": "[국도1호선] 파주 통일공원앞", "cctvurl": "https://cctvsec.ktict.co.kr/1/aaa"},
    {"coordx": 126.7801, "coordy": 37.8402, "cctvtype": 4, "cctvformat": "HLS", "cctvname": "[국도1호선] 파주 문산사거리", "cctvurl": "https://cctvsec.ktict.co.kr/2/bbb"},
    {"coordx": "", "coordy": 37.0, "cctvname": "좌표 없음", "cctvurl": "x"},
    {"coordx": 127.4880, "coordy": 36.1060, "cctvtype": 4, "cctvformat": "HLS", "cctvname": "[국도37] 금산 양전교차로", "cctvurl": "https://cctvsec.ktict.co.kr/3/ccc"},
    {"coordx": 126.7140, "coordy": 34.3280, "cctvtype": 4, "cctvformat": "HLS", "cctvname": "[국도 13호선] 완도교차로", "cctvurl": "https://cctvsec.ktict.co.kr/4/ddd"},
]


def _cfg(tmp):
    return {"cctv": {"enabled": True, "api_key_env": "X_ITS_TEST_KEY", "cache": str(Path(tmp) / "cctv.json"), "daily_limit": 20}}


def test_parse_drops_bad_rows_and_ids_are_stable():
    cams = cc.parse(ITS_SAMPLE, "its")
    assert len(cams) == 4 and all(c["kind"] == "its" for c in cams)
    assert cc.parse(ITS_SAMPLE, "its")[0]["id"] == cams[0]["id"]           # 같은 카메라는 늘 같은 번호
    assert cc.parse(ITS_SAMPLE, "ex")[0]["id"] != cams[0]["id"]            # 고속도로/국도는 다른 번호


def test_single_camera_response_is_an_object_not_a_list():
    one = {"response": {"coordtype": 1, "datacount": 1, "data": ITS_SAMPLE[0]}}
    assert [c["name"] for c in cc.response_rows(one, "its")] == ["[국도1호선] 파주 통일공원앞"]
    assert cc.response_rows({"response": {"coordtype": 1, "datacount": 0}}, "its") == []


def test_place_stems_keep_only_specific_names():
    assert cc.place_stems("경기 파주시", "파주 통일공원 앞 도로") == ["통일공원"]     # 지역 이름(파주)·일반 단어(앞·도로)는 뺀다
    assert cc.place_stems("충남 천안시", "천안시 두정역 일대") == ["두정"]             # '두정역' → '두정' 으로 카메라 이름과 비교
    assert cc.place_stems("전북 정읍시", "전북 정읍시 도로변") == []
    assert cc.place_stems("충남 서산시", "충남 서산시 주택 마당(감나무)") == ["감나무"]


def test_rank_puts_name_match_first_and_skips_far_cameras():
    cams = cc.parse(ITS_SAMPLE, "its")
    rows = cc.rank(cams, 37.83, 126.79, cc.place_stems("경기 파주시", "통일공원 앞"), n=5, max_km=25)
    assert rows[0]["name"].endswith("통일공원앞") and rows[0]["match"] == "통일공원"
    assert all(r["km"] < 25 for r in rows)
    # 제주처럼 25km·50km 안에 카메라가 없으면 100km 밖 완도를 보여 주지 않는다
    assert cc.rank(cams, 33.50, 126.53, [], n=5, max_km=25) == []


def test_same_place_name_elsewhere_is_not_put_first():
    """같은 지명: 인천 남동구 '고잔동' 화재에 평택 청북읍 고잔리의 '고잔1교'(약 40km)를 맨 위로 올리지 않는다 (2026-12-06)"""
    from app import places
    cams = [{"id": "a", "kind": "ex", "name": "[서해안선] 고잔1교", "lat": 37.0637, "lon": 126.889},
            {"id": "b", "kind": "ex", "name": "[영동선] 서창JC", "lat": 37.4310, "lon": 126.7370},
            {"id": "c", "kind": "ex", "name": "[영동선] 논현교", "lat": 37.4050, "lon": 126.7330}]
    area = places.area_check("인천 남동구")
    for precise in (True, False):
        rows = cc.rank(cams, 37.3995, 126.6935, ["고잔"], n=5, max_km=25, area=area, precise=precise)
        assert [r["name"] for r in rows] == ["[영동선] 논현교", "[영동선] 서창JC"] and all(r["match"] is None for r in rows)
    # 같은 시군구 안이면 멀어도(넓은 군, 기준점이 군청) 이름 일치로 맨 위
    inside = lambda la, lo: True  # noqa: E731
    rows = cc.rank(cams, 37.43, 126.70, ["고잔"], n=5, max_km=25, area=inside, precise=False)
    assert rows[0]["name"] == "[서해안선] 고잔1교" and rows[0]["match"] == "고잔"
    # 지역을 모르면(area 없음) 8km 안의 이름 일치만 인정
    rows = cc.rank(cams, 37.3995, 126.6935, ["논현"], n=5, max_km=25)
    assert rows[0]["name"] == "[영동선] 논현교" and rows[0]["match"] == "논현"


def test_name_hit_matches_word_starts_not_routes_or_middles():
    assert cc.name_hit(["해안"], "[서해안선] 고잔1교") is None          # 노선 이름에 맞던 것
    assert cc.name_hit(["목동"], "[영동선] 이목동") is None             # 낱말 중간
    assert cc.name_hit(["산곡"], "[중부선] 하산곡") is None
    assert cc.name_hit(["고잔"], "[서해안선] 고잔1교") == "고잔"
    assert cc.name_hit(["모현"], "[세종포천선] [포천]모현터널(포천 1)") == "모현"   # 붙은 대괄호
    assert cc.name_hit(["의성봉양"], "[국도5] 의성 봉양교차로") == "의성봉양"       # 띄어 쓴 두 낱말


def test_daily_limit_stops_calls_before_quota():
    with tempfile.TemporaryDirectory() as tmp:
        c = cc.Cctv(_cfg(tmp))
        for _ in range(19):            # 한도 20건의 95% = 19건까지
            c._count_call()
        try:
            c._count_call()
        except RuntimeError as e:
            assert "한도" in str(e)
        else:
            raise AssertionError("한도에 닿았는데 멈추지 않음")


def test_refresh_saves_list_and_stream_reuses_then_refreshes_url():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["X_ITS_TEST_KEY"] = "dummy"
        calls = []
        try:
            c = cc.Cctv(_cfg(tmp))

            def fake(kind, box, timeout=30):
                calls.append((kind, box))
                c._count_call()
                rows = ITS_SAMPLE if kind == "its" else []
                return cc.parse([{**r, "cctvurl": (r["cctvurl"] + f"?t={len(calls)}") if r["cctvurl"] else ""} for r in rows], kind)

            c._call = fake
            assert c.stale() and c.refresh() and len(c.cams) == 4 and len(calls) == 2
            saved = json.loads(Path(tmp, "cctv.json").read_text(encoding="utf-8"))
            assert len(saved["cams"]) == 4 and "url" not in saved["cams"][0]   # 만료되는 영상 주소는 저장하지 않는다
            cid = c.cams[0]["id"]
            s1 = c.stream(cid)                       # 목록을 받은 직후라 주소를 다시 묻지 않는다
            assert len(calls) == 2 and s1["url"].endswith("t=2")
            c.by_id[cid]["url_at"] = time.time() * 1000 - 3600 * 1000    # 한 시간 지난 주소
            s2 = c.stream(cid)
            assert len(calls) == 3 and s2["url"] != s1["url"] and calls[-1][0] == "its"
            s3 = c.stream(cid, fresh=True)          # 영상이 끊겨 다시 연결할 때는 방금 받은 주소라도 새로 받는다
            assert len(calls) == 4 and s3["url"] != s2["url"]
            # 다시 켜도 목록은 파일에서 읽고(호출 없음), 영상 주소는 새로 받는다
            c2 = cc.Cctv(_cfg(tmp))
            assert len(c2.cams) == 4 and not c2.stale() and not c2.by_id[cid].get("url")
            assert c2.summary()["calls_today"] == 4                  # 오늘 호출 수는 재시작해도 이어서 센다
        finally:
            os.environ.pop("X_ITS_TEST_KEY", None)


def test_no_key_and_its_error_messages():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.pop("X_ITS_TEST_KEY", None)
        c = cc.Cctv(_cfg(tmp))
        assert c.summary()["nokey"] is True and c.refresh() is False
        msg = cc._its_error(401, json.dumps({"header": {"resultCode": 4009, "resultMsg": "..."}}).encode())
        assert "CCTV 화상자료" in msg


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
