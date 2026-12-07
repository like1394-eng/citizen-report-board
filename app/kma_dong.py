"""날씨누리(기상청 웹) 바로가기: 제보 장소의 위도·경도로 가장 가까운 행정동을 찾아 그 동네 날씨 화면 주소를 만든다 (2026-12-01).

날씨누리는 https://www.weather.go.kr/w/index.do#dong/{행정동 10자리}/{위도}/{경도}/{주소}/SCH/{장소명} 으로 열면
그 지점의 현재 날씨·특보·가까운 관측소·시간별 예보를 바로 보여 준다. 행정동 번호가 비거나 틀리면 무시하고 마지막으로 본 곳을 보여 주므로
번호가 꼭 필요하다. 번호는 날씨누리 화면이 '현재 위치'를 찾을 때 쓰는 주소(rest/zone/find/dong.do, 기상청 격자 x·y + 위도·경도)로 얻는다.
공개 API 가 아니라 웹 화면이 쓰는 주소이므로, 근무자가 '날씨' 단추를 누를 때만 한 번 묻고 결과를 기억해 둔다.
실패하면 날씨누리 첫 화면 주소를 돌려준다.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import urllib.parse
import urllib.request

log = logging.getLogger("kma_dong")

HOME = "https://www.weather.go.kr/w/index.do"
FIND = "https://www.weather.go.kr/w/rest/zone/find/dong.do"
_CACHE: dict[tuple[float, float], dict] = {}
_LOCK = threading.Lock()
_MAX = 2000


def dfs_xy(lat: float, lon: float) -> tuple[int, int]:
    """위도·경도 → 기상청 동네예보 격자 (x, y). 기상청 단기예보 안내서의 람베르트 정각원추도법 (격자 5km)."""
    re_, grid, slat1, slat2, olon, olat, xo, yo = 6371.00877, 5.0, 30.0, 60.0, 126.0, 38.0, 43, 136
    d = math.pi / 180.0
    re_ /= grid
    s1, s2, olon_r, olat_r = slat1 * d, slat2 * d, olon * d, olat * d
    sn = math.log(math.cos(s1) / math.cos(s2)) / math.log(math.tan(math.pi * 0.25 + s2 * 0.5) / math.tan(math.pi * 0.25 + s1 * 0.5))
    sf = math.tan(math.pi * 0.25 + s1 * 0.5) ** sn * math.cos(s1) / sn
    ro = re_ * sf / math.tan(math.pi * 0.25 + olat_r * 0.5) ** sn
    ra = re_ * sf / math.tan(math.pi * 0.25 + lat * d * 0.5) ** sn
    th = lon * d - olon_r
    if th > math.pi:
        th -= 2 * math.pi
    if th < -math.pi:
        th += 2 * math.pi
    th *= sn
    return int(math.floor(ra * math.sin(th) + xo + 0.5)), int(math.floor(ro - ra * math.cos(th) + yo + 0.5))


def _fetch(lat: float, lon: float, timeout: float = 6.0) -> dict | None:
    x, y = dfs_xy(lat, lon)
    q = urllib.parse.urlencode({"x": x, "y": y, "lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "lang": "kor"})
    req = urllib.request.Request(f"{FIND}?{q}", headers={"User-Agent": "jebotalk-alert", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        rows = json.loads(r.read().decode("utf-8"))
    row = rows[0] if isinstance(rows, list) and rows else None
    if not row or not str(row.get("code", "")).isdigit():
        return None
    return {"code": str(row["code"]), "name": row.get("name") or row.get("shortName") or ""}


def nearest_dong(lat: float, lon: float, fetch=_fetch) -> dict | None:
    """가장 가까운 행정동 {"code", "name"} (약 100m 단위로 기억해 두고 다시 묻지 않는다)."""
    key = (round(lat, 3), round(lon, 3))
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
    hit = fetch(lat, lon)
    if hit:
        with _LOCK:
            if len(_CACHE) >= _MAX:
                _CACHE.clear()
            _CACHE[key] = hit
    return hit


def page_url(code: str, lat: float, lon: float, name: str, label: str) -> str:
    q = lambda s: urllib.parse.quote(str(s or "").replace("/", " "), safe="")   # noqa: E731  ('/' 는 주소 구분자라서 뺀다)
    return f"{HOME}#dong/{code}/{lat:.6f}/{lon:.6f}/{q(name)}/SCH/{q(label or name)}"


def link(base: dict | None, fetch=_fetch) -> dict:
    """places.basis 결과(기준점) → {"url", "dong", "label", "error"}. 실패하면 날씨누리 첫 화면."""
    if not base or base.get("lat") is None:
        return {"url": HOME, "error": "지역 위치를 알 수 없어 날씨누리 첫 화면을 엽니다"}
    try:
        d = nearest_dong(float(base["lat"]), float(base["lon"]), fetch)
    except Exception as e:  # noqa: BLE001
        log.warning("날씨누리 행정동 찾기 실패: %s", e)
        d = None
    if not d:
        return {"url": HOME, "label": base.get("label"), "error": "날씨누리에서 동네를 찾지 못해 첫 화면을 엽니다"}
    return {"url": page_url(d["code"], float(base["lat"]), float(base["lon"]), d["name"], base.get("label") or d["name"]),
            "dong": d["name"], "label": base.get("label"), "kind": base.get("kind")}
