"""사건 알림 외부 확인(긴급재난문자·뉴스 검색) 시험. 실제 서버에는 접속하지 않고 가짜 응답을 쓴다.
    python tests/test_external.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import external as ex  # noqa: E402

NOW = time.time() * 1000


def inc(key=1, region="서울 중구", prov="서울특별시", typ="화재", first_ago=20, status="", resurfaced=False, sev=4):
    return {"key": key, "region": region, "province": prov, "type": typ, "first_at": NOW - first_ago * 60000, "last_at": NOW - 5 * 60000,
            "status": status, "resurfaced": resurfaced, "severity": sev, "lat": 37.5568, "lon": 126.9955}


def kst(ms, digits=None):
    if digits == 14:                       # 돌발상황 응답처럼 구분 기호 없는 14자리 (YYYYMMDDHHMMSS)
        return time.strftime("%Y%m%d%H%M%S", time.gmtime(ms / 1000 + 9 * 3600))
    return time.strftime("%Y/%m/%d %H:%M:%S", time.gmtime(ms / 1000 + 9 * 3600))


def sms(ago, regions, kind="화재", text="[행정안전부] 서울 중구 ○○빌딩 화재 발생, 인근 주민은 대피바랍니다", step="안전안내"):
    return {"SN": "1", "CRT_DT": kst(NOW - ago * 60000), "MSG_CN": text, "RCPTN_RGN_NM": regions, "EMRG_STEP_NM": step, "DST_SE_NM": kind}


def test_parse_time_formats():
    for s in ("2026/10/20 21:30:05", "2026-10-20 21:30:05.0", "20261020213005", "2026-10-20"):
        assert ex.parse_time(s) is not None
    assert ex.parse_time("") is None and ex.parse_time("abc") is None
    assert ex.parse_time("2026-10-20 09:00:00") - ex.parse_time("2026-10-20 00:00:00") == 9 * 3600000


def test_parse_sms_finds_rows_anywhere():
    rows = [sms(5, "서울특별시 중구")]
    for body in ({"body": rows}, {"response": {"body": {"items": rows}}}, rows, {"a": {"b": [{"c": rows}]}}):
        got = ex.parse_sms(body)
        assert len(got) == 1 and got[0]["kind"] == "화재" and got[0]["regions"] == "서울특별시 중구"
    assert ex.parse_sms({"header": {"resultCode": "00"}}) == []


def test_region_level():
    i = inc()
    assert ex.region_level(i, "서울특별시 중구") == "시군구"
    assert ex.region_level(i, "부산광역시 중구, 서울특별시 종로구") is None            # 같은 '중구'라도 다른 시도
    assert ex.region_level(i, "서울특별시 전체") == "시도"
    assert ex.region_level(i, "서울특별시") == "시도"
    assert ex.region_level(i, "서울특별시 종로구") is None
    assert ex.region_level(inc(region="경기 수원시", prov="경기도"), "경기도 수원시 장안구, 경기도 수원시 팔달구") == "시군구"
    # 시도 이름이 바뀐 경우
    assert ex.region_level(inc(region="전남 보성군", prov="전라남도"), "전남광주통합특별시 보성군") == "시군구"


def test_sms_matches_filters_type_region_time():
    i = inc()
    msgs = ex.parse_sms([sms(5, "서울특별시 중구"),                                                        # 맞음
                         sms(5, "서울특별시 중구", kind="호우", text="호우주의보 발효"),                      # 다른 종류
                         sms(5, "부산광역시 중구"),                                                          # 다른 지역
                         sms(400, "서울특별시 중구"),                                                        # 사건보다 한참 앞선 문자
                         sms(3, "서울특별시 중구", kind="기타", text="중구 일대 화재 발생 대피 바랍니다"),      # 종류가 '기타'여도 본문에 화재
                         sms(3, "서울특별시 중구", kind="기타", text="공지사항 안내")])                        # 기타 + 무관
    m = ex.sms_matches(i, msgs)
    assert len(m) == 2 and all(x["level"] == "시군구" for x in m) and m[0]["at"] > m[1]["at"]
    assert ex.sms_matches(inc(typ="붕괴"), msgs) == []


def test_parse_news_and_matches():
    body = {"items": [
        {"title": "서울 중구 <b>화재</b>…주민 대피", "description": "오늘 오후 ...", "link": "http://n/1", "originallink": "http://o/1",
         "pubDate": time.strftime("%a, %d %b %Y %H:%M:%S +0900", time.gmtime(NOW / 1000 + 9 * 3600 - 600))},
        {"title": "서울 중구 맛집 화재 같은 맛", "description": "...", "link": "http://n/2",
         "pubDate": "Mon, 01 Jan 2024 10:00:00 +0900"},                                                        # 오래된 기사
        {"title": "서울 중구 구청장 기자회견", "description": "", "link": "http://n/3",
         "pubDate": time.strftime("%a, %d %b %Y %H:%M:%S +0900", time.gmtime(NOW / 1000 + 9 * 3600 - 300))},   # 종류 불일치
    ]}
    items = ex.parse_news(body)
    assert len(items) == 3 and items[0]["title"] == "서울 중구 화재…주민 대피" and "<" not in items[0]["title"]
    hits = ex.news_matches(inc(), items)
    assert [h["link"] for h in hits] == ["http://o/1"]


def test_news_query():
    assert ex.news_query(inc()) == "서울 중구 화재"
    assert ex.news_query(inc(region="경기 수원시", typ="교통사고")) == "경기 수원시 교통사고"


def mk(monkeypatch_http, **over):
    cfg = {"external_check": {"enabled": True, "sms": {"refresh_sec": 60, "max_pages": 2}, "news": {"refresh_sec": 300}}}
    for k, v in over.items():
        cfg["external_check"][k] = v
    return ex.External(cfg)


def test_missing_keys_are_reported_not_crashing():
    for k in ("SAFETYDATA_KEY", "NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"):
        os.environ.pop(k, None)
    e = mk(None, news={"provider": "naver", "refresh_sec": 300})     # 네이버로 못 박은 경우에만 '키 없음'
    i = inc()
    assert e.refresh([i]) is False
    r = e.for_incident(i)
    assert r["sms"]["state"] == "nokey" and r["news"]["state"] == "nokey" and not r["official"]
    assert e.status["sms"]["nokey"] and e.status["news"]["nokey"]


def test_end_to_end_with_fake_http_and_closed_incident_skipped():
    calls = []
    real = ex._http_json

    def fake(url, headers=None, timeout=20):
        calls.append(url)
        if "safetydata" in url:
            return {"response": {"body": [sms(5, "서울특별시 중구")]}}
        return {"items": [{"title": "서울 중구 화재 발생", "description": "", "link": "http://n/1",
                           "pubDate": time.strftime("%a, %d %b %Y %H:%M:%S +0900", time.gmtime(time.time() + 9 * 3600 - 120))}]}
    ex._http_json = fake
    os.environ.update(SAFETYDATA_KEY="k%2Fk", NAVER_CLIENT_ID="id", NAVER_CLIENT_SECRET="sec")
    try:
        e = mk(None)
        a, closed = inc(key=1), inc(key=2, region="부산 중구", prov="부산광역시", status="오보")
        assert e.refresh([a, closed], NOW) is True
        assert not any("%EB%B6%80%EC%82%B0" in u for u in calls)             # 오보로 닫은 사건은 조회하지 않음
        assert "serviceKey=k%2Fk&" in calls[0]                                # 인코딩된 키를 넣어도 이중 인코딩되지 않음 (k%2Fk → k/k → k%2Fk)
        r = e.for_incident(a)
        assert r["official"] and r["sms"]["state"] == "ok" and r["sms"]["matches"][0]["level"] == "시군구"
        assert r["news"]["state"] == "ok" and r["news"]["count"] == 1 and r["news"]["items"][0]["link"] == "http://n/1"
        n = len(calls)
        e.refresh([a], NOW + 1000)                                          # 뉴스는 5분 안에는 다시 검색하지 않음 (문자는 다시 받음)
        assert sum("naver" in u for u in calls[n:]) == 0
        # 호출이 실패해도 이전 결과를 지우지 않음
        ex._http_json = lambda *a, **k: (_ for _ in ()).throw(OSError("network down"))
        e.refresh([a], NOW + 400000)
        assert e.for_incident(a)["official"] and e.status["sms"]["ok"] is False
    finally:
        ex._http_json = real
        for k in ("SAFETYDATA_KEY", "NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"):
            os.environ.pop(k, None)


GOOGLE_XML = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>
<item><title>서울 중구 명동 상가 화재…대피 소동 - 연합뉴스</title><link>https://news.google.com/rss/articles/AAA</link>
<pubDate>{p1}</pubDate><source url="https://www.yna.co.kr">연합뉴스</source></item>
<item><title>중구 맛집 화재 같은 맛 - 블로그</title><link>https://news.google.com/rss/articles/BBB</link>
<pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate><source url="https://x">블로그</source></item>
<item><title>깨진 날짜 기사</title><link>https://news.google.com/rss/articles/CCC</link><pubDate>not a date</pubDate></item></channel></rss>"""


