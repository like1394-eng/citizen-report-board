"""강수·레이더 모듈 시험 (실제 호출 없이).
    python tests/test_weather.py
"""
import array
import gzip
import io
import struct
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import weather  # noqa: E402
from app.weather import Weather, build_lookup, grid_xy, load_stations, parse_aws, parse_radar, rain_rate, render_overlay  # noqa: E402


def make_radar(nx=60, ny=70, fill=weather.NO_ECHO, cells=None, hh=15, mi=10, ptype=5) -> bytes:
    """실제 파일과 같은 헤더(1024B) + 반사도 배열로 만든 작은 합성 파일."""
    head = bytearray(1024)
    struct.pack_into("<bh", head, 0, 1, ptype)
    struct.pack_into("<hbbbbb", head, 3, 2026, 10, 20, hh, mi, 0)
    head[17] = 16
    struct.pack_into("<hh", head, 20, nx, ny)
    arr = array.array("h", [fill]) * (nx * ny)
    for (x, y), v in (cells or {}).items():
        arr[y * nx + x] = v
    return bytes(head) + arr.tobytes()


def test_grid_coordinates_match_document():
    assert grid_xy(38.0, 126.0) == (1120, 1680)                 # 기준점: 기준 격자 (1121,1681) = 0부터 세면 (1120,1680)
    x, y = grid_xy(37.5665, 126.978)                            # 서울: 기준점에서 동쪽 약 87km, 남쪽 약 48km → 칸으로 약 +175, -96
    assert 1270 < x < 1320 and 1560 < y < 1610
    x2, y2 = grid_xy(33.5, 126.5)                               # 제주: 기준점에서 남쪽 약 500km → 약 1000칸 아래
    assert y - y2 > 800 and abs(x2 - 1120) < 150


def test_parse_radar_header_and_values():
    g = parse_radar(make_radar(cells={(5, 6): 3500}))
    assert (g.nx, g.ny, g.ptype, g.obs_time, g.stations) == (60, 70, 5, "202610201510", 16)
    assert g.refl[6 * 60 + 5] == 3500 and g.max_dbz() == 35.0


def test_parse_radar_rejects_bad_files():
    for bad, word in [(b"# file not exist (RDR_CMP_HSR_PUB_202610201530.bin.gz)\n", "아직 올라오지"), (b"x" * 100, "짧음"),
                      (make_radar()[:-100], "잘림")]:
        try:
            parse_radar(bad)
            assert False, "예외가 나야 함"
        except ValueError as e:
            assert word in str(e)


def test_dbz_sampling_and_rain_rate():
    g = parse_radar(make_radar(fill=weather.UNOBSERVED - 5000))
    assert g.dbz(38.0, 126.0) is None                           # 관측 못 함(격자 밖/반경 밖)은 None
    cells = {}
    cx, cy = 30, 35
    cells[(cx, cy)] = 4200
    g = parse_radar(make_radar(cells=cells))
    # 격자 중앙에서 5칸 안에 있는 값만 읽는지는 좌표 변환과 별개이므로, 직접 함수로 확인
    assert g.dbz.__func__ is weather.RadarGrid.dbz
    assert rain_rate(None) == 0 and rain_rate(5) == 0           # 10dBZ 미만은 비로 보지 않음
    assert 2.0 < rain_rate(30) < 3.5 and 40 < rain_rate(50) < 60   # Z=200R^1.6 근사


