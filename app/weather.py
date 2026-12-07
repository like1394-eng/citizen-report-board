"""강수 관측(AWS 매분자료)과 레이더 합성(HSR)을 받아 상황판 지도에 겹쳐 보여 주기 위한 모듈.

기상청 API허브(apihub.kma.go.kr) 키는 환경변수 KMA_HUB_KEY (공공데이터포털 키 KMA_API_KEY 와 다른 키).
  - 레이더: typ04/url/rdr_cmp_file.php  (gzip 바이너리, 5분 간격, 격자 2305x2881, 500m, Lambert 정각원추)
  - 강우:   typ01/cgi-bin/url/nph-aws2_min  (전국 AWS 텍스트, 지점 위치는 응답에 없음 → 지점 목록 파일 필요)
레이더 좌표 변환은 실제 파일과 AWS 관측값(31곳)의 상관 0.85 로 확인했다 (표준위도 30°·60°, 기준 N38 E126, 기준 격자 (1121,1681), 위아래 뒤집지 않음).
레이더는 구름의 반사를 잰 값이라 실제 지상 강수·침수와 다르다. 제보를 판단하는 보조 자료로만 쓴다.
"""
import array
import csv
import gzip
import io
import logging
import math
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import regions
from .station_meta import address_of, is_mountain, short_area

log = logging.getLogger("weather")
KST = timezone(timedelta(hours=9))
HUB = "https://apihub.kma.go.kr/api/"
HEADER_BYTES = 1024
NO_ECHO = -20000        # 관측영역 안, 반사 없음
UNOBSERVED = -25000     # 관측영역 안 비관측 (이하는 모두 '관측 못 함')

# 우리 상황판 지도(app/static/map.json)와 같은 좌표계
MAP = {"lon0": 124.5, "lat0": 38.7, "k": 0.8090169943749475, "s": 100.0}
VIEWBOX = (-5.0, 0.0, 535.0, 565.0)          # 한반도가 들어가는 기본 화면 영역 (index.html 의 viewBox)
# 레이더 그림을 그리는 범위: 기본 화면보다 가로세로로 훨씬 넓게. 화면 비율이 가로로 길거나(큐브·와이드 모니터) 세로로 길어서
# 지도 옆·위아래에 빈 곳이 생겨도 레이더가 끊기지 않고 꽉 차게 한다 (레이더 자료는 서해·동해·일본까지 있음).
EXTENT = (-285.0, -90.0, 965.0, 745.0)       # (x, y, 가로, 세로) 지도 단위

# dBZ 구간별 색 (10dBZ 미만은 그리지 않음). (하한 dBZ, R, G, B)
PALETTE = [(10, 120, 210, 255), (15, 50, 160, 255), (20, 40, 110, 240), (25, 60, 200, 80), (30, 255, 230, 0),
           (35, 255, 170, 0), (40, 255, 100, 0), (45, 230, 20, 20), (50, 190, 0, 120), (55, 140, 0, 200)]
ALPHA = 175


def rain_rate(dbz: float | None) -> float:
    """반사도(dBZ) → 시간당 강수 추정(mm/h). Z=200R^1.6 의 근사라서 실제와 차이가 크다."""
    if dbz is None or dbz < 10:
        return 0.0
    return (10 ** (dbz / 10) / 200) ** (1 / 1.6)


# ── 레이더 좌표 변환 (Lambert conformal conic) ──
_D2R = math.pi / 180
_RE = 6371.00877
_S1, _S2, _OLAT, _OLON = 30 * _D2R, 60 * _D2R, 38 * _D2R, 126 * _D2R
_SN = math.log(math.cos(_S1) / math.cos(_S2)) / math.log(math.tan(math.pi / 4 + _S2 / 2) / math.tan(math.pi / 4 + _S1 / 2))
_SF = (math.tan(math.pi / 4 + _S1 / 2) ** _SN) * math.cos(_S1) / _SN
_RO = _RE * _SF / (math.tan(math.pi / 4 + _OLAT / 2) ** _SN)
REF_X, REF_Y, CELL_KM = 1120, 1680, 0.5      # 기준 격자점 (1121, 1681)의 0부터 세는 번호


def grid_xy(lat: float, lon: float) -> tuple[int, int]:
    """위도·경도 → 레이더 격자 (x, y). y 는 남쪽에서부터 센다."""
    ra = _RE * _SF / (math.tan(math.pi / 4 + lat * _D2R / 2) ** _SN)
    th = (lon * _D2R - _OLON) * _SN
    return round(REF_X + ra * math.sin(th) / CELL_KM), round(REF_Y + (_RO - ra * math.cos(th)) / CELL_KM)