def _rfc(ms):
    return time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(ms / 1000))


def test_google_news_parse_provider_and_end_to_end():
    xml = GOOGLE_XML.format(p1=_rfc(NOW - 600000)).encode("utf-8")
    items = ex.parse_google_news(xml)
    assert len(items) == 2 and items[0]["title"] == "서울 중구 명동 상가 화재…대피 소동" and items[0]["source"] == "연합뉴스"   # 언론사 꼬리표 분리, 날짜 깨진 기사 제외
    assert [h["link"] for h in ex.news_matches(inc(), items)] == ["https://news.google.com/rss/articles/AAA"]
    # 네이버 키가 없으면 구글, 있으면 네이버
    for k in ("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"):
        os.environ.pop(k, None)
    assert ex.news_provider({}) == "google" and ex.news_provider({"provider": "naver"}) == "naver"
    os.environ.update(NAVER_CLIENT_ID="a", NAVER_CLIENT_SECRET="b")
    try:
        assert ex.news_provider({}) == "naver" and ex.news_provider({"provider": "google"}) == "google"
    finally:
        os.environ.pop("NAVER_CLIENT_ID"); os.environ.pop("NAVER_CLIENT_SECRET")
    # 키 없이 끝까지: 구글 뉴스로 검색해서 사건에 붙음
    real, calls = ex._http_text, []
    ex._http_text = lambda url, headers=None, timeout=20: (calls.append(url), xml)[1]
    try:
        e = ex.External({"external_check": {"enabled": True, "sms": {"enabled": False}, "news": {"refresh_sec": 300}}})
        i = inc()
        assert e.status["news"]["nokey"] is False
        assert e.refresh([i], NOW) is True
        assert "news.google.com" in calls[0] and "when%3A1d" in calls[0]
        r = e.for_incident(i)["news"]
        assert r["state"] == "ok" and r["provider"] == "구글 뉴스" and r["count"] == 1 and r["items"][0]["source"] == "연합뉴스"
    finally:
        ex._http_text = real