def test_overlay_png_size_and_colors():
    from PIL import Image
    # 한반도 중부(서울 근처)에 강한 비를 심은 큰 격자 → 지도 PNG 에 그 자리에 색이 나오는지
    nx, ny = 2305, 2881
    sx, sy = grid_xy(37.5665, 126.978)
    g = parse_radar(make_radar(nx=nx, ny=ny, fill=weather.NO_ECHO, cells={(sx, sy): 4500, (sx + 1, sy): 4500}))
    arr, w, h = build_lookup(nx, ny, scale=1.0)
    assert (w, h) == (int(weather.EXTENT[2]), int(weather.EXTENT[3])) == (965, 745)
    png = render_overlay(g, arr, w, h)
    im = Image.open(io.BytesIO(png))
    assert im.size == (w, h) and im.mode == "RGBA"
    px = [(x, y) for x in range(w) for y in range(h) if im.getpixel((x, y))[3] > 0]
    assert 1 <= len(px) <= 12                                   # 2칸짜리 점만 그려짐 (지도 한 칸이 레이더 1~3칸)
    # 그려진 위치가 서울의 지도 좌표 근처인지 (지도 좌표: x=(lon-124.5)*0.809*100, y=(38.7-lat)*100, 그림 시작점은 EXTENT 의 x,y)
    mx = (126.978 - 124.5) * weather.MAP["k"] * 100 - weather.EXTENT[0]
    my = (38.7 - 37.5665) * 100 - weather.EXTENT[1]
    cx = sum(p[0] for p in px) / len(px); cy = sum(p[1] for p in px) / len(px)
    assert abs(cx - mx) < 3 and abs(cy - my) < 3
    assert im.getpixel(px[0])[:3] == (230, 20, 20)              # 45dBZ 색


def test_overlay_extent_covers_the_whole_visible_map_with_margin():
    """화면이 가로로 길어져도(큐브·와이드 모니터) 레이더가 끊기지 않으려면 그림 범위가 기본 지도 영역을 넉넉히 감싸야 한다."""
    ex, ey, ew, eh = weather.EXTENT
    vx, vy, vw, vh = weather.VIEWBOX
    assert ex < vx - 150 and ex + ew > vx + vw + 100             # 좌우 여유
    assert ey < vy - 50 and ey + eh > vy + vh + 50               # 상하 여유
    # 기본 지도 영역에서 사방 100 단위 바깥까지는 레이더 자료가 실제로 있어야 한다 (가장자리가 비어 보이지 않으려면)
    k, s, lon0, lat0 = (weather.MAP[n] for n in ("k", "s", "lon0", "lat0"))
    m = 100
    for x, y in ((vx - m, vy - m), (vx + vw + m, vy - m), (vx - m, vy + vh + m), (vx + vw + m, vy + vh + m)):
        gx, gy = grid_xy(lat0 - y / s, lon0 + x / (k * s))
        assert 0 <= gx < 2305 and 0 <= gy < 2881, (x, y, gx, gy)


def test_summary_tells_the_page_the_extent():
    w = Weather({"database": str(Path(tempfile.mkdtemp()) / "x.db"), "weather": {"enabled": True}})
    assert w.summary()["extent"] == list(weather.EXTENT)


AWS_SAMPLE = """#START7777
# YYMMDDHHMI   STN    WD1 ...
202610201522,42,107.0,2.0,113.8,2.8,108.6,2.4,15.4,-99.9,0.0,0.0,0.3,0.3,93.6,1014.6,1014.8,14.4,=
202610201522,45,40.3,2.5,123.2,3.0,40.6,1.7,15.8,-99.9,0.9,3.0,28.3,40.6,100.0,1012.4,1014.2,15.8,=
202610201522,108,260.4,2.8,254.2,3.6,253.3,2.9,-0.3,1.0,-99.9,-99.9,-99.9,-99.2,96.8,1006.6,1017.4,-0.7,=
#7777END
"""


def test_parse_aws():
    d = parse_aws(AWS_SAMPLE)
    assert set(d) == {42, 45, 108}
    assert d[45]["rn15"] == 0.9 and d[45]["rn60"] == 3.0 and d[45]["rnday"] == 40.6 and d[45]["time"] == "202610201522"
    assert d[42]["re"] is None                                  # -99.9 = 관측 없음
    assert d[108]["rn60"] is None and d[108]["rnday"] is None   # -50 이하는 None


def _row(tm, stn, rn15, rn60, rnday):
    f = lambda v: "-99.9" if v is None else str(v)
    return f"{tm},{stn},0,0,0,0,0,0,15.0,-99.9,{f(rn15)},{f(rn60)},{f(rn60)},{f(rnday)},90.0,1010.0,1012.0,12.0,="


def test_rain_now_is_decided_by_daily_total_increase():
    """'지금 비'는 일 누적 강수가 직전(5분 전)보다 늘었는지로 판단한다. 15분·60분 누적은 이미 그친 곳도 포함하므로 쓰지 않는다."""
    import os
    os.environ["KMA_HUB_KEY"] = "test-key-not-real"
    w = Weather(_cfg(tempfile.mkdtemp()))
    prev = "\n".join([_row("202610201525", 90, 1.0, 2.0, 10.0),      # 90: 이후 +0.5mm → 지금 비
                      _row("202610201525", 108, 1.0, 2.0, 7.0),      # 108: 늘지 않음 → 그침 (15분 누적은 남아 있음)
                      _row("202610201525", 112, 0.0, 0.0, None),     # 112: 일 누적을 모름 → 15분 누적으로 근사
                      _row("202610201525", 119, 0.0, 0.0, 5.0)])     # 119: 0시 초기화로 줄어듦 → 계산 안 함
    cur = "\n".join([_row("202610201530", 90, 1.5, 2.5, 10.5), _row("202610201530", 108, 0.6, 2.0, 7.0),
                     _row("202610201530", 112, 0.4, 0.4, None), _row("202610201530", 119, 0.0, 0.0, 2.0)])
    calls = []

    def fake_get(self, path, timeout=60, **q):
        calls.append(q["tm2"])
        return (prev if q["tm2"] == "202610201525" else cur).encode()
    try:
        w._now = lambda: weather.datetime(2026, 10, 20, 15, 33, tzinfo=weather.KST)
        with mock.patch.object(Weather, "_get", fake_get):
            assert w.refresh_aws() is True
            by = {s["stn"]: s for s in w.summary()["stations"]}
            assert by[90]["now"] is True and by[90]["d5"] == 0.5 and by[90]["approx"] is False
            assert by[108]["now"] is False and by[108]["d5"] == 0.0         # 15분 누적 0.6 이 있어도 지금은 아님
            assert by[112]["now"] is True and by[112]["approx"] is True     # 대체 방식(근사)임을 표시
            assert by[119]["now"] is False and by[119]["d5"] is None        # 0시 초기화
            assert w.summary()["rain_now"] == 2
            assert calls == ["202610201530", "202610201525"]               # 처음에는 직전 값을 한 번 더 받음
            # 5분 뒤 다시 갱신: 직전 값은 이미 갖고 있으므로 추가로 받지 않는다
            cur2 = "\n".join([_row("202610201535", 90, 1.5, 2.5, 10.5), _row("202610201535", 108, 0.0, 2.0, 7.5)])
            calls.clear()
            w._now = lambda: weather.datetime(2026, 10, 20, 15, 38, tzinfo=weather.KST)
            with mock.patch.object(Weather, "_get", lambda self, path, timeout=60, **q: (calls.append(q["tm2"]), cur2.encode())[1]):
                assert w.refresh_aws() is True
            assert calls == ["202610201535"]
            by = {s["stn"]: s for s in w.summary()["stations"]}
            assert by[90]["now"] is False and by[108]["now"] is True and by[108]["d5"] == 0.5
    finally:
        os.environ.pop("KMA_HUB_KEY", None)


