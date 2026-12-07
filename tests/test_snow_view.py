"""적설 관측소에 지역·산지 표시(app/service.py _hazards_view, short_area) 시험. 서버·외부 접속 없음.
    python tests/test_snow_view.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.service import Service, short_area  # noqa: E402


def test_short_area_drops_province_and_mountain_mark():
    assert short_area("(산지)제주특별자치도 제주시 오라이동") == "제주시 오라이동"
    assert short_area("전북특별자치도 무주군 설천면 심곡리") == "무주군 설천면"
    assert short_area("부산광역시 해운대구 우동") == "해운대구 우동"
    assert short_area("") == ""


def test_snow_stations_get_area_and_mountain_flag():
    class F:
        pass
    f = F()
    f.hazards = type("H", (), {"summary": lambda self: {"status": {}, "snow": {"obs": "202611201500", "stations": [
        {"stn": 867, "name": "삼각봉", "lat": 33.3769, "lon": 126.5305, "sd": 20.6},
        {"stn": 737, "name": "김제", "lat": 35.8091, "lon": 126.8777, "sd": 10.7},
        {"stn": 314, "name": "설천봉", "lat": 35.8662, "lon": 127.7431, "sd": 16.0},
        {"stn": 99999, "name": "주소 모름", "lat": 35.8091, "lon": 126.8777, "sd": 1.0}]}}})()
    f.weather = type("W", (), {"stations": {867: {"address": "(산지)제주특별자치도 제주시 오라이동"},
                                            737: {"address": "전북특별자치도 김제시 서암동"}}})()
    f._near_region = lambda lat, lon: Service._near_region(f, lat, lon)
    sts = {s["name"]: s for s in Service._hazards_view(f)["snow"]["stations"]}
    assert sts["삼각봉"]["mtn"] is True and sts["삼각봉"]["area"] == "제주시 오라이동"
    assert sts["김제"]["mtn"] is False and sts["김제"]["area"] == "김제시 서암동"
    assert sts["설천봉"]["mtn"] is True and sts["설천봉"]["area"] == "무주군 설천면"     # 주소에 (산지)가 없어도 산 정상 관측소
    assert sts["주소 모름"]["area"] == "전북 김제시 부근" and sts["주소 모름"]["mtn"] is False   # 주소가 없으면 가장 가까운 시군구


def test_station_meta_for_rain_and_wind_stations():
    from app.station_meta import address_of, is_mountain
    assert is_mountain("향로봉", address_of(595, "(산지)강원특별자치도 고성군 간성읍 흘리"))   # 주소의 (산지)
    assert is_mountain("설천봉", "전북특별자치도 무주군 설천면 심곡리")                      # 이름 목록
    assert not is_mountain("서산", "충청남도 서산시 수석동")
    assert address_of(867).startswith("(산지)") and address_of(99999) == ""              # 프로그램과 함께 둔 주소 목록


def test_today_high_low_from_daily_records():
    import os
    import tempfile
    import time
    from datetime import datetime
    from app.db import DB
    from app.service import KST
    with tempfile.TemporaryDirectory() as tmp:
        db = DB(os.path.join(tmp, "t.db"))
        day = datetime.now(KST).strftime("%Y-%m-%d")
        now = time.time() * 1000
        rows = [(day, "aws", 1, "마라도", 33.12, 126.27, None, None, None, None, 10.0, 12.4, None, None, now),
                (day, "aws", 2, "설악산", 38.12, 128.46, None, None, None, None, -16.5, -9.0, None, None, now),
                (day, "aws", 3, "임남", 38.2, 127.6, None, None, None, None, -12.3, -2.0, None, None, now),
                ("2000-01-01", "aws", 4, "옛날", 37.0, 127.0, None, None, None, None, -40.0, 40.0, None, None, now)]
        db.log_obs(rows)
        db.uptime_beat(None, "t", now - 3600000, True)

        class F:
            pass
        f = F()
        f.db, f._temps = db, (0.0, {})
        f.weather = type("W", (), {"stations": {2: {"address": "(산지)강원특별자치도 양양군 서면 오색리"}}})()
        f._near_region = lambda lat, lon: "부근"
        v = Service._temp_view(f)
        assert v["hot"][0]["name"] == "마라도" and v["hot"][0]["t"] == 12.4
        assert v["cold"][0]["name"] == "설악산" and v["cold"][0]["mtn"] is True        # 산 정상이 가장 춥다
        assert v["cold_live"]["name"] == "임남" and v["cold_live"]["t"] == -12.3        # 상태 줄은 생활권 최저
        assert all(x["name"] != "옛날" for x in v["hot"] + v["cold"])                    # 다른 날 기록은 안 셈
        assert v["since"] is not None and v["n"] == 3
        db.conn.close()                                                                 # 윈도우는 열린 파일을 지우지 못함


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