def ev(type_="교통사고", sub="차량사고", road="경부고속도로", lat=37.57, lon=127.0, text="서울방향 2차로 사고 처리 중", at_ago=10, end=None, ctrl="부분통제"):
    return {"EVNT_TYPE": type_, "EVNT_SPCS_TYPE": sub, "ROAD_NM": road, "ROAD_NO": "1", "ROAD_DRTN_TYPE": "서울", "SHTOT_CNTRL_TYPE": ctrl, "SHTOT_LANE": "2차로",
            "UNEXPACCID_CN": text, "OCRN_DT": kst(NOW - at_ago * 60000, 14), "END_DT": end or "", "LAT_CRTS": str(lat), "LOT_CRTS": str(lon)}


def test_traffic_parse_and_match():
    body = {"body": [ev(), ev("공사", "도로보수", lat=37.57, text="야간 도로 보수 작업"), ev(lat=35.1, lon=129.0, text="부산 사고"), ev("교통사고", "추돌", road="올림픽대로", lat=37.53, lon=126.95, at_ago=700),
                     ev("교통사고", "차량사고", lat=37.56, lon=126.99, end=kst(NOW - 3600000, 14)), ev(lat="x")]}
    rows = ex.parse_traffic(body)
    assert len(rows) == 5 and rows[0]["road"] == "경부고속도로" and rows[0]["at"] and rows[0]["end"] is None      # 위경도가 깨진 1건은 제외
    m = ex.traffic_matches(inc(typ="교통사고"), rows, NOW)
    assert len(m) == 1 and m[0]["road"].startswith("경부고속도로") and m[0]["km"] < 5                           # 공사·먼 지역·오래전·이미 끝난 것은 제외
    assert ex.traffic_matches(inc(typ="정전단수통신"), rows, NOW) == []                                          # 도로와 관계없는 유형은 찾지 않음
    assert ex.traffic_matches(inc(typ="교통사고"), [], NOW) == []


def test_traffic_end_to_end_denied_then_ok():
    real = ex._http_json
    os.environ["SAFETYDATA_KEY"] = "k"
    try:
        # 이용신청 승인 전: 접근거부 → 카드에는 '승인 대기'로 알릴 수 있게 denied 표시, 다른 확인은 계속
        ex._http_json = lambda url, headers=None, timeout=20: {"header": {"resultCode": "20", "resultMsg": "SERVICE ACCESS DENIED ERROR", "errorMsg": "서비스 접근거부"}, "body": None} if "20620" in url else {"body": []}
        e = ex.External({"external_check": {"enabled": True, "sms": {"enabled": False}, "news": {"enabled": False}, "traffic": {"refresh_sec": 0}}})
        i = inc(typ="교통사고")
        e.refresh([i], NOW)
        r = e.for_incident(i)["traffic"]
        assert r["state"] == "error" and r["denied"] is True and e.status["traffic"]["ok"] is False
        # 승인 뒤: 같은 호출이 자료를 돌려줌
        ex._http_json = lambda url, headers=None, timeout=20: {"body": [ev()]}
        e.refresh([i], NOW + 1000)
        r = e.for_incident(i)["traffic"]
        assert r["state"] == "ok" and len(r["matches"]) == 1 and r["denied"] is False
        # 도로와 상관없는 사건만 있으면 호출하지 않음
        calls = []
        ex._http_json = lambda url, headers=None, timeout=20: (calls.append(url), {"body": []})[1]
        e2 = ex.External({"external_check": {"enabled": True, "sms": {"enabled": False}, "news": {"enabled": False}, "traffic": {"refresh_sec": 0}}})
        e2.refresh([inc(typ="정전단수통신")], NOW)
        assert calls == [] and e2.for_incident(inc(typ="정전단수통신"))["traffic"]["state"] == "na"
    finally:
        ex._http_json = real
        os.environ.pop("SAFETYDATA_KEY", None)


def test_sms_reads_last_pages_because_server_returns_oldest_first():
    """서버가 문자를 오래된 것부터 주므로, 건수가 많으면 마지막 쪽들(가장 새 문자)을 읽어야 한다. 지역 없이 부르면 전국."""
    real = ex._http_json
    calls = []

    def fake(url, headers=None, timeout=20):
        import urllib.parse as up
        q = dict(up.parse_qsl(up.urlparse(url).query))
        calls.append(q)
        n, per, total = int(q["pageNo"]), 100, 250
        lo, hi = (n - 1) * per, min(n * per, total)
        return {"header": {"resultCode": "00"}, "totalCount": total, "numOfRows": per, "pageNo": n,
                "body": [{"SN": str(k), "CRT_DT": kst(NOW - (total - k) * 60000), "MSG_CN": f"문자{k}", "RCPTN_RGN_NM": "전국", "EMRG_STEP_NM": "안전안내", "DST_SE_NM": "기타"} for k in range(lo, hi)]}
    ex._http_json = fake
    os.environ["SAFETYDATA_KEY"] = "k"
    try:
        since = datetime_from(NOW - 86400000)
        rows = ex.fetch_sms({"max_pages": 2}, None, since)                    # 250건 = 3쪽, 마지막 2쪽만 → 100~249번
        assert [r["sn"] for r in rows][0] == "100" and [r["sn"] for r in rows][-1] == "249" and len(rows) == 150
        assert [c["pageNo"] for c in calls] == ["1", "2", "3"] and all("rgnNm" not in c for c in calls)   # 전국: 지역 항목을 보내지 않음
        calls.clear()
        rows = ex.fetch_sms({"max_pages": 5}, "서울특별시", since)            # 쪽이 충분하면 처음부터 전부
        assert len(rows) == 250 and rows[0]["sn"] == "0" and calls[0]["rgnNm"] == "서울특별시"
    finally:
        ex._http_json = real
        os.environ.pop("SAFETYDATA_KEY", None)


def datetime_from(ms):
    from datetime import datetime, timedelta, timezone
    return datetime.fromtimestamp(ms / 1000, timezone(timedelta(hours=9)))


