"""브이월드의 최신 행정경계(행정안전부)로 읍면동·시군구 위치 파일 app/geo_admin.json 을 만든다.

- 읍면동 LT_C_ADEMD_INFO (약 5천 곳, 법정동 이름 — 예: '모현동1가'), 시군구 LT_C_ADSIGG_INFO (약 250곳).
- 경계 도형은 저장하지 않고 중심점(가장 큰 조각의 무게중심)과 대략적인 범위만 둔다. 한 번 받아 두면 키가 없어도 쓴다.
- 키: 환경변수 VWORLD_KEY. 호출은 읍면동 51쪽 + 시군구 3쪽 정도.

사용:  py -3.12 tools/build_vworld_geo.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "geo_admin.json"
BOX = "BOX(124.5,33.0,131.0,38.7)"


def key() -> str:
    k = os.environ.get("VWORLD_KEY", "").strip()
    if not k and os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as h:
            k = winreg.QueryValueEx(h, "VWORLD_KEY")[0].strip()
    if not k:
        sys.exit("환경변수 VWORLD_KEY 가 없습니다")
    return k


def fetch(layer: str, page: int, size: int, k: str) -> dict:
    q = urllib.parse.urlencode({"service": "data", "request": "GetFeature", "data": layer, "geomFilter": BOX, "geometry": "true", "size": str(size),
                                "page": str(page), "format": "json", "errorformat": "json", "domain": "localhost", "crs": "EPSG:4326", "key": k}, safe=":,()")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request("https://api.vworld.kr/req/data?" + q, headers={"User-Agent": "jebotalk-alert"}), timeout=180) as r:
                d = json.loads(r.read())["response"]
            if d.get("status") == "ERROR":
                raise RuntimeError(d.get("error"))
            return d
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                raise
            print("  재시도:", e, flush=True)
            time.sleep(5)


def ring_centroid(ring):
    a = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        c = x0 * y1 - x1 * y0
        a += c
        cx += (x0 + x1) * c
        cy += (y0 + y1) * c
    return (cx / (3 * a), cy / (3 * a), abs(a) / 2) if a else (ring[0][0], ring[0][1], 0.0)


def summarize(geom: dict):
    """MultiPolygon/Polygon → (경도, 위도, [최소경도, 최소위도, 최대경도, 최대위도]). 중심은 가장 큰 조각의 무게중심."""
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    best = None
    xs, ys = [], []
    for poly in polys:
        ring = [tuple(p[:2]) for p in poly[0]]
        xs += [p[0] for p in ring]
        ys += [p[1] for p in ring]
        c = ring_centroid(ring)
        if best is None or c[2] > best[2]:
            best = c
    return round(best[0], 5), round(best[1], 5), [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]


def run(layer: str, name_key: str, extra=()):
    k = key()
    out, page = [], 1
    size = 100 if layer.endswith("ADEMD_INFO") else 100
    while True:
        d = fetch(layer, page, size, k)
        for f in d["result"]["featureCollection"]["features"]:
            p = f["properties"]
            lon, lat, bbox = summarize(f["geometry"])
            out.append({"name": p[name_key], "full": p["full_nm"], "code": p.get("emd_cd") or p.get("sig_cd"), "lat": lat, "lon": lon, "bbox": bbox})
        total = int(d["page"]["total"])
        print(f"{layer} {page}/{total}", flush=True)
        if page >= total:
            return out
        page += 1


def main():
    emd = run("LT_C_ADEMD_INFO", "emd_kor_nm")
    sgg = run("LT_C_ADSIGG_INFO", "sig_kor_nm")
    OUT.write_text(json.dumps({"source": "브이월드 행정구역(행정안전부), 법정동 기준", "built": time.strftime("%Y-%m-%d"), "emd": emd, "sgg": sgg},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"읍면동 {len(emd)}곳, 시군구 {len(sgg)}곳 → {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