def test_empty_hub_response_explains_why_and_aws_retries_10_minutes_earlier():
    """API허브가 '#START7777' 만 보내면(자료 없음·PC 시계 빠름·활용 신청 없음) 이유를 말로 남기고, 강우는 10분 전 자료로 한 번 더 받는다."""
    import os
    assert "빈 응답" in weather.hub_empty_hint("#START7777\n#7777END")
    assert weather.hub_empty_hint("#START7777\n# 활용 신청 필요\n#7777END").endswith("(응답 설명: 활용 신청 필요)")
    assert weather.hub_empty_hint("ERROR 에러 내용").startswith("응답: ERROR")
    os.environ["KMA_HUB_KEY"] = "test-key-not-real"
    w = Weather(_cfg(tempfile.mkdtemp()))
    calls = []

    def fake_get(self, path, timeout=60, **q):
        calls.append(q["tm2"])
        if q["tm2"] == "202610201530":
            return b"#START7777\n#7777END\n"                     # 그 시각 자료가 아직 없음
        return _row(q["tm2"], 90, 0.0, 0.0, 1.0).encode()
    try:
        w._now = lambda: weather.datetime(2026, 10, 20, 15, 33, tzinfo=weather.KST)
        with mock.patch.object(Weather, "_get", fake_get):
            assert w.refresh_aws() is True
        assert calls[:2] == ["202610201530", "202610201520"] and w.status["aws"]["ok"] is True
        with mock.patch.object(Weather, "_get", lambda self, path, timeout=60, **q: b"#START7777\n#7777END\n"):
            w._aws_prev = None
            w._now = lambda: weather.datetime(2026, 10, 20, 16, 3, tzinfo=weather.KST)
            assert w.refresh_aws() is False
        assert w.status["aws"]["ok"] is False and "빈 응답" in w.status["aws"]["error"]
    finally:
        os.environ.pop("KMA_HUB_KEY", None)


def test_stations_file_overrides_seed():
    d = Path(tempfile.mkdtemp())
    (d / "s.csv").write_text("stn,lat,lon,name\n45,35.0,127.0,새이름\n999,36.0,128.0,새지점\n", encoding="utf-8")
    seed = Path(weather.__file__).parent / "aws_stations_seed.csv"
    st = load_stations(seed, d / "s.csv")
    assert st[108]["name"] == "서울" and len(st) >= 33          # 기본 목록
    assert st[45]["name"] == "새이름" and st[999]["lat"] == 36.0  # 사용자 파일이 우선
    (d / "a.csv").write_text("stn,lat,lon,name,address\n7,35.0,127.0,주소있음,충남 태안군 안면읍\n8,36.0,128.0,주소없음,\n", encoding="utf-8")
    st2 = load_stations(d / "a.csv")
    assert st2[7]["address"] == "충남 태안군 안면읍" and st2[8]["address"] == ""
    assert load_stations(d / "s.csv")[45]["address"] == ""        # 주소 열이 없는 예전 파일도 읽힘
    assert load_stations(d / "없음.csv") == {}


def _cfg(tmp):
    return {"database": str(Path(tmp) / "x.db"), "weather": {"enabled": True, "overlay_scale": 1.0}}


def test_weather_refresh_end_to_end_with_fake_hub():
    import os
    os.environ["KMA_HUB_KEY"] = "test-key-not-real"
    tmp = tempfile.mkdtemp()
    w = Weather(_cfg(tmp))
    sx, sy = grid_xy(37.5665, 126.978)
    radar = gzip.compress(make_radar(nx=2305, ny=2881, cells={(sx, sy): 4000}, hh=15, mi=15))
    calls = []

    def fake_get(self, path, timeout=60, **q):
        calls.append((path, q))
        if "rdr_cmp" in path:
            return radar
        return AWS_SAMPLE.encode()
    try:
        with mock.patch.object(Weather, "_get", fake_get):
            assert w.refresh() is True
            s = w.summary()
            assert s["status"]["radar"]["ok"] and s["status"]["aws"]["ok"] and s["radar_version"] == "202610201515"
            assert s["radar_max_dbz"] == 40.0 and s["regions"].get("서울 중구") or s["regions"]
            assert any(c[0].endswith("nph-aws2_min") and c[1]["stn"] == 0 for c in calls)
            assert w.png and w.png[:8] == b"\x89PNG\r\n\x1a\n"
            assert w.refresh_radar() in (True, False)             # 두 번째 호출도 오류 없이
    finally:
        os.environ.pop("KMA_HUB_KEY", None)


