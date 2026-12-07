"""브이월드(VWorld) 장소·도로명 검색으로 제보 장소의 좌표를 찾는다 (도로 CCTV 기준점용).

- 제보 장소 글에서 지명 사전(app/geo_places.json)에 없는 시설·명소·도로명("익산리틀야구장", "교촌1길")을 찾는다.
- 검색은 그 제보의 시군구청 주변(약 30km 안)으로 좁힌다. 전국으로 찾으면 '산방산'이 거제부터 나온다.
- 지역 이름을 뗀 낱말로 찾는다 ('익산리틀야구장' 통째로는 결과가 없고 '리틀야구장'은 나옴). 도로명은 검색 결과에 좌표가 없어 주소 변환(getcoord)으로 얻는다.
- 같은 (지역, 낱말)은 data/vworld_cache.json 에 저장해 다시 묻지 않는다 (찾지 못한 것은 7일).
- 인증키: 환경변수 VWORLD_KEY. 서버에서만 부르고 화면에는 넣지 않는다. 서비스 주소(domain)를 붙여야 인증이 안정적이다 (cfg domain, 기본 localhost).
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("vworld")

SEARCH = "https://api.vworld.kr/req/search"
ADDRESS = "https://api.vworld.kr/req/address"
MISS_TTL = 7 * 86400
ROAD_END = ("길", "로", "대로")
# 너무 흔해서 찾으면 엉뚱한 곳이 나오는 시설 낱말 (같은 시군구에 수십 곳)
TOO_GENERIC = frozenset("야구장 축구장 공원 학교 초등학교 중학교 고등학교 시장 터미널 정류장 주유소 병원 아파트 마트 편의점 공장 현장 체육관 경기장 주차장 도서관 다리 육교 터널 저수지 하천 제방 산 강 바다 해안 해변 "
                        "공단 산단 산업단지".split())


def _km(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, x)))


class VWorld:
    def __init__(self, cfg: dict):
        c = cfg.get("vworld") or {}
        self.enabled = bool(c.get("enabled", True))
        self.key_env = c.get("api_key_env", "VWORLD_KEY")
        self.domain = c.get("domain", "localhost")
        self.timeout = float(c.get("timeout_sec", 6))
        self.radius_km = float(c.get("radius_km", 30))
        self.path = Path(c.get("cache", "data/vworld_cache.json"))
        self.calls = 0
        self.last_error = ""
        self._lock = threading.Lock()
        self._cache: dict = {}
        self._mem: dict = {}
        self.tiles_dir = Path(c.get("tiles", "data/vworld_tiles"))
        try:
            self._cache = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def key(self) -> str:
        return os.environ.get(self.key_env, "").strip()

    def ready(self) -> bool:
        return self.enabled and bool(self.key())

    def summary(self) -> dict:
        return {"enabled": self.enabled, "nokey": self.enabled and not self.key(), "calls": self.calls, "cached": len(self._cache), "last_error": self.last_error}

    # ── 호출 ──
    def _get(self, url: str, params: dict) -> dict:
        q = {**params, "key": self.key(), "domain": self.domain, "format": "json", "errorformat": "json"}
        req = urllib.request.Request(url + "?" + urllib.parse.urlencode(q, safe=":,()"), headers={"User-Agent": "jebotalk-alert"})
        self.calls += 1
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            d = json.loads(r.read())["response"]
        if d.get("status") == "ERROR":
            raise RuntimeError(f"브이월드 오류 {((d.get('error') or {}).get('code'))}: {((d.get('error') or {}).get('text'))}")
        return d

    @staticmethod
    def _in_area(addr: str, area: str) -> bool:
        """검색 결과 주소가 그 시군구(·구) 안인지. area = '경기도 고양시 일산동구'. 브이월드 검색은 범위(bbox)를 엄격히 지키지 않아
        흔한 이름('동문굿모닝힐')은 인천·용인 것이 먼저 나온다 → 주소로 거른다."""
        parts = area.split()
        if len(parts) < 2 or not addr:
            return True                                   # 주소가 없으면 거리로만 판단
        sgg = parts[1]
        stem = sgg.rstrip("시군구")
        ok = sgg in addr or (len(stem) >= 2 and stem in addr)   # 세종: '세종특별자치시'
        if ok and len(sgg) <= 2:                          # '중구'·'동구'처럼 여러 시도에 있는 이름은 시도까지 맞아야
            ok = addr[:2] == parts[0][:2]
        return ok

    def _place(self, token: str, lat: float, lon: float, radius: float | None = None, area: str = "") -> dict | None:
        radius = radius or self.radius_km
        r = radius / 111.0
        bbox = f"{lon - r * 1.25:.4f},{lat - r:.4f},{lon + r * 1.25:.4f},{lat + r:.4f}"
        sgg = area.split()[1] if len(area.split()) > 1 else ""
        gu = area.split()[2] if len(area.split()) > 2 else ""
        queries = [token] + ([f"{sgg} {token}"] if sgg else [])    # 흔한 이름은 지역을 붙여 한 번 더
        for q in queries:
            d = self._get(SEARCH, {"service": "search", "request": "search", "version": "2.0", "size": "30", "query": q, "type": "place", "bbox": bbox})
            hits = []
            for it in ((d.get("result") or {}).get("items") or []):
                pt = it.get("point") or {}
                try:
                    la, lo = float(pt["y"]), float(pt["x"])
                except (KeyError, TypeError, ValueError):
                    continue
                a = it.get("address") or {}
                addr = (a.get("road") or "") or (a.get("parcel") or "")
                title = it.get("title") or ""
                if token not in title or _km(lat, lon, la, lo) > radius or not self._in_area(addr, area):   # 제목에 낱말, 그 지역 안
                    continue
                hits.append((0 if gu and gu in addr else 1, 0 if "/" not in title else 1, len(title), la, lo, title, addr))
            if hits:
                hits.sort()
                _, _, _, la, lo, title, addr = hits[0]
                spots = []                                # 같은 이름의 서로 떨어진 곳 수 (한 단지의 입구·동은 400m 안이라 한 곳)
                for h in hits:
                    if all(_km(h[3], h[4], y, x) > 0.4 for y, x in spots):
                        spots.append((h[3], h[4]))
                return {"lat": la, "lon": lo, "label": title, "address": addr, "same_name": len(spots)}
        return None

    def _road(self, token: str, area: str, lat: float, lon: float, radius: float | None = None) -> dict | None:
        d = self._get(ADDRESS, {"service": "address", "request": "getcoord", "version": "2.0", "crs": "epsg:4326", "address": f"{area} {token}", "type": "road"})
        pt = ((d.get("result") or {}).get("point")) or {}
        try:
            la, lo = float(pt["y"]), float(pt["x"])
        except (KeyError, TypeError, ValueError):
            return None
        if _km(lat, lon, la, lo) > (radius or self.radius_km):
            return None
        return {"lat": la, "lon": lo, "label": token}

    def address(self, full: str, kind: str, lat: float, lon: float, radius_km: float | None = None) -> dict | None:
        """주소('경기도 고양시 일산동구 중앙로 1275', kind road|parcel) → {"lat","lon","label"}. 도로명으로 안 나오면 지번으로도 찾아 본다."""
        if not self.ready():
            return None
        now = time.time()
        key = f"addr|{full}"
        hit = self._cache.get(key, "?")
        if hit != "?" and (hit is not None or now - self._cache.get(key + "|t", 0) < MISS_TTL):
            return hit
        res = None
        try:
            for typ in (kind, "parcel" if kind == "road" else "road"):
                d = self._get(ADDRESS, {"service": "address", "request": "getcoord", "version": "2.0", "crs": "epsg:4326", "address": full, "type": typ})
                pt = ((d.get("result") or {}).get("point")) or {}
                try:
                    la, lo = float(pt["y"]), float(pt["x"])
                except (KeyError, TypeError, ValueError):
                    continue
                if _km(lat, lon, la, lo) <= (radius_km or self.radius_km):
                    res = {"lat": la, "lon": lo, "label": full}
                    break
            self.last_error = ""
        except Exception as e:  # noqa: BLE001 — 실패하면 다음 방법(건물 이름·시군구청)으로
            self.last_error = str(e)
            log.warning("브이월드 주소 변환 실패(%s): %s", full, e)
            return None
        with self._lock:
            self._cache[key] = res
            if res is None:
                self._cache[key + "|t"] = now
        self._save()
        return res

    def locate(self, area: str, lat: float, lon: float, tokens: list[str], radius_km: float | None = None) -> dict | None:
        """제보 장소 낱말 중 처음 찾은 곳 {"lat","lon","label"}. area = 주소 변환에 쓸 '충청남도 금산군', (lat, lon) = 그 시군구청."""
        if not self.ready():
            return None
        now = time.time()
        stem = area.split()[-1].rstrip("시군구") if area.split() else ""
        clean = []
        for t in tokens:
            if stem and len(stem) >= 2 and t.startswith(stem) and len(t) - len(stem) >= 2 and t[len(stem):] not in TOO_GENERIC:
                t = t[len(stem):]                      # '익산리틀야구장' → '리틀야구장' (지역 이름이 붙은 낱말)
                                                       # 단, '남동공단' → '공단' 처럼 흔한 말만 남으면 떼지 않는다 ('공단'으로 찾아 'CU 6공단1호점'이 잡혔음, 2026-12-01)
            if len(t) >= 2 and t not in TOO_GENERIC and t not in clean:
                clean.append(t)
        for tok in clean[:3]:
            key = f"v2|{area}|{tok}"                  # v2: 검색 결과를 주소로 거른 뒤 (예전 저장분은 다른 도시 것이 섞여 있어 다시 찾는다)
            hit = self._cache.get(key, "?")
            if hit != "?" and (hit is not None or now - self._cache.get(key + "|t", 0) < MISS_TTL):
                if hit:
                    return hit
                continue
            try:
                res = self._road(tok, area, lat, lon, radius_km) if tok.endswith(ROAD_END) else self._place(tok, lat, lon, radius_km, area)
                self.last_error = ""
            except Exception as e:  # noqa: BLE001 — 실패해도 기준점은 시군구청으로 돌아간다 (저장하지 않아 다음에 다시 시도)
                self.last_error = str(e)
                log.warning("브이월드 검색 실패(%s): %s", tok, e)
                return None
            with self._lock:
                self._cache[key] = res
                if res is None:
                    self._cache[key + "|t"] = now
            self._save()
            if res:
                return res
        return None

    def parcel(self, lat: float, lon: float) -> dict | None:
        """좌표가 놓인 필지 {"pnu","addr","jimok"} (연속지적도 LP_PA_CBND_BUBUN, 건물 정보 조회용 — app/building.py).
        바다·도로 밖 등 필지가 없으면 None. 같은 좌표는 저장해 두고 다시 묻지 않는다 (필지가 없던 것은 7일)."""
        if not self.ready():
            return None
        now = time.time()
        key = f"pcl|{lat:.6f},{lon:.6f}"
        hit = self._cache.get(key, "?")
        if hit != "?" and (hit is not None or now - self._cache.get(key + "|t", 0) < MISS_TTL):
            return hit
        try:
            d = self._get("https://api.vworld.kr/req/data", {"service": "data", "request": "GetFeature", "data": "LP_PA_CBND_BUBUN", "geometry": "false",
                                                              "attribute": "true", "size": "1", "geomFilter": f"POINT({lon:.7f} {lat:.7f})", "crs": "EPSG:4326"})
            self.last_error = ""
        except Exception as e:  # noqa: BLE001 — 저장하지 않아 다음에 다시 시도
            self.last_error = str(e)
            log.warning("브이월드 필지 찾기 실패(%.5f, %.5f): %s", lat, lon, e)
            return None
        feats = (((d.get("result") or {}).get("featureCollection") or {}).get("features")) or []
        p = (feats[0].get("properties") or {}) if feats else {}
        res = None
        if str(p.get("pnu") or "").isdigit() and len(str(p["pnu"])) == 19:
            jibun = str(p.get("jibun") or "").split()
            res = {"pnu": str(p["pnu"]), "addr": str(p.get("addr") or ""), "jimok": jibun[-1] if len(jibun) > 1 else ""}   # '257-38 장' → 지목 '장'(공장용지)
        with self._lock:
            self._cache[key] = res
            if res is None:
                self._cache[key + "|t"] = now
        self._save()
        return res

    # ── 배경지도 타일·하천망 (지역 상세 지도 창용): 서버가 대신 받아 와서 키가 화면에 나가지 않는다 ──
    TILE_LAYERS = {"Base": "png", "Satellite": "jpeg", "Hybrid": "png", "midnight": "png"}   # midnight: 상황판 큰 지도의 배경 (어두운 화면에 맞춤)

    @staticmethod
    def is_image(b: bytes) -> bool:
        """진짜 그림(PNG·JPEG)인지. 브이월드는 점검 중에 지도 조각 대신 안내 웹페이지(HTML)를 200 으로 돌려준다
        (2026-11-27 18:00~24:00 점검 때 그 웹페이지가 지도 조각으로 저장돼 상세 지도가 깨졌다)."""
        return len(b) >= 100 and (b[:8] == b"\x89PNG\r\n\x1a\n" or b[:3] == b"\xff\xd8\xff")

    def tile(self, layer: str, z: int, y: int, x: int) -> tuple[bytes, str]:
        ext = self.TILE_LAYERS.get(layer)
        if not ext or not (6 <= z <= 19) or x < 0 or y < 0 or x >= 2 ** z or y >= 2 ** z:
            raise ValueError("타일 번호가 올바르지 않습니다")
        ctype = "image/jpeg" if ext == "jpeg" else "image/png"
        f = self.tiles_dir / layer / str(z) / f"{x}_{y}.{ext}"
        try:
            b = f.read_bytes()
            if self.is_image(b):
                return b, ctype
            f.unlink()                                    # 예전에 잘못 저장된 것(점검 안내 웹페이지 등)은 지우고 다시 받는다
        except OSError:
            pass
        if not self.ready():
            raise RuntimeError(f"브이월드 인증키({self.key_env})가 없습니다")
        url = f"https://api.vworld.kr/req/wmts/1.0.0/{self.key()}/{layer}/{z}/{y}/{x}.{ext}"
        self.calls += 1
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "jebotalk-alert"}), timeout=self.timeout) as r:
            b = r.read()
        if not self.is_image(b):                          # 그림이 아니면 저장하지 않는다 (점검 안내·오류 응답)
            raise RuntimeError("브이월드가 지도 조각 대신 다른 응답을 보냈습니다 (점검 중이거나 키·서비스 주소 확인 필요)")
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b)
        except OSError:
            pass
        return b, ctype

    def streams(self, minx: float, miny: float, maxx: float, maxy: float, max_pts: int = 3000) -> list[dict]:
        """보이는 범위의 하천(한강홍수통제소 하천망, 면 도형) → [{name, kind, rings:[[[경도,위도]...]]}]. 점이 많으면 솎아 max_pts 안으로 줄인다."""
        if not (maxx - minx <= 0.7 and maxy - miny <= 0.7):
            raise ValueError("범위가 너무 넓습니다 (더 확대하세요)")
        key = f"S|{minx:.3f},{miny:.3f},{maxx:.3f},{maxy:.3f}"
        hit = self._mem.get(key)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        d = self._get("https://api.vworld.kr/req/data", {"service": "data", "request": "GetFeature", "data": "LT_C_WKMSTRM", "geometry": "true", "size": "100", "page": "1",
                                                          "geomFilter": f"BOX({minx},{miny},{maxx},{maxy})", "crs": "EPSG:4326"})
        feats = (((d.get("result") or {}).get("featureCollection") or {}).get("features")) or []
        out, total = [], 0
        for f in feats:
            g = f.get("geometry") or {}
            polys = g.get("coordinates") if g.get("type") == "MultiPolygon" else [g.get("coordinates")] if g.get("type") == "Polygon" else []
            rings = [[[round(p[0], 5), round(p[1], 5)] for p in poly[0]] for poly in polys if poly]
            if rings:
                out.append({"name": (f.get("properties") or {}).get("riv_nm") or "", "kind": (f.get("properties") or {}).get("cat_nam") or "", "rings": rings})
                total += sum(len(r) for r in rings)
        if total > max_pts:
            k = -(-total // max_pts)
            for o in out:
                o["rings"] = [r[::k] + ([r[-1]] if len(r[::k]) and r[::k][-1] != r[-1] else []) for r in o["rings"] if len(r) >= 6]
        self._mem[key] = (time.time(), out)
        return out

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass
