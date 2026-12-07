"""도로 CCTV 기준점용 지명 사전 만들기 → app/geo_places.json

- 시군구청 위치: 시군구마다 '○○시청/군청/구청'(이름이 정확히 같은 것) 중 그 시군구 경계 중심에 가장 가까운 것 (40km 안).
  못 찾은 곳(작은 자치구 몇 곳, 섬 지역 등)은 경계 중심점을 그대로 쓴다.
- 지명: 읍·면·동(행정동 경계 중심, 지명 점, 주민센터·행정복지센터 위치), 리(마을), 철도·지하철역(이름 뒤에 '역'을 붙임).
- 자료: OpenStreetMap (© OpenStreetMap contributors, ODbL) — Overpass API 로 받는다. 받은 원본을 --raw 폴더에 두면 다시 받지 않는다.

사용:
    py -3.12 tools/build_places.py                 # Overpass 에서 받아 만든다 (몇 분 걸림)
    py -3.12 tools/build_places.py --raw 폴더       # 이미 받은 원본(JSON)으로 만든다
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import regions  # noqa: E402

OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
AREA = 'area["ISO3166-1"="KR"][admin_level=2]->.kr;'
QUERIES = {
    "townhall": 'nwr["amenity"="townhall"](area.kr);',
    "admin8": 'relation["boundary"="administrative"]["admin_level"="8"](area.kr);',
    "placeq": 'node["place"~"^(suburb|quarter|neighbourhood|town)$"](area.kr);',
    "village": 'node["place"~"^(village|hamlet)$"](area.kr);',
    "station": 'nwr["railway"="station"](area.kr);',
}
# 시군구청: 지역 이름 + '청' 이 정확히 같은 것 (이름 정규식 검색은 Overpass 가 무거워 실패하므로 정확한 이름으로 묻는다)
# 지도 자료에서 이름이 조금 다른 청사 (제1청사·복합청사, 사하구청은 바로 앞 정류장 위치)
EXTRA_HALLS = {"제주 서귀포시": "서귀포시청 제1청사", "서울 종로구": "종로구청 복합청사", "부산 사하구": "사하구청.당리역"}
# 군청이 군 밖(육지)에 있는 섬 지역은 경계 중심을 쓴다
HALL_SKIP = {"인천 옹진군"}
SUFFIX_KIND = {"역": 4, "리": 3, "가": 2, "동": 2, "읍": 1, "면": 1}
# 읍면동 주민센터·행정복지센터·읍면사무소 이름에서 읍면동 이름을 뽑는다 (경계 자료에 빠진 동을 채움)
CENTER = re.compile(r"^(?:[가-힣]+[시군구]\s+)?([가-힣0-9·.]+?[동읍면가])\s*(?:주민센터|행정복지센터|주민자치센터|사무소|복지센터|청사)")


def km(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, x)))


def region_key(r):
    short = regions.PROVINCE_SHORT.get(r["province"], r["province"])
    return short if r["province"] == "세종특별자치시" else f"{short} {r['name']}"


def hall_names():
    names = set(EXTRA_HALLS.values())
    for r in regions._DATA:
        if r["province"] == "세종특별자치시":
            names.add("세종특별자치시청")
        else:
            names.update({r["name"] + "청", r["province"] + " " + r["name"] + "청", r["province"] + r["name"] + "청"})
    return names


def overpass(body: str) -> list[dict]:
    q = f"[out:json][timeout:300];{AREA}({body});out center tags;"
    last = None
    for url in OVERPASS:
        for _ in range(2):
            try:
                req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": q}).encode(),
                                             headers={"User-Agent": "jebotalk-alert/1.0 (gazetteer build)"})
                with urllib.request.urlopen(req, timeout=400) as r:
                    return json.loads(r.read())["elements"]
            except Exception as e:  # noqa: BLE001 — 공용 서버가 바쁘면 502 가 난다 → 잠시 뒤 다시, 다른 서버로
                last = e
                time.sleep(20)
    raise RuntimeError(f"Overpass 실패: {last}")


def load_raw(raw: Path | None) -> dict[str, list[dict]]:
    out = {}
    jobs = dict(QUERIES)
    jobs["hallexact"] = "".join(f'nwr["name"="{n}"](area.kr);' for n in sorted(hall_names()))
    for k, body in jobs.items():
        f = raw / f"{k}.json" if raw else None
        if f and f.exists():
            out[k] = json.loads(f.read_text(encoding="utf-8"))["elements"]
        else:
            print("Overpass 에서 받는 중:", k, flush=True)
            out[k] = overpass(body)
            if raw:
                raw.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps({"elements": out[k]}, ensure_ascii=False), encoding="utf-8")
    if raw and (raw / "hallmiss.json").exists():     # 이름이 조금 다른 청사(제1청사·복합청사 등)를 따로 받아 둔 것
        out["hallexact"] += json.loads((raw / "hallmiss.json").read_text(encoding="utf-8"))["elements"]
    return out


def pos(e):
    c = e.get("center") or e
    return c.get("lat"), c.get("lon")


def build(raw: Path | None) -> dict:
    src = load_raw(raw)
    # ── 시군구청 ──
    halls_all = []
    for e in src["townhall"] + src["hallexact"]:
        lat, lon = pos(e)
        t = e.get("tags", {})
        if lat is None:
            continue
        for nm in {t.get("name", ""), t.get("name:ko", "")}:
            if nm:
                halls_all.append((nm.replace(" ", ""), lat, lon))
    halls = {}
    for r in regions._DATA:
        key = region_key(r)
        if key in HALL_SKIP:
            continue
        if r["province"] == "세종특별자치시":
            want = {"세종특별자치시청"}
        else:
            want = {r["name"] + "청", r["province"] + r["name"] + "청"}
        if key in EXTRA_HALLS:
            want.add(EXTRA_HALLS[key].replace(" ", ""))
        cands = [(km(r["lat"], r["lon"], la, lo), nm, la, lo) for nm, la, lo in halls_all if nm in want]
        cands = [c for c in cands if c[0] <= 40]
        if cands:
            d, nm, la, lo = min(cands)
            halls[key] = [round(la, 5), round(lo, 5), nm.split(".")[0].replace("제1청사", "").replace("복합청사", "")]
    # ── 지명 ──
    seen = {}
    def add(name, lat, lon):
        if not name or lat is None:
            return
        name = name.replace(" ", "")
        kind = SUFFIX_KIND.get(name[-1])
        if not kind or len(name) < 2:
            return
        key = (name, round(lat, 2), round(lon, 2))       # 같은 이름이 1km 안에 겹치면 하나만
        if key not in seen:
            seen[key] = [name, round(lat, 4), round(lon, 4)]
    for k in ("admin8", "placeq", "village"):
        for e in src[k]:
            t = e.get("tags", {})
            lat, lon = pos(e)
            add(t.get("name:ko") or t.get("name"), lat, lon)
    for e in src["townhall"]:
        m = CENTER.match((e.get("tags", {}).get("name") or "").strip())
        if m:
            lat, lon = pos(e)
            add(m.group(1).replace("·", "").replace(".", ""), lat, lon)
    for e in src["station"]:
        t = e.get("tags", {})
        nm = (t.get("name:ko") or t.get("name") or "").split("(")[0].strip()
        if nm and not nm.endswith("역"):
            nm += "역"
        lat, lon = pos(e)
        add(nm, lat, lon)
    places = sorted(seen.values())
    return {"source": "© OpenStreetMap contributors (ODbL), Overpass API", "built": time.strftime("%Y-%m-%d"),
            "halls": halls, "places": places}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", type=Path, help="Overpass 원본 JSON 을 두는/읽는 폴더")
    ap.add_argument("--out", type=Path, default=ROOT / "app" / "geo_places.json")
    a = ap.parse_args()
    d = build(a.raw)
    a.out.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    kinds = {}
    for n, *_ in d["places"]:
        kinds[n[-1]] = kinds.get(n[-1], 0) + 1
    print(f"시군구청 {len(d['halls'])}곳 / 시군구 {len(regions._DATA)}곳, 지명 {len(d['places'])}개 {kinds} → {a.out} ({a.out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