class RadarGrid:
    def __init__(self, nx: int, ny: int, refl: array.array, obs_time: str, ptype: int, stations: int):
        self.nx, self.ny, self.refl, self.obs_time, self.ptype, self.stations = nx, ny, refl, obs_time, ptype, stations

    def dbz(self, lat: float, lon: float, radius: int = 2) -> float | None:
        """주변(±radius 칸)의 최대 반사도. 관측하지 못한 곳이면 None, 반사가 없으면 -200."""
        xi, yi = grid_xy(lat, lon)
        best = -30000
        for y in range(max(0, yi - radius), min(self.ny, yi + radius + 1)):
            row = y * self.nx
            for x in range(max(0, xi - radius), min(self.nx, xi + radius + 1)):
                v = self.refl[row + x]
                if v > best:
                    best = v
        return None if best <= UNOBSERVED else best / 100

    def max_dbz(self) -> float:
        return max(self.refl) / 100


def parse_radar(data: bytes) -> RadarGrid:
    """레이더 합성 파일(압축 풀린 바이너리) → RadarGrid. 헤더가 맞지 않으면 ValueError."""
    if data[:1] == b"#":    # 아직 올라오지 않은 시각은 '# file not exist (...)' 한 줄이 돌아온다
        raise ValueError("레이더 파일이 아직 올라오지 않음: " + data[:80].decode("utf-8", "ignore").strip())
    if len(data) < HEADER_BYTES:
        raise ValueError(f"레이더 파일이 너무 짧음 ({len(data)}B)")
    ptype = struct.unpack_from("<h", data, 1)[0]
    yy, mo, dd, hh, mi, _ss = struct.unpack_from("<hbbbbb", data, 3)
    stations = data[17]
    nx, ny = struct.unpack_from("<hh", data, 20)
    if not (0 < nx < 5000 and 0 < ny < 5000):
        raise ValueError(f"격자 크기가 이상함 ({nx}x{ny})")
    n = nx * ny
    if len(data) < HEADER_BYTES + 2 * n:
        raise ValueError(f"레이더 파일이 잘림 ({len(data)}B, 필요 {HEADER_BYTES + 2 * n}B)")
    refl = array.array("h")
    refl.frombytes(data[HEADER_BYTES:HEADER_BYTES + 2 * n])
    if sys.byteorder == "big":
        refl.byteswap()
    return RadarGrid(nx, ny, refl, f"{yy:04d}{mo:02d}{dd:02d}{hh:02d}{mi:02d}", ptype, stations)


def build_lookup(grid_nx: int, grid_ny: int, scale: float = 1.5) -> tuple[array.array, int, int]:
    """지도 그림 한 칸마다 어느 레이더 격자를 읽을지 미리 계산 (한 번만). → (색인표, 가로, 세로)"""
    vx, vy, vw, vh = EXTENT
    w, h = int(vw * scale), int(vh * scale)
    out = array.array("i", [-1]) * (w * h)
    k, s, lon0, lat0 = MAP["k"], MAP["s"], MAP["lon0"], MAP["lat0"]
    ks = k * s
    for py in range(h):
        lat = lat0 - (vy + (py + 0.5) / scale) / s
        ra = _RE * _SF / (math.tan(math.pi / 4 + lat * _D2R / 2) ** _SN)
        base = py * w
        for px in range(w):
            lon = lon0 + (vx + (px + 0.5) / scale) / ks
            th = (lon * _D2R - _OLON) * _SN
            xi = round(REF_X + ra * math.sin(th) / CELL_KM)
            yi = round(REF_Y + (_RO - ra * math.cos(th)) / CELL_KM)
            if 0 <= xi < grid_nx and 0 <= yi < grid_ny:
                out[base + px] = yi * grid_nx + xi
    return out, w, h


