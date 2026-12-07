"""공식 특보 공급부 시험: 정리·가중치·실패 처리, 기상청 특보코드조회 해석(활용가이드 응답 형식 기준).
    python tests/test_official.py
"""
import io
import json
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import official  # noqa: E402
from app.official import Official, build_current, parse_pwncd, zone_key, _items  # noqa: E402


def ev(area, var, command, stress=0, tm="202610190900", seq=1, cancel=0):
    return {"areaCode": area, "warnVar": var, "command": command, "warnStress": stress, "tmFc": tm, "tmSeq": seq, "cancel": cancel}


GWANGMYEONG, SEOUL_SE, GWANGJU_W = "L1010200", "L1100100", "L1130110"


def test_build_current():
    cur = build_current([("서울특별시", "호우주의보"), ("서울특별시", "호우경보"), ("경기", "호우주의보"),
                         ("강원특별자치도", "대설경보"), ("부산광역시", "풍랑주의보")])
    assert cur["서울특별시"]["name"] == "호우경보"          # 한 시도에 여러 개면 가중치가 큰 것
    assert cur["경기도"]["name"] == "호우주의보"            # 약칭도 시도 이름으로 맞춘다
    assert cur["강원도"]["name"] == "대설경보"              # 개편 이름(강원특별자치도)
    assert "부산광역시" not in cur                           # 다루지 않는 특보(풍랑)는 건너뜀


def test_zone_keys():
    assert zone_key(GWANGMYEONG) == "경기 광명시"            # 시·군 단위 특보는 그 시에만
    assert zone_key("L1013710") == "경기 파주시"             # 파주시동북부 → 파주시
    assert zone_key(SEOUL_SE) == "서울특별시"                # 서울동남권은 구 구분이 없어 시도 전체
    assert zone_key(GWANGJU_W) == "광주광역시"
    assert zone_key("L1060000") == "전라북도"                # 전북자치도 → 전라북도
    assert zone_key("S1322200") is None                      # 바다 구역은 다루지 않음


def test_issue_then_end():
    assert parse_pwncd([ev(GWANGMYEONG, 2, 1, 0)]) == [("경기 광명시", "호우주의보")]
    assert parse_pwncd([ev(GWANGMYEONG, 2, 1, 0, seq=1), ev(GWANGMYEONG, 2, 2, 0, tm="202610191500", seq=2)]) == []


def test_upgrade_and_downgrade_in_one_announcement():
    # 주의보 → 경보 (변경발표)
    got = parse_pwncd([ev(GWANGMYEONG, 2, 1, 0, seq=1), ev(GWANGMYEONG, 2, 7, 1, tm="202610191200", seq=2)])
    assert got == [("경기 광명시", "호우경보")]
    # 경보 → 주의보: 같은 발표 안에 '경보 해제'와 '주의보 발표'가 함께 와도 주의보가 남아야 한다 (입력 순서와 무관)
    a, b = ev(GWANGMYEONG, 2, 8, 1, seq=5), ev(GWANGMYEONG, 2, 1, 0, seq=5)
    for evs in ([a, b], [b, a]):
        assert parse_pwncd(evs) == [("경기 광명시", "호우주의보")]


def test_cancelled_events_and_input_order():
    # 해제가 취소되면 특보는 그대로 유지
    got = parse_pwncd([ev(GWANGMYEONG, 2, 1, 0, seq=1), ev(GWANGMYEONG, 2, 2, 0, tm="202610191500", seq=2, cancel=1)])
    assert got == [("경기 광명시", "호우주의보")]
    # 응답이 시간순이 아니어도 시간 기준으로 해석
    got = parse_pwncd([ev(GWANGMYEONG, 2, 2, 0, tm="202610191500", seq=2), ev(GWANGMYEONG, 2, 1, 0, seq=1)])
    assert got == []


def test_unwanted_types_and_unknown_zone_skipped():
    got = parse_pwncd([ev(GWANGMYEONG, 6, 1, 0), ev(GWANGMYEONG, 9, 1, 0), ev("X9999999", 2, 1, 0), ev(SEOUL_SE, 12, 1, 1)])
    assert got == [("서울특별시", "폭염경보")]                # 풍랑·황사는 안 다룸, 모르는 구역은 건너뜀