def test_incident_wildfire_flag_changes_news_query():
    i = inc(typ="화재")
    assert ex.news_query(i) == "서울 중구 화재"
    assert ex.news_query({**i, "wildfire": True}) == "서울 중구 산불"


def test_news_keeps_only_fresh_occurrence_reports():
    """방금·최근 일어난 일을 알리는 기사만: 뒷수습·행정·예방·일상 기사와 3시간 넘은 기사는 제외"""
    i = {**inc(typ="화재"), "first_at": NOW - 600000}
    mk = lambda title, ago_min=10: {"title": title, "desc": "", "at": NOW - ago_min * 60000, "link": ""}
    arts = [mk("가좌1동 자율방재단, 화재 피해 주택 복구 지원"), mk("서울 중구 화재 예방 캠페인"), mk("중구청장 화재 현장 방문, 복구 지원 약속"),
            mk("서울 중구 화재 안전 협약 체결"), mk("서울 중구 상가 화재 발생…주민 대피"), mk("[속보] 서울 중구 화재로 1명 부상"),
            mk("서울 중구 화재 관련 기획 시리즈"), mk("서울 중구 상가 화재 발생…주민 대피", 200)]
    got = [a["title"] for a in ex.news_matches(i, arts, now_ms=NOW, max_age_min=180)]
    assert got == ["서울 중구 상가 화재 발생…주민 대피", "[속보] 서울 중구 화재로 1명 부상"] or set(got) == {"서울 중구 상가 화재 발생…주민 대피", "[속보] 서울 중구 화재로 1명 부상"}, got


def test_sms_is_fetched_once_nationwide_not_per_province():
    """시도마다 따로 부르면 하루 호출 한도를 넘긴다: 사건이 여러 시도에 있어도 전국을 한 번만, 그것도 fetch_sec 마다만 부른다"""
    calls = []
    real = ex._http_json

    def fake(url, headers=None, timeout=20):
        calls.append(url)
        return {"response": {"body": [sms(5, "서울특별시 중구")]}}
    ex._http_json = fake
    os.environ["SAFETYDATA_KEY"] = "k"
    try:
        e = ex.External({"external_check": {"enabled": True, "sms": {"fetch_sec": 300}, "news": {"enabled": False}, "traffic": {"enabled": False}}})
        incs = [inc(1, "서울 중구", "서울특별시"), inc(2, "인천 서구", "인천광역시"), inc(3, "제주 제주시", "제주특별자치도")]
        e.refresh(incs, NOW)
        assert len(calls) == 1 and "rgnNm" not in calls[0]
        e.refresh(incs, NOW + 60000)                                   # 1분 뒤에는 다시 부르지 않는다
        assert len(calls) == 1
        e.refresh(incs, NOW + 301000)
        assert len(calls) == 2
        assert e.for_incident(incs[0])["sms"]["matches"], "전국으로 받아도 그 사건의 지역 문자는 찾아낸다"
    finally:
        ex._http_json = real
        os.environ.pop("SAFETYDATA_KEY", None)


def test_traffic_ignores_construction_and_event_notices():
    """돌발상황 457건 중 401건은 도로 공사다. 공사 안내문에 '사고로 인한 보수공사'처럼 사고라는 말이 들어 있어도 사건 확인 근거가 아니다"""
    i = {**inc(typ="교통사고"), "first_at": NOW - 600000}
    ev = lambda typ, sub, text: {"type": typ, "sub": sub, "road": "올림픽대로", "no": "88", "dir": "", "ctrl": "", "lane": "", "text": text,
                                 "at": NOW - 300000, "end": NOW + 3600000, "lat": 37.5568, "lon": 126.9955}
    events = [ev("공사", "시설물보수작업", "<공사>차량사고로 인한 시설물 보수공사"), ev("기타", "이벤트/홍보", "사고 예방 캠페인"), ev("교통사고", "", "<사고>추돌사고 발생")]
    got = ex.traffic_matches(i, events, NOW)
    assert len(got) == 1 and got[0]["type"] == "교통사고"


def test_disabled_does_nothing():
    e = ex.External({"external_check": {"enabled": False}})
    r = e.for_incident(inc())
    assert r["sms"]["state"] == "off" and r["news"]["state"] == "off" and e.refresh([inc()]) is False


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
