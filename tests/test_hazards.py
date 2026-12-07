"""태풍·지진·산사태 예보 연동(app/hazards.py) 시험. 실제 서버에는 접속하지 않고 가짜 응답을 쓴다.
    python tests/test_hazards.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import hazards as hz  # noqa: E402

NOW = time.time() * 1000


def kst(ms, digits=12):
    return time.strftime("%Y%m%d%H%M%S", time.gmtime(ms / 1000 + 9 * 3600))[:digits]


def typ(no, tm_ago_h, seq, lat=18.1, lon=130.2, name="참피"):
    return {"typSeq": no, "tmFc": kst(NOW - tm_ago_h * 3600000), "tmSeq": seq, "typName": name, "typEn": "CHAMPI", "typLat": lat, "typLon": lon,
            "typLoc": "오키나와 남남동쪽 970km 해상", "typDir": "WNW", "typSp": 28, "typPs": 900, "typWs": 59,
            "typ15": 510, "typ15er": 410, "typ15ed": "SW", "typ25": 200, "typ25er": 180, "typ25ed": "SW",
            "typTm": int(kst(NOW - tm_ago_h * 3600000 - 3600000)), "rem": "다음 정보는 16시경|", "img": "http://x/a.png"}


def test_items_of_codes():
    ok = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [{"a": 1}, {"a": 2}]}}}}
    assert hz.items_of(ok) == [{"a": 1}, {"a": 2}]
    one = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": {"a": 1}}}}}
    assert hz.items_of(one) == [{"a": 1}]
    assert hz.items_of({"response": {"header": {"resultCode": "03", "resultMsg": "NODATA"}}}) == []
    assert hz.items_of({"response": {"header": {"resultCode": "00"}, "body": {"items": ""}}}) == []
    try:
        hz.items_of({"response": {"header": {"resultCode": "99", "resultMsg": "최대 조회 기간은 오늘 기준으로 3일 전까지입니다."}}})
        assert False
    except RuntimeError as e:
        assert "99" in str(e) and "3일" in str(e)


def test_typhoon_keeps_latest_per_number_and_drops_stale():
    items = [typ(30, 30, 22), typ(30, 6, 24, lat=19.0), typ(30, 18, 23, lat=18.5),     # 30호: 가장 최근(24호 통보문)만
             typ(29, 60, 40, name="옛태풍"),                                           # 60시간 전 통보문 → 이미 끝난 태풍
             typ(31, 3, 2, lat=25.0, lon=128.0, name="새태풍")]
    out = hz.parse_typhoons(items, NOW)
    assert [t["no"] for t in out] == [30, 31]
    t = out[0]
    assert t["lat"] == 19.0 and t["name"] == "참피" and t["wind"] == 59 and t["pressure"] == 900
    assert t["r15"] == [510, 410, "SW"] and t["r25"][0] == 200 and t["rem"] == "다음 정보는 16시경"
    assert 1500 < t["to_jeju_km"] < 2000
    assert hz.parse_typhoons([{"typSeq": "x"}], NOW) == []                           # 깨진 항목은 건너뜀


def test_typhoon_ended_is_hidden_but_active_is_never_hidden():
    active = typ(30, 3, 24)
    active["rem"] = "다음 정보는 오늘(21일) 16시경에 발표될 예정임.|"             # 실제 진행 중 태풍의 문구
    assert not hz.typhoon_ended(active)
    # 진행 중 통보문에 '변질될 것으로 예상' 같은 예보 표현이 있어도 지우면 안 된다
    forecast = {**typ(30, 3, 24), "rem": "다음 정보는 22일 04시경 발표 예정임. 태풍은 24일경 온대저기압으로 변질될 것으로 예상됨."}
    assert not hz.typhoon_ended(forecast)
    for rem in ("제30호 태풍 참피는 소멸하였음.", "온대저기압으로 변질되었음", "이 태풍에 대한 정보는 이번이 마지막임.", "태풍정보 발표를 종료함", "더 이상 태풍 정보를 발표하지 않음"):
        assert hz.typhoon_ended({**typ(30, 3, 24), "rem": rem}), rem
    assert not hz.typhoon_ended({**typ(30, 3, 24), "rem": ""})                      # 알 수 없으면 지우지 않음
    out = hz.parse_typhoons([{**typ(30, 3, 24), "rem": "소멸하였음"}, typ(31, 2, 5, name="새태풍")], NOW)
    assert [t["no"] for t in out] == [31]                                            # 끝난 태풍만 빠짐
    # 가장 새 통보문이 종료 통보문이면, 그 앞의 진행 통보문이 남아 있어도 태풍을 띄우지 않음
    seq = [{**typ(30, 9, 23), "rem": "다음 정보는 16시경에 발표될 예정임."}, {**typ(30, 3, 24), "rem": "제30호 태풍은 소멸하였음."}]
    assert hz.parse_typhoons(seq, NOW) == []


def test_quakes_foreign_detection_and_order():
    items = [{"fcTp": 2, "tmEqk": 20261020132038, "tmSeq": 5, "lat": -14.0, "lon": 165.5, "loc": "바누아투", "mt": 6.3, "inT": "", "rem": "국내영향없음. USGS"},
             {"fcTp": 3, "tmEqk": 20261021074514, "tmSeq": 6, "lat": 35.56, "lon": 125.34, "loc": "전북 군산시 어청도 남서쪽 85km 해역", "mt": 2.6, "inT": "최대진도 Ⅰ", "rem": "지진피해 없을 것으로 예상됨"},
             {"fcTp": 3, "tmEqk": "깨진값", "lat": 1, "lon": 1}]
    q = hz.parse_quakes(items)
    assert len(q) == 2 and q[0]["loc"].startswith("전북") and not q[0]["foreign"] and q[1]["foreign"]
    assert q[0]["at"] > q[1]["at"] and q[0]["mag"] == 2.6


def test_landslide_issue_then_release():
    items = [{"ocrnFrcstIssuInsttNm": "경기도 용인시", "frcstIssuKindNm": "주의보", "frcstIssuStts": "발령", "frstFrcstIssuDt": "2026-10-19"},
             {"ocrnFrcstIssuInsttNm": "경기도 용인시", "frcstIssuKindNm": "주의보", "frcstIssuStts": "해제", "frstFrcstIssuDt": "2026-10-20"},   # 나중에 해제
             {"ocrnFrcstIssuInsttNm": "경상북도 상주시", "frcstIssuKindNm": "경보", "frcstIssuStts": "발령", "frstFrcstIssuDt": "2026-10-20"},
             {"ocrnFrcstIssuInsttNm": "강원도 홍천군", "frcstIssuKindNm": "주의보", "frcstIssuStts": "해제", "frstFrcstIssuDt": "2026-10-01"}]
    out = hz.parse_landslide(items)
    assert [x["org"] for x in out] == ["경상북도 상주시"] and out[0]["kind"] == "경보"


def test_hazards_end_to_end_keep_previous_and_status():
    real = hz._http_json
    mode = {"fail": False}

    def fake(url, timeout=25):
        if mode["fail"]:
            raise OSError("network down")
        if "TyphoonInfoService" in url:
            return {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [typ(30, 3, 24)]}}}}
        if "EqkInfoService" in url:
            return {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [
                {"fcTp": 3, "tmEqk": int(kst(NOW - 600000, 14)), "tmSeq": 1, "lat": 35.5, "lon": 125.3, "loc": "군산 해역", "mt": 3.1, "rem": ""}]}}}}
        raise RuntimeError("등록되지 않은 서비스키 (HTTP 403)")
    hz._http_json = fake
    os.environ["KMA_API_KEY"] = "k%2Fk"
    try:
        h = hz.Hazards({"hazards": {"enabled": True, "typhoon": {"refresh_sec": 60}, "quake": {"refresh_sec": 60}, "landslide": {"refresh_sec": 60}, "snow": {"enabled": False}}})
        assert h.refresh(NOW) is True
        s = h.summary()
        assert len(s["typhoons"]) == 1 and len(s["quakes"]) == 1 and s["landslides"] == []
        assert s["status"]["typhoon"]["ok"] and s["status"]["quake"]["ok"]
        assert s["status"]["landslide"]["ok"] is False and "403" in s["status"]["landslide"]["last_error"]
        assert h.refresh(NOW + 1000) is False                              # 주기(60초) 전에는 다시 받지 않음
        mode["fail"] = True
        h.refresh(NOW + 120000)                                            # 실패해도 이전 값을 지우지 않음
        s = h.summary()
        assert len(s["typhoons"]) == 1 and s["status"]["typhoon"]["ok"] is False
    finally:
        hz._http_json = real
        os.environ.pop("KMA_API_KEY", None)


def test_missing_key_and_disabled():
    os.environ.pop("KMA_API_KEY", None)
    os.environ.pop("KMA_HUB_KEY", None)
    os.environ.pop("SAFETYDATA_KEY", None)
    h = hz.Hazards({"hazards": {"enabled": True, "wildfire": {"enabled": False}}})        # 산불은 기사 검색(인터넷)도 쓰므로 여기서는 끈다
    on = {k: st for k, st in h.status.items() if st["enabled"]}
    assert on and all(st["nokey"] for st in on.values())
    h.refresh(NOW)
    assert all(st["ok"] is False and st["nokey"] for st in on.values()) and h.summary()["typhoons"] == []
    off = hz.Hazards({"hazards": {"enabled": False}})
    assert off.refresh(NOW) is False and not any(st["enabled"] for st in off.status.values())


SNOW_TOT = """#START7777
#  기상청 적설관측자료
# YYMMDDHHMI    STN               STN           LON           LAT       STN      SD
202610211000,    42,       군산오식도, 126.59722000,  35.93638000, 000-----,    0.0,=
202610211000,   100,           대관령, 128.71834000,  37.67713000, 000-----,   12.5,=
202610211000,   101,             춘천, 127.73570000,  37.90262000, 000-----,   -9.0,=
202610211000,   105,             강릉, 128.89000000,  37.75000000, 000-----,    3.0,=
#7777END
""".encode("euc-kr")
SNOW_24H = """#START7777
202610211000,   100,           대관령, 128.71834000,  37.67713000, 000-----,   21.0,=
202610211000,   105,             강릉, 128.89000000,  37.75000000, 000-----,    0.0,=
202610211000,    42,       군산오식도, 126.59722000,  35.93638000, 000-----,   -9.0,=
""".encode("euc-kr")


def test_snow_parse_and_fetch_keep_only_snowy_stations():
    obs, rows = hz.parse_snow(SNOW_TOT)                                   # EUC-KR 한글 지점명, 줄 끝의 '=' 와 머리글 줄
    assert obs == "202610211000" and len(rows) == 4 and rows[1]["name"] == "대관령" and rows[1]["sd"] == 12.5
    assert rows[2]["sd"] is None                                         # -9.0 = 관측 없음
    assert hz.parse_snow(b"") == (None, []) and hz.parse_snow("# 머리글만") == (None, [])
    real = hz._http_bytes
    hz._http_bytes = lambda url, timeout=30: SNOW_TOT if "sd=tot" in url else SNOW_24H
    os.environ["KMA_HUB_KEY"] = "hubkey"
    try:
        s = hz.fetch_snow({"api_key_env": "KMA_HUB_KEY"}, NOW)
        assert s["obs"] == "202610211000" and s["total"] == 4 and s["max"] == 12.5
        assert {x["name"]: (x["sd"], x["sd24"]) for x in s["stations"]} == {"대관령": (12.5, 21.0), "강릉": (3.0, 0.0)}   # 눈 없는 지점은 보내지 않음
        assert {x["name"] for x in hz.fetch_snow({"api_key_env": "KMA_HUB_KEY", "min_cm": 5}, NOW)["stations"]} == {"대관령"}   # 기준(cm) 미만은 뺀다
        tiny = "#S\n202610211000,   897,   의왕이동, 126.9,  37.3, 618-----,    0.3,=\n202610211000,   898,   수리산, 126.9,  37.3, 618-----,    0.3,=\n".encode("euc-kr")
        fresh24 = "#S\n202610211000,   897,   의왕이동, 126.9,  37.3, 618-----,    0.0,=\n202610211000,   898,   수리산, 126.9,  37.3, 618-----,    0.2,=\n".encode("euc-kr")
        hz._http_bytes = lambda url, timeout=30: tiny if "sd=tot" in url else fresh24
        got = {x["name"] for x in hz.fetch_snow({"api_key_env": "KMA_HUB_KEY"}, NOW)["stations"]}
        assert got == {"수리산"}                                              # 0.3cm 만 혼자 잡힌 곳(의왕이동)은 서리·습기로 보고 빼고, 새 눈 기록이 맞는 곳만 남김
        hz._http_bytes = lambda url, timeout=30: SNOW_TOT if "sd=tot" in url else SNOW_24H
        h = hz.Hazards({"hazards": {"enabled": True, "typhoon": {"enabled": False}, "quake": {"enabled": False}, "landslide": {"enabled": False},
                                    "snow": {"enabled": True, "api_key_env": "KMA_HUB_KEY", "refresh_sec": 60}}})
        assert h.refresh(NOW) is True and h.summary()["snow"]["max"] == 12.5 and h.status["snow"]["ok"] is True
    finally:
        hz._http_bytes = real
        os.environ.pop("KMA_HUB_KEY", None)
    os.environ.pop("KMA_HUB_KEY", None)
    try:
        hz.fetch_snow({"api_key_env": "KMA_HUB_KEY"}, NOW)
        assert False
    except NotImplementedError as e:
        assert "KMA_HUB_KEY" in str(e)


def sms_row(ago_min, kind, text, regions="경상남도 밀양시"):
    return {"at": NOW - ago_min * 60000, "regions": regions, "step": "안전안내", "kind": kind, "text": text}


def test_wildfire_keeps_occurrences_and_drops_prevention():
    ok = sms_row(30, "산불", "오늘 17시경 밀양시 산내면 산39번지에서 산불로 연기발생. 인근 차량은 우회하시기 바랍니다.")
    notice = sms_row(20, "산불", "강풍으로 작은 불씨도 대형 산불로 번질 수 있습니다. 소각을 삼가 주시기 바랍니다. 산불예방")
    crisis = sms_row(10, "기타", "산림청은 산불 위기경보를 '경계'로 상향하였습니다.", "전국")
    other = sms_row(5, "강풍", "강풍주의보 발효 중입니다.")
    assert hz.is_fire_sms(ok) and hz.is_fire_sms(crisis)
    assert not hz.is_fire_sms(notice) and not hz.is_fire_sms(other)               # 예방 당부와 산불과 무관한 문자는 제외


def test_wildfire_fetch_filters_news_and_survives_partial_failure():
    real_sms, real_news = hz.fetch_sms, hz.fetch_news_google
    ev = lambda title, ago_min: {"title": title, "link": "http://n", "at": NOW - ago_min * 60000, "source": "연합뉴스"}
    try:
        hz.fetch_sms = lambda cfg, province, since: [
            {"at": NOW - 600000, "regions": "경상남도 밀양시", "step": "안전안내", "kind": "산불", "text": "산불로 연기발생. 우회하시기 바랍니다.", "sn": "1"},
            {"at": NOW - 300000, "regions": "전남 신안군", "step": "안전안내", "kind": "산불", "text": "소각을 삼가 주시기 바랍니다. 산불예방", "sn": "2"},
            {"at": NOW - 90000000, "regions": "오래된", "step": "", "kind": "산불", "text": "산불 발생 진화", "sn": "3"}]          # 25시간 전 → 제외
        hz.fetch_news_google = lambda cfg, q: [ev("밀양 산불 확산 중…헬기 투입", 20), ev("산불 예방 캠페인 열려", 5), ev("밀양 산불 확산 중…헬기 투입", 3), ev("옛 산불 소식", 1500), ev("가을철 산불 발생 전국 최다", 2),
                                               ev("캘리포니아 산불 확산 중…주민 대피", 4), ev("산불 연무에 민심 들끓는데…프라보워 \"인니 모욕하는 나라들\" 발끈", 4), ev("호주 대형 산불 진화 중", 4)]
        w = hz.fetch_wildfire({"sms": {}}, NOW)
        assert [m["regions"] for m in w["sms"]] == ["경상남도 밀양시"]
        assert [n["title"] for n in w["news"]] == ["밀양 산불 확산 중…헬기 투입"]              # 예방 기사·중복·24시간 지난 기사는 제외
        # 기사 검색이 실패해도 문자는 그대로
        hz.fetch_news_google = lambda cfg, q: (_ for _ in ()).throw(OSError("net"))
        w = hz.fetch_wildfire({"sms": {}}, NOW)
        assert len(w["sms"]) == 1 and w["news"] == [] and "OSError" in w["news_error"]
        # 둘 다 실패하면 오류로 알린다 (이전 값은 유지)
        hz.fetch_sms = lambda cfg, province, since: (_ for _ in ()).throw(OSError("net2"))
        try:
            hz.fetch_wildfire({"sms": {}}, NOW)
            assert False
        except RuntimeError as e:
            assert "net2" in str(e)
        # 서비스키가 없으면 문자 쪽만 비고 기사는 계속
        hz.fetch_sms = lambda cfg, province, since: (_ for _ in ()).throw(NotImplementedError("SAFETYDATA_KEY 없음"))
        hz.fetch_news_google = lambda cfg, q: [ev("[속보] 밀양 산불 확산 중", 1)]
        w = hz.fetch_wildfire({"sms": {}}, NOW)
        assert w["sms"] == [] and "SAFETYDATA_KEY" in w["sms_error"] and len(w["news"]) == 1
    finally:
        hz.fetch_sms, hz.fetch_news_google = real_sms, real_news


def test_landslide_safetydata_latest_state_and_age_cap():
    """재난안전데이터 산사태 예보: 기관마다 가장 최근 기록이 '발령'인 것만, 해제·자동해제는 끝, 오래된 발령(해제 기록 누락)은 제외"""
    row = lambda org, kind, stts, dt: {"OCRN_FRCST_APNT_INST_NM": org, "FRCST_APNT_KND_CD_NM": kind, "FRCST_APNT_STTS": stts, "FRCST_APNT_DT": dt}
    recent = hz.parse_time("2026-10-21 18:00:00")
    items = [row("충청남도 태안군", "주의보", "발령", "2026-10-21 06:00:00"), row("충청남도 태안군", "경보", "발령", "2026-10-21 12:00:00"),
             row("경기도 안성시", "주의보", "발령", "2026-10-21 05:00:00"), row("경기도 안성시", "주의보", "해제", "2026-10-21 14:00:00"),
             row("강원도 고성군", "경보", "발령", "2026-10-20 05:00:00"), row("강원도 고성군", "경보", "자동해제", "2026-10-20 20:00:00"),
             row("부산광역시 연제구", "경보", "발령", "2024-09-21 09:12:00"),                       # 해제 기록이 빠진 옛 발령
             row("전남광주통합특별시 나주시", "주의보", "발령", "2026-10-21 16:44:00")]
    out = hz.parse_landslide_safety(items, recent, 72)
    assert [(x["org"], x["kind"]) for x in out] == [("전남광주통합특별시 나주시", "주의보"), ("충청남도 태안군", "경보")]   # 같은 기관은 최근 기록(경보), 해제·옛 발령 제외
    assert hz.parse_landslide_safety(items, recent + 4 * 86400000, 72) == []                            # 발령 후 72시간이 지나면 모두 끝


def test_failed_source_retries_soon_instead_of_waiting_full_interval():
    calls = []
    real = dict(hz.SOURCES)
    def flaky(cfg, now):
        calls.append(now)
        if len(calls) == 1:
            raise OSError("timeout")
        return []
    try:
        hz.SOURCES.clear()
        hz.SOURCES["landslide"] = ("landslides", flaky, "산사태")
        h = hz.Hazards({"hazards": {"enabled": True, "retry_sec": 120, "landslide": {"enabled": True, "refresh_sec": 1200, "api_key_env": "X_NOKEY"}}})
        os.environ["X_NOKEY"] = "k"
        h.status["landslide"]["nokey"] = False
        h.refresh(NOW); assert h.status["landslide"]["ok"] is False
        h.refresh(NOW + 60000); assert len(calls) == 1              # 1분 뒤에는 아직
        h.refresh(NOW + 130000); assert len(calls) == 2 and h.status["landslide"]["ok"] is True      # 2분 지나면 다시 시도해 성공
        h.refresh(NOW + 400000); assert len(calls) == 2             # 성공한 뒤에는 원래 주기(20분)
    finally:
        hz.SOURCES.clear(); hz.SOURCES.update(real); os.environ.pop("X_NOKEY", None)


def test_km_distance():
    assert abs(hz.km(37.5665, 126.978, 35.1796, 129.0756) - 325) < 10      # 서울-부산 약 325km


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