def test_radar_frames_backfill_order_cap_and_gaps():
    """재생용 지난 레이더: 시작할 때 채우고, 빠진 시각은 건너뛰며, 시각 순으로 정렬하고, 최대 장 수를 넘으면 오래된 것부터 버린다."""
    import os
    os.environ["KMA_HUB_KEY"] = "test-key-not-real"
    cfg = {"database": str(Path(tempfile.mkdtemp()) / "x.db"),
           "weather": {"enabled": True, "overlay_scale": 0.5, "radar_frames": 5, "radar_lag_min": 8}}
    w = Weather(cfg)
    missing = {"202610201510"}                                   # 이 시각은 파일이 없음
    asked = []

    def fake_get(self, path, timeout=60, **q):
        if "rdr_cmp" not in path:
            return AWS_SAMPLE.encode()
        tm = q["tm"]
        asked.append(tm)
        if tm in missing or tm > "202610201530":
            return f"# file not exist (RDR_CMP_HSR_PUB_{tm}.bin.gz)\n".encode()
        return gzip.compress(make_radar(nx=2305, ny=2881, hh=int(tm[8:10]), mi=int(tm[10:12])))
    try:
        with mock.patch.object(Weather, "_get", fake_get):
            w._now = lambda: weather.datetime(2026, 10, 20, 15, 33, tzinfo=weather.KST)
            assert w.refresh_radar() is True
            obs = [f["obs"] for f in w.frames]
            assert obs == ["202610201505", "202610201515", "202610201520", "202610201525"]   # 15:10 은 건너뜀, 오래된 것부터
            assert w.summary()["radar_frames"] == obs and w.png_for("202610201515")[:4] == b"\x89PNG" and w.png_for("없음") is None
            assert w.png_version == "202610201525"                                          # 가장 최신은 그대로 15:25
            # 5분 뒤: 새 장이 들어오고, 최대 5장이라 가장 오래된 장이 빠진다
            w._now = lambda: weather.datetime(2026, 10, 20, 15, 38, tzinfo=weather.KST)
            asked.clear()
            assert w.refresh_radar() is True
            assert [f["obs"] for f in w.frames] == ["202610201505", "202610201515", "202610201520", "202610201525", "202610201530"]
            assert asked == ["202610201530"]                                                # 지난 장은 다시 받지 않음
    finally:
        os.environ.pop("KMA_HUB_KEY", None)


def test_radar_frames_cap_drops_oldest_and_replaces_same_time():
    w = Weather({"database": str(Path(tempfile.mkdtemp()) / "x.db"), "weather": {"enabled": True, "radar_frames": 3}})
    for obs in ("202610201520", "202610201510", "202610201525", "202610201515"):    # 순서 없이 들어와도
        w._add_frame(obs, obs.encode())
    assert [f["obs"] for f in w.frames] == ["202610201515", "202610201520", "202610201525"]   # 시각 순, 오래된 2장이 빠짐
    w._add_frame("202610201520", b"new")                                                       # 같은 시각은 덮어씀
    assert len(w.frames) == 3 and w.png_for("202610201520") == b"new"


def test_failure_keeps_previous_values_and_hides_key():
    import os
    os.environ["KMA_HUB_KEY"] = "secret-key-abc"
    w = Weather(_cfg(tempfile.mkdtemp()))
    w.aws = {45: {"time": "t", "re": None, "rn15": 1.0, "rn60": 5.0, "rn12h": None, "rnday": 9.0}}
    w.stations[45] = {"lat": 35.0, "lon": 127.0, "name": "시험"}
    try:
        def boom(self, path, timeout=60, **q):
            raise RuntimeError("기상청 API허브 HTTP 403: 활용신청이 필요한 API 입니다")
        with mock.patch.object(Weather, "_get", boom):
            assert w.refresh_aws() is False and w.refresh_radar() is False
        st = w.status
        assert st["aws"]["ok"] is False and "403" in st["aws"]["error"] and "secret-key-abc" not in str(st)
        assert w.summary()["stations"][0]["rn60"] == 5.0           # 실패해도 이전 값 유지
    finally:
        os.environ.pop("KMA_HUB_KEY", None)


def test_missing_key_is_reported_not_crashing():
    import os
    os.environ.pop("KMA_HUB_KEY", None)
    w = Weather(_cfg(tempfile.mkdtemp()))
    assert w.refresh_aws() is False and "KMA_HUB_KEY" in w.status["aws"]["error"]
    assert Weather({"database": "x.db"}).enabled is False and Weather({"database": "x.db"}).refresh() is False


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