def test_items_shapes():
    one = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": {"areaCode": "L1010200"}}}}}
    many = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [{"a": 1}, {"a": 2}]}}}}
    empty = {"response": {"header": {"resultCode": "00"}, "body": {"items": ""}}}
    nodata = {"response": {"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}}}
    assert len(_items(one)) == 1 and len(_items(many)) == 2 and _items(empty) == [] and _items(nodata) == []
    try:
        _items({"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}})
        assert False
    except RuntimeError as e:
        assert "30" in str(e)


class _Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _page(items, total):
    return _Resp(json.dumps({"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL_SERVICE"},
                                          "body": {"items": {"item": items}, "totalCount": total}}}).encode())


def test_fetch_kma_pages_and_key_handling():
    os.environ["KMA_API_KEY"] = "abc%2Bdef%3D%3D"   # 포털의 '인코딩 키'를 넣어도 이중 인코딩되면 안 된다
    seen = []
    pages = [_page([ev(GWANGMYEONG, 2, 1, 0, seq=1)], 2), _page([ev(SEOUL_SE, 2, 1, 1, seq=2)], 2)]

    def fake(req, timeout=0):
        seen.append(req.full_url)
        return pages[len(seen) - 1]
    try:
        with mock.patch("urllib.request.urlopen", fake):
            got = official.fetch_kma({"url": "https://example.invalid/getPwnCd", "num_of_rows": 1})
    finally:
        os.environ.pop("KMA_API_KEY", None)
    assert sorted(got) == [("경기 광명시", "호우주의보"), ("서울특별시", "호우경보")]
    assert len(seen) == 2 and "serviceKey=abc%2Bdef%3D%3D" in seen[0] and "%252B" not in seen[0]
    assert "fromTmFc=" in seen[0] and "toTmFc=" in seen[0] and "pageNo=2" in seen[1]


def test_fetch_kma_xml_error_response_is_reported():
    os.environ["KMA_API_KEY"] = "k"
    try:
        with mock.patch("urllib.request.urlopen", lambda r, timeout=0: _Resp(b"<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg></cmmMsgHeader></OpenAPI_ServiceResponse>")):
            try:
                official.fetch_kma({"url": "https://example.invalid/x"})
                assert False
            except RuntimeError as e:
                assert "JSON" in str(e) and "SERVICE ERROR" in str(e)
    finally:
        os.environ.pop("KMA_API_KEY", None)


def test_static_empty_means_no_official():
    o = Official({"official": {"source": "static", "static": []}})
    assert o.current == {} and not o.fast_mode() and o.status["ok"] is True


def test_server_does_not_wait_for_kma_at_startup():
    # 서버는 refresh_now=False 로 만들어 기상청을 기다리지 않고 바로 켜진다 (첫 갱신은 official_loop 가 켜진 직후에)
    import time as _t
    os.environ["KMA_API_KEY"] = "test-key-not-real"
    try:
        t = _t.time()
        o = Official({"official": {"source": "kma", "kma": {"url": "http://10.255.255.1:9/none", "timeout": 30}}}, refresh_now=False)
        assert _t.time() - t < 1 and o.status["ok"] is None and o.current == {}
        s = Official({"official": {"source": "static", "static": []}}, refresh_now=False)   # 직접 입력은 바로 읽는다
        assert s.status["ok"] is True
    finally:
        os.environ.pop("KMA_API_KEY", None)


def test_kma_without_key_reports_status_and_keeps_old_values():
    os.environ.pop("KMA_API_KEY", None)
    o = Official({"official": {"source": "kma", "kma": {"url": "https://example.invalid/x"}}})
    o.current = {"서울특별시": {"name": "호우경보", "types": ["호우"], "weight": 0.7}}
    assert o.refresh() is False
    assert o.status["ok"] is False and "KMA_API_KEY" in o.status["last_error"]
    assert "서울특별시" in o.current                          # 갱신 실패해도 기존 특보를 지우지 않는다


def test_kma_network_error_keeps_old_values():
    os.environ["KMA_API_KEY"] = "test-key-not-real"
    try:
        o = Official({"official": {"source": "kma", "kma": {"url": "http://127.0.0.1:9/none"}}})
        o.current = {"경기도": {"name": "호우주의보", "types": ["호우"], "weight": 0.4}}
        assert o.refresh() is False and "경기도" in o.current and o.status["ok"] is False
    finally:
        os.environ.pop("KMA_API_KEY", None)


def test_scoring_uses_city_then_province_key():
    from app.scoring import score_regions
    now = 1_000_000_000_000.0
    rep = lambda region, prov, i: {"id": i, "region": region, "province": prov, "lat": 37.0, "lon": 127.0, "status": "done",
                                   "posted_at": now - 60000, "media": [],
                                   "analysis": {"relevant": True, "disaster_type": "호우", "severity": 3, "confidence": 0.6,
                                                "media_severity": 0, "flags": [], "summary": "x"}}
    sc = {"window_min": 90, "half_life_min": 30, "spike_window_min": 30, "thresholds": {"관심": 1.4, "주의": 2.4, "경계": 3.2, "심각": 4.0},
          "dismiss_rearm": 0.6}
    reps = [rep("경기 광명시", "경기도", 1), rep("경기 수원시", "경기도", 2), rep("서울 강남구", "서울특별시", 3)]
    off = {"경기 광명시": {"name": "호우경보", "types": ["호우"], "weight": 0.7}, "서울특별시": {"name": "호우주의보", "types": ["호우"], "weight": 0.4}}
    by = {s["name"]: s for s in score_regions(reps, off, sc, {}, now)}
    parts = lambda n: {p["k"].split(" (")[0]: p["v"] for p in by[n]["parts"]}["공식 특보 일치"]
    assert parts("경기 광명시") == 0.7 and parts("경기 수원시") == 0.0 and parts("서울 강남구") == 0.4


def test_scoring_explains_each_report():
    """상황판의 '왜 이 점수인가' 설명에 쓰는 제보별 계산 내용 (items)이 점수와 맞는지."""
    from app.scoring import score_regions
    now = 1_000_000_000_000.0
    def rep(i, sev, ago, flags=(), dtype="호우"):
        return {"id": i, "region": "경기 고양시", "province": "경기도", "lat": 37.0, "lon": 127.0, "status": "done",
                "posted_at": now - ago * 60000, "media": [],
                "analysis": {"relevant": True, "disaster_type": dtype, "severity": sev, "confidence": 0.6,
                             "media_severity": 0, "flags": list(flags), "summary": f"제보{i}"}}
    sc = {"window_min": 90, "half_life_min": 30, "spike_window_min": 30, "thresholds": {"관심": 1.4, "주의": 2.4, "경계": 3.2, "심각": 4.0},
          "dismiss_rearm": 0.6}
    s = score_regions([rep(1, 4, 0), rep(2, 3, 30, flags=["과거사진의심"]), rep(3, 2, 10, dtype="강풍")], {}, sc, {}, now)[0]
    by = {i["id"]: i for i in s["items"]}
    assert [i["id"] for i in s["items"]][0] == 1 and by[1]["top"] and not by[2]["top"]
    assert abs(by[1]["w"] - 4 * 0.6) < 1e-6                         # 심각도 × 신뢰도 × (감쇠 1) × (감점 1)
    assert abs(by[2]["decay"] - 0.5) < 1e-3 and abs(by[2]["pen"] - 0.3) < 1e-6   # 30분 → 절반, 과거 사진 의심 → 30%
    assert by[2]["pen_reasons"] and by[3]["same"] is False         # 다른 유형은 '같은 유형 합의'에서 빠진다고 표시
    assert s["raw_level"] >= s["level"] and "spike_n" in s and s["off_name"] == ""


def test_parse_details_gives_zone_and_times():
    from app.official import parse_details
    it = ev(GWANGMYEONG, 2, 1, 0)
    it.update(areaName="광명시", tmFc=202610191800, startTime=202610192000)
    got = parse_details([it])
    assert got == [{"code": GWANGMYEONG, "key": "경기 광명시", "area": "광명시", "kind": "호우", "name": "호우주의보",
                    "tm_fc": 202610191800, "start": 202610192000, "ref": False}]
    ended = ev(GWANGMYEONG, 2, 2, 0, tm="202610192100", seq=2)
    assert parse_details([it, ended]) == []            # 해제되면 풍선 목록에서도 빠진다


def test_jeju_zones_become_city_points():
    # 제주 구역은 표에 시 이름이 없어 시도 전체로 처리되던 것을, 지도에 찍을 수 있게 제주시·서귀포시로 맞춘다
    assert zone_key("L1091310") == "제주 제주시"     # 제주시남부
    assert zone_key("L1091410") == "제주 서귀포시"   # 서귀포시남부
    assert zone_key("L1091000") == "제주 제주시"     # 추자도


def test_parse_details_keeps_sea_warnings_as_reference():
    from app.official import parse_details
    sea = ev("S1323100", 6, 1, 0)
    sea.update(areaName="제주도북부앞바다", tmFc=202610190600, startTime=202610190900)
    assert parse_pwncd([sea]) == []                                  # 점수에는 쓰지 않는다
    got = parse_details([sea])
    assert got and got[0]["ref"] and got[0]["name"] == "풍랑주의보" and got[0]["area"] == "제주도북부앞바다"


HUB_SAMPLE = """#기준시각:202611051429
#START7777
# REG_UP  REG_UP_KO----  REG_ID    REG_KO-----  TM_FC         TM_EF         WRN     LVL       CMD   ED_TM
S1310000, 남해동부전해상   , S1312010, 남해동부안쪽먼바다 , 202611050700, 202611050900, 풍랑  , 주의    , 발표, 07일 늦은 오후(15시~18시),=
S1230000, 서해남부전해상   , S1232210, 서해남부남쪽안쪽먼바다, 202611051000, 202611060558, 풍랑  , 예비    , 발표,  ,=
"""


def test_hub_now_gives_release_notice_and_prelim():
    from app.official import parse_hub_now, hub_extras
    rows = parse_hub_now(HUB_SAMPLE)
    assert len(rows) == 2 and rows[0]["code"] == "S1312010"
    end, prelim = hub_extras(rows)
    assert end == {("S1312010", "풍랑"): "07일 늦은 오후(15시~18시)"}      # 해제 예고는 발효 중인 특보에만
    assert prelim == [{"code": "S1232210", "area": "서해남부남쪽안쪽먼바다", "kind": "풍랑", "tm_fc": 202611051000, "eff": "11/06 새벽(00~06시)"}]


def test_sea_zones_get_reference_position_but_no_score():
    from app.official import parse_details, SEA_POS
    sea = ev("S1323100", 6, 1, 0)
    sea.update(areaName="제주도북부앞바다", tmFc=202611050700, startTime=202611050900)
    d = parse_details([sea])[0]
    assert d["ref"] and (d["lat"], d["lon"]) == SEA_POS["S1323100"]
    assert parse_pwncd([sea]) == []                                        # 바다 특보는 점수에 쓰지 않는다
    assert len(SEA_POS) == 44                                              # 앞바다 25 + 먼바다 19
    assert all(32 < la < 39 and 123 < lo < 132.5 for la, lo in SEA_POS.values())


def test_dust_warning_is_reference_with_land_position():
    from app.official import parse_details
    d1 = ev(GWANGMYEONG, 9, 1, 0)
    d1.update(areaName="광명시", tmFc=202611050900, startTime=202611051100)
    d2 = ev(SEOUL_SE, 9, 1, 1)
    got = {x["code"]: x for x in parse_details([d1, d2])}
    assert got[GWANGMYEONG]["ref"] and got[GWANGMYEONG]["kind"] == "황사" and got[GWANGMYEONG]["lat"] and got[GWANGMYEONG]["lon"]
    assert got[SEOUL_SE]["name"] == "황사경보" and 37 < got[SEOUL_SE]["lat"] < 38   # 시도 단위 구역은 시도 안 시·군 평균 위치
    assert parse_pwncd([d1, d2]) == []                                              # 황사는 점수에 쓰지 않는다


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)

