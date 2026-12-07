"""통계 보고서용 기록(app/records.py, app/db.py 기록 표) 시험. 외부 서버에 접속하지 않고 임시 DB 를 쓴다.
    python tests/test_records.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import hazards as hz  # noqa: E402
from app import records as rc  # noqa: E402
from app.db import DB  # noqa: E402


def tmpdb() -> DB:
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    return DB(path)


def warn(area="L1060400", var=8, cmd="1", stress=0, tm="202611191800", seq=1, cancel=0, start="202611192100"):
    return {"areaCode": area, "areaName": "천안", "warnVar": var, "command": cmd, "warnStress": stress, "tmFc": tm, "tmSeq": seq,
            "cancel": cancel, "startTime": start}


def test_warn_rows_and_dedupe():
    db = tmpdb()
    items = [warn(), warn(cmd="2", tm="202611200600", start=""), warn(var=3, stress=1)]
    rows = rc.warn_rows(items, 1.0)
    assert [r[7] for r in rows] == ["주의보", "주의보", "경보"]                 # 경보·주의보
    assert [r[9] for r in rows] == ["발표", "해제", "발표"]
    assert rows[0][6] == "대설" and rows[2][6] == "한파"
    assert rows[0][12] == rc.kma_ms("202611192100")                           # 발효 시각이 있으면 그 시각
    assert rows[1][12] == rc.kma_ms("202611200600")                           # 없으면 발표 시각
    assert db.log_warnings(rows) == 3
    assert db.log_warnings(rc.warn_rows(items, 2.0)) == 0                      # 같은 발표를 다시 받아도 한 번만


def test_warn_rows_skip_broken():
    assert rc.warn_rows([{"warnVar": "x", "tmFc": "202611191800"}, {"warnVar": 1, "tmFc": ""}], 1.0) == []


def test_sms_dedupe_and_no_sn():
    db = tmpdb()
    msgs = [{"sn": "123", "at": 1.0, "text": "대설주의보", "regions": "충남 천안시", "step": "안전안내", "kind": "대설"},
            {"sn": "", "at": 2.0, "text": "번호 없는 문자", "regions": "", "step": "", "kind": ""}]
    assert db.log_sms(rc.sms_rows(msgs, 9.0)) == 2
    assert db.log_sms(rc.sms_rows(msgs, 10.0)) == 0                            # 번호 없는 문자도 시각+본문으로 한 번만
    rec = rc.Recorder(db)
    assert rec.sms(msgs, tag="external") == 0
    assert rec.sms(msgs, tag="external") == 0                                  # 같은 목록은 다시 쓰지 않음


def test_obs_daily_keeps_max_and_min():
    db = tmpdb()
    st = {101: {"name": "천안", "lat": 36.8, "lon": 127.1}}
    a1 = {101: {"rnday": 3.0, "rn60": 1.0, "ws10": 4.0, "wss": 9.0, "ta": -1.0}, 202: {"rnday": None, "rn60": None, "ws10": None, "wss": None, "ta": None}}
    a2 = {101: {"rnday": 8.5, "rn60": 0.5, "ws10": None, "wss": 12.0, "ta": -4.0}}
    db.log_obs(rc.aws_rows(a1, st, "202611191000", 1.0))
    db.log_obs(rc.aws_rows(a2, st, "202611191500", 2.0))
    r = db._all("SELECT * FROM obs_daily")
    assert len(r) == 1                                                         # 값이 하나도 없는 관측소는 남기지 않음
    r = r[0]
    assert (r["day"], r["rain_day"], r["rain_1h"], r["wind"], r["gust"], r["ta_min"], r["ta_max"]) == ("2026-11-19", 8.5, 1.0, 4.0, 12.0, -4.0, -1.0)


def test_obs_day_midnight_is_previous_day():
    assert rc.obs_day("202611200000", 0) == "2026-11-19"
    assert rc.obs_day("202611200005", 0) == "2026-11-20"


def test_snow_rows():
    db = tmpdb()
    snow = {"obs": "202611191200", "stations": [{"stn": 232, "name": "천안", "lat": 36.7, "lon": 127.1, "sd": 2.1, "sd24": 2.5}]}
    rec = rc.Recorder(db)
    assert rec.snow(snow) == 1
    assert rec.snow(snow) == 0                                                 # 같은 관측 시각은 한 번만
    r = db._all("SELECT * FROM obs_daily WHERE src='snow'")[0]
    assert (r["snow"], r["snow24"]) == (2.1, 2.5)


def test_hazard_rows():
    db = tmpdb()
    data = {"quakes": [{"key": "20261119-1", "at": 5.0, "loc": "경북 경주", "mag": 2.5, "foreign": False}],
            "typhoons": [{"no": 30, "name": "참피", "issued_at": 7.0, "loc": "오키나와"}],
            "landslides": [{"org": "강원 강릉시", "kind": "주의보", "date": "2026-11-19 10:00"}]}
    assert db.log_hazards(rc.hazard_rows(data, 1.0)) == 3
    assert db.log_hazards(rc.hazard_rows(data, 2.0)) == 0
    kinds = {r["kind"]: r["summary"] for r in db._all("SELECT * FROM hazard_log")}
    assert kinds["지진"] == "국내 경북 경주 규모 2.5" and "참피" in kinds["태풍"]


def test_uptime_segments():
    db = tmpdb()
    rec = rc.Recorder(db)
    t = 1_800_000_000_000
    ok = {"running": True, "last_success": t}
    rec.beat(ok, t)
    rec.beat({"running": True, "last_success": t + 60000}, t + 60000)
    rec.beat({"running": True, "last_success": t + 60000}, t + 12 * 60000)   # 수집이 5분 넘게 멈춤 → 새 구간
    segs = db._all("SELECT * FROM uptime ORDER BY id")
    assert [(s["collect_ok"], s["start_at"], s["end_at"]) for s in segs] == [(1, t, t + 60000), (0, t + 12 * 60000, t + 12 * 60000)]
    rec2 = rc.Recorder(db)                                                     # 서버를 다시 켜면 새 구간
    rec2.beat(ok, t + 13 * 60000)
    assert len(db._all("SELECT * FROM uptime")) == 3


def test_recorder_never_raises():
    class Broken:
        def log_sms(self, rows):
            raise RuntimeError("디스크 가득")
    assert rc.Recorder(Broken()).sms([{"sn": "1", "at": 1, "text": "x"}]) == 0


def test_hazards_refresh_takes_all_sms_out_of_screen_data():
    real = dict(hz.SOURCES)
    try:
        hz.SOURCES.clear()
        hz.SOURCES["wildfire"] = ("wildfire", lambda cfg, now: {"sms": [], "news": [], "sms_error": None, "news_error": None,
                                                               "all_sms": [{"sn": "9", "at": 1, "text": "x"}]}, "산불 감시")
        os.environ["X_REC_KEY"] = "k"
        h = hz.Hazards({"hazards": {"enabled": True, "wildfire": {"enabled": True, "api_key_env": "X_REC_KEY"}}})
        h.refresh(time.time() * 1000)
        assert h.sms_seen == [{"sn": "9", "at": 1, "text": "x"}]
        assert "all_sms" not in h.data["wildfire"]                               # 화면에 보내는 자료에는 넣지 않는다
    finally:
        hz.SOURCES.clear(); hz.SOURCES.update(real); os.environ.pop("X_REC_KEY", None)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