def render_overlay(grid: RadarGrid, lookup: array.array, w: int, h: int) -> bytes:
    """레이더를 우리 지도 좌표계의 반투명 PNG 로 그린다 (10dBZ 미만은 투명)."""
    from PIL import Image
    pal = [None] * 100
    for d in range(10, 100):
        c = next(p for p in reversed(PALETTE) if d >= p[0])
        pal[d] = bytes((c[1], c[2], c[3], ALPHA))
    buf = bytearray(w * h * 4)
    refl = grid.refl
    for p, i in enumerate(lookup):
        if i < 0:
            continue
        v = refl[i]
        if v < 1000:
            continue
        buf[p * 4:p * 4 + 4] = pal[min(v // 100, 99)]
    out = io.BytesIO()
    Image.frombytes("RGBA", (w, h), bytes(buf)).save(out, "PNG")
    return out.getvalue()


# ── AWS 매분자료 ──
def hub_empty_hint(text: str) -> str:
    """기상청 API허브가 관측값 없이 돌려준 응답을 사람이 읽을 이유로 바꾼다 (응답에는 인증키가 들어 있지 않다)."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    rest = [l for l in lines if l.upper() not in ("#START7777", "#7777END")]
    empty = ("기상청이 관측값 없이 빈 응답을 보냄 — 그 시각 자료가 아직 없거나, 이 PC 시계가 실제보다 빠르거나, "
             "인증키(KMA_HUB_KEY)에 이 자료의 활용 신청이 안 되어 있을 수 있음")
    if not rest:
        return empty
    if all(l.startswith("#") for l in rest):           # 설명 줄만 있고 자료 줄이 없음
        return empty + " (응답 설명: " + " / ".join(l.lstrip("# ") for l in rest)[:160] + ")"
    return "응답: " + " / ".join(rest)[:200]


def parse_aws(text: str) -> dict[int, dict]:
    """nph-aws2_min 응답(disp=1) → {지점번호: {rn15, rn60, rn12h, rnday, re}}. 관측 없음(-50 이하)은 None."""
    def num(s):
        try:
            v = float(s)
        except ValueError:
            return None
        return None if v <= -50 else v
    out = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        p = [x.strip() for x in line.split(",")]
        if len(p) < 15 or not p[1].isdigit():
            continue
        # 열: 0 시각, 1 지점, 2 WD1, 3 WS1, 4 WDS, 5 WSS(최대 순간풍속), 6 WD10, 7 WS10(10분 평균풍속), 8 TA(기온), 9 RE, 10~13 강수, 14 HM(습도)
        out[int(p[1])] = {"time": p[0], "re": num(p[9]), "rn15": num(p[10]), "rn60": num(p[11]),
                          "rn12h": num(p[12]), "rnday": num(p[13]),
                          "ws10": num(p[7]), "wss": num(p[5]), "ta": num(p[8]), "hm": num(p[14])}
    return out


def load_stations(*paths: Path) -> dict[int, dict]:
    """AWS 지점 위치 목록(CSV: stn,lat,lon,name[,address]). 뒤에 오는 파일이 앞의 것을 덮어쓴다. address 열은 없어도 된다."""
    out = {}
    for path in paths:
        if not path or not Path(path).exists():
            continue
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    out[int(row["stn"])] = {"lat": float(row["lat"]), "lon": float(row["lon"]), "name": row.get("name", "") or "",
                                            "address": row.get("address", "") or ""}
                except (KeyError, ValueError):
                    continue
    return out


class Weather:
    """레이더와 AWS 를 주기적으로 받아 두고, 상황판에 줄 요약을 만든다. 실패하면 이전 값을 유지하고 이유만 기록한다."""

    def __init__(self, cfg: dict):
        self.cfg = cfg.get("weather", {}) or {}
        self.enabled = bool(self.cfg.get("enabled", False))
        root = Path(__file__).parent
        self.stations = load_stations(root / "aws_stations_seed.csv",
                                      Path(self.cfg.get("stations_file", Path(cfg.get("database", "data/x.db")).parent / "aws_stations.csv")))
        self.radar: RadarGrid | None = None
        self.png: bytes | None = None
        self.png_version = ""
        self.frames: list[dict] = []        # 재생용 지난 레이더 그림 [{obs, png}], 오래된 것부터
        self._backfilled = False
        self.region_dbz: dict[str, tuple[float, float]] = {}
        self.aws: dict[int, dict] = {}
        self._aws_prev: dict | None = None
        self.status = {"radar": {"ok": None, "error": None, "obs": None, "fetched_at": None},
                       "aws": {"ok": None, "error": None, "obs": None, "fetched_at": None}}
        self._lookup = None
        self._points = [(n, lat, lon) for n, lat, lon in regions.points()]

    def _now(self) -> datetime:
        return datetime.now(KST)

    @property
    def refresh_sec(self) -> int:
        return int(self.cfg.get("refresh_sec", 300))

    def _key(self) -> str:
        key = os.environ.get(self.cfg.get("api_key_env", "KMA_HUB_KEY"), "")
        if not key:
            raise RuntimeError("환경변수 KMA_HUB_KEY(기상청 API허브 인증키)가 없습니다")
        return urllib.parse.unquote(key)

    def _get(self, path: str, timeout: float = 60, **q) -> bytes:
        url = HUB + path + "?" + urllib.parse.urlencode({**q, "authKey": self._key()})
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "jebotalk-alert"}), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:   # 응답에 키가 들어 있지 않도록 주소는 오류에 넣지 않는다
            raise RuntimeError(f"기상청 API허브 HTTP {e.code}: {e.read(120).decode('utf-8', 'ignore')}") from None

    # ── 레이더 ──
    def _fetch_grid(self, tm: str) -> RadarGrid:
        raw = self._get("typ04/url/rdr_cmp_file.php", tm=tm, data="bin", cmp="HSR")
        data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        return parse_radar(data)

    def _render(self, grid: RadarGrid) -> bytes:
        if self._lookup is None or self._lookup[3:] != (grid.nx, grid.ny):
            scale = float(self.cfg.get("overlay_scale", 1.5))
            arr, w, h = build_lookup(grid.nx, grid.ny, scale)
            self._lookup = (arr, w, h, grid.nx, grid.ny)
        return render_overlay(grid, self._lookup[0], self._lookup[1], self._lookup[2])

    def _add_frame(self, obs: str, png: bytes) -> None:
        """재생용 레이더 그림 목록에 넣는다 (시각 순, 같은 시각은 덮어씀, 최대 radar_frames 장). 목록은 통째로 바꿔 끼워서 읽는 쪽이 안전하다."""
        frames = [f for f in self.frames if f["obs"] != obs] + [{"obs": obs, "png": png}]
        frames.sort(key=lambda f: f["obs"])
        self.frames = frames[-int(self.cfg.get("radar_frames", 12)):]

    def png_for(self, obs: str) -> bytes | None:
        return next((f["png"] for f in self.frames if f["obs"] == obs), None)

    def _backfill(self, latest: str) -> None:
        """처음 켰을 때 최근 한 시간 안의 지난 레이더를 받아 재생 목록을 채운다. 한 장이 없거나 실패해도 건너뛴다."""
        n = int(self.cfg.get("radar_frames", 12))
        t0 = datetime.strptime(latest, "%Y%m%d%H%M")
        have = {f["obs"] for f in self.frames}
        fails = 0
        for i in range(1, n):
            tm = (t0 - timedelta(minutes=5 * i)).strftime("%Y%m%d%H%M")
            if tm in have:
                continue
            try:
                self._add_frame(tm, self._render(self._fetch_grid(tm)))
                fails = 0
            except Exception as e:
                fails += 1
                log.info("지난 레이더 %s 를 건너뜀: %s", tm, e)
                if fails >= 3:                                 # 연달아 없으면 더 이전도 없을 가능성이 커서 그만 둔다
                    break

    def refresh_radar(self) -> bool:
        st = self.status["radar"]
        try:
            lag = int(self.cfg.get("radar_lag_min", 12))      # 관측 후 파일이 올라오기까지 약 7분
            now = self._now() - timedelta(minutes=lag)
            now = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
            last_err = None
            for back in range(4):                              # 아직 안 올라왔으면 5분씩 앞 시각으로
                tm = (now - timedelta(minutes=5 * back)).strftime("%Y%m%d%H%M")
                if self.radar and self.radar.obs_time >= tm:
                    return False                               # 이미 가진 것이 최신
                try:
                    grid = self._fetch_grid(tm)
                    break
                except (RuntimeError, ValueError, OSError, EOFError) as e:
                    last_err = e
            else:
                raise RuntimeError(f"레이더 파일을 받지 못함: {last_err}")
            self.png = self._render(grid)
            self.radar = grid
            self.png_version = grid.obs_time
            self._add_frame(grid.obs_time, self.png)
            self.region_dbz = {}
            for name, lat, lon in self._points:
                d = grid.dbz(lat, lon, radius=int(self.cfg.get("region_radius_cells", 8)))
                if d is not None and d >= 10:
                    self.region_dbz[name] = (round(d, 1), round(rain_rate(d), 1))
            st.update(ok=True, error=None, obs=grid.obs_time, fetched_at=time.time() * 1000)
            if not self._backfilled:                           # 최신 한 장을 먼저 보여 준 뒤, 지난 장들을 채운다
                self._backfilled = True
                self._backfill(grid.obs_time)
            return True
        except Exception as e:
            st.update(ok=False, error=f"{type(e).__name__}: {e}")
            log.warning("레이더 갱신 실패: %s", e)
            return False

    # ── AWS ──
    def _fetch_aws(self, tm: str) -> dict[int, dict]:
        text = self._get("typ01/cgi-bin/url/nph-aws2_min", timeout=30, tm2=tm, stn=0, disp=1, help=0).decode("utf-8", "ignore")
        data = parse_aws(text)
        if not data:
            raise RuntimeError("AWS 응답에서 관측값을 읽지 못함: " + hub_empty_hint(text))
        return data

    def refresh_aws(self) -> bool:
        st = self.status["aws"]
        try:
            t0 = self._now() - timedelta(minutes=int(self.cfg.get("aws_lag_min", 3)))
            try:
                data = self._fetch_aws(t0.strftime("%Y%m%d%H%M"))
            except RuntimeError as e:                          # 그 시각 자료가 아직 없거나 PC 시계가 빠르면 빈 응답이 온다 → 10분 전 자료로 한 번 더
                if "관측값을 읽지 못함" not in str(e):
                    raise
                data = self._fetch_aws((t0 - timedelta(minutes=10)).strftime("%Y%m%d%H%M"))
            obs = next(iter(data.values()))["time"]
            obs_t = datetime.strptime(obs, "%Y%m%d%H%M")
            prev = self._aws_prev
            if prev and obs_t <= prev["t"]:
                return False                                   # 새 관측이 아직 없음
            # '지금 비가 오는가'는 일 누적 강수량이 직전 관측(약 5분 전)보다 늘었는지로 판단한다.
            # 기상청의 강수 감지(RE)는 전 지점이 비어 있어 쓸 수 없고, 15분·60분 누적은 이미 그친 곳도 포함하기 때문.
            if not prev or not (3 <= (obs_t - prev["t"]).total_seconds() / 60 <= 20):
                try:
                    pt = obs_t - timedelta(minutes=5)
                    prev = {"t": pt, "data": self._fetch_aws(pt.strftime("%Y%m%d%H%M"))}
                except Exception as e:                         # 직전 값을 못 받으면 15분 누적으로 대신하고 근사 표시
                    log.warning("직전 AWS 관측을 받지 못함: %s", e)
                    prev = None
            for stn, r in data.items():
                pr = (prev or {}).get("data", {}).get(stn)
                d = None
                if pr and r["rnday"] is not None and pr["rnday"] is not None and r["rnday"] >= pr["rnday"]:
                    d = round(r["rnday"] - pr["rnday"], 2)     # 0시에 초기화돼 줄어든 경우는 계산하지 않음
                r["d5"] = d
                r["approx"] = d is None
                r["now"] = bool(d > 0) if d is not None else bool((r["rn15"] or 0) > 0)
            self._aws_prev = {"t": obs_t, "data": data}
            self.aws = data
            st.update(ok=True, error=None, obs=obs, fetched_at=time.time() * 1000)
            return True
        except Exception as e:
            st.update(ok=False, error=f"{type(e).__name__}: {e}")
            log.warning("AWS 갱신 실패: %s", e)
            return False

    def refresh(self) -> bool:
        if not self.enabled:
            return False
        a = self.refresh_radar()
        b = self.refresh_aws()
        return a or b

    # ── 상황판에 주는 요약 ──
    def summary(self) -> dict:
        # 위치를 아는 모든 관측소: now=지금 비가 오는 중, 아니면 rn60 으로 '최근에 그침' / '비 없음'을 구분한다
        pts = []
        for stn, r in self.aws.items():
            loc = self.stations.get(stn)
            if loc and (r.get("rn60") is not None or r.get("rn15") is not None or r.get("rnday") is not None):
                addr = address_of(stn, loc.get("address", ""))
                pts.append({"stn": stn, "name": loc["name"], "address": loc.get("address", ""), "lat": loc["lat"], "lon": loc["lon"],
                            "area": short_area(addr), "mtn": is_mountain(loc["name"], addr),   # 어디인지·산지 관측소인지 (상태 줄 '시간당 최대'·'순간풍속 최대')
                            "rn15": r["rn15"], "rn60": r["rn60"], "rnday": r["rnday"], "d5": r.get("d5"),
                            "now": bool(r.get("now")), "approx": bool(r.get("approx")),
                            "ws": r.get("ws10"), "wg": r.get("wss"), "ta": r.get("ta")})   # 바람(평균·순간 m/s)과 기온(℃): 강풍·폭염·한파 제보와 맞춰 보는 용도
        return {
            "rain_now": sum(1 for p in pts if p["now"]),
            "enabled": self.enabled, "status": self.status, "radar_version": self.png_version, "extent": list(EXTENT),
            "radar_frames": [f["obs"] for f in self.frames],
            "radar_max_dbz": round(self.radar.max_dbz(), 1) if self.radar else None,
            "regions": {n: list(v) for n, v in self.region_dbz.items()},
            "stations": pts, "station_total": len(self.stations), "aws_total": len(self.aws),
            "aws_unlocated": sum(1 for stn in self.aws if stn not in self.stations),   # 응답은 오는데 위치를 모르는 관측소
        }
