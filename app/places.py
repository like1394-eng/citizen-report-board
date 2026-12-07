"""제보 위치의 기준점: 시군구청 위치, 그리고 제보에서 읽은 장소(읍·면·동·리·역 이름)가 있으면 그 지명 위치.

제보톡은 시군구까지만 알려 주므로, 도로 CCTV 를 '근처'로 고를 때 쓸 기준점을 정한다.
  1) 제보 장소 글에 지명이 있으면 그곳 (역 > 리 > 동·가 > 읍·면 순으로 구체적인 것, 같은 이름이 여럿이면 그 시군구청에 가장 가까운 것, 30km 안)
  2) 없으면 시군구청 (시청·군청·구청)
  3) 그것도 없으면 시군구 경계 중심점 (app/static/regions.json)
지명 사전: app/geo_places.json (tools/build_places.py 로 만든다. 자료 © OpenStreetMap contributors, ODbL)
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

from . import regions

PATH = Path(__file__).parent / "geo_places.json"
KIND = {"역": 4, "리": 3, "가": 2, "동": 2, "읍": 1, "면": 1}
KIND_WORD = {4: "역", 3: "마을(리)", 2: "동", 1: "읍·면"}
# 지명이 아닌 말 (위치를 좁히지 못함)
_GENERIC = set("도로 도로변 농로 골목 거리 사거리 삼거리 교차로 다리 주변 인근 일대 근처 앞 뒤 옆 부근 주택 주택가 마당 아파트 단지 "
               "야산 산 하천 현장 마을 동네 시내 읍내 지역 방향 쪽 입구 출구 일부 전체 곳곳 중심".split())
# 집 안·사물을 가리키는 말: AI 가 장소를 '아파트 거실 통창문'처럼 적어도 지명이 아니다 — 브이월드로 찾지 않고 '못 찾음'으로도 알리지 않는다
# (2026-11-30 네이버 지도가 '부산 강서구 거실 통창문'으로 검색됨). 상황판 index.html 의 NMAP_GENERIC 에도 같은 목록
_INDOOR = set("우리집 집앞 집안 실내 실외 안방 큰방 작은방 침실 거실 주방 부엌 화장실 욕실 베란다 발코니 다용도실 현관 현관문 중문 "
              "창문 창가 창밖 통창 통창문 유리 유리창 방충망 샷시 새시 섀시 대문 방문 천장 천정 외벽 벽면 바닥 지붕 옥상 계단 복도 "
              "엘리베이터 승강기 지하실 창고 차량 차안 자동차 사무실 교실 회사 직장 학교 내부 외부 바깥 하늘 공중 나무 나뭇가지 가로수 "
              "전봇대 전신주 전선 간판 화분 실외기".split())
_GENERIC |= _INDOOR
MAX_KM = 30

# ── 제보에 적힌 주소 (도로명 '중앙로 1275' · '중앙로1275번길 38', 지번 '장항동 123-4' · '역내리 산12') ──
# 숫자 뒤가 단위(대·명·중·층·호…)면 주소가 아니다 ('고속도로 10중 추돌', '101동 1203호', '거리 300m')
_ROAD = re.compile(r"([가-힣][가-힣0-9]*(?:대로|로|길))\s?(\d+(?:번길|길))?\s?(\d+(?:-\d+)?)")
_LOT = re.compile(r"([가-힣][가-힣0-9]*(?:동|리|가))\s?(산\s?)?(\d+(?:-\d+)?)")
_UNIT = re.compile(r"^\s?(?:단지|동|호|층|명|대|건|차|중|km|m|분|시간|시|미터|킬로|개|곳|세|살|년|월|일|원|%|번째|회|톤|cm|mm|도|℃)")
_NOT_ROAD = set("도로 고속도로 국도 지방도 농로 차로 대로 경로 선로 통로 수로 배수로 하수로 교차로 진입로 산책로 등산로 활주로 길 골목길 산길 큰길 샛길 뒷길 옆길 둘레길".split())
_NOT_LOT = set("이동 출동 작동 운동 활동 행동 진동 소동 변동 가동 연동 거동 감동 충동 파동 노동 자동 수동 전동 "
               "거리 자리 처리 관리 수리 정리 머리 소리 우리 다리 유리 무리 요리 마무리 추가 증가 평가 정가 휴가 부가 단가 시가".split())
# 시군구·구 이름 ('일산동구', '분당구') — 장소 검색어가 아니라 지역을 좁히는 말
_DISTRICT = re.compile(r"^[가-힣]{1,5}(?:구|시|군)$")


def _unit_after(text: str, end: int) -> bool:
    return bool(_UNIT.match(text[end:]))


def district_in(place: str) -> str:
    """'고양시 일산동구 …' 의 '일산동구' (시 아래 구). 없으면 ''."""
    m = re.search(r"(?:^|\s)([가-힣]{1,4}구)(?=\s|$|[,(])", place or "")
    return m.group(1) if m else ""


def address_in(place: str) -> dict | None:
    """장소 글에서 도로명·지번 주소를 찾는다. {"kind": road|parcel, "text": '중앙로 1275'} 또는 None."""
    t = place or ""
    for m in _ROAD.finditer(t):
        road, bungil, num = m.group(1), m.group(2), m.group(3)
        if road in _NOT_ROAD or road.endswith(("고속도로", "국도")) or _unit_after(t, m.end()):
            continue
        return {"kind": "road", "text": f"{road}{bungil or ''} {num}"}
    for m in _LOT.finditer(t):
        dong, san, num = m.group(1), m.group(2), m.group(3)
        if dong in _NOT_LOT or _unit_after(t, m.end()):
            continue
        rest = t[m.end():]
        if not (rest.lstrip().startswith("번지") or "-" in num or san or _is_admin_place(dong)):
            continue
        return {"kind": "parcel", "text": f"{dong} {'산' if san else ''}{num}"}
    return None


def _is_admin_place(name: str) -> bool:
    _, by_name, by_stem = _data()
    return name in by_name


def specificity(place: str) -> int:
    """장소 글이 얼마나 구체적인지 (사건 카드에 여러 제보의 장소 중 무엇을 쓸지): 주소 3 > 건물·시설·동리 이름 2 > 그 밖 1 > 없음 0"""
    if not place:
        return 0
    if address_in(place):
        return 3
    if any(t for t in _tokens("", place) if not _DISTRICT.match(t) and re.search(r"[가-힣A-Za-z]", t) and not t.isdigit()):
        return 2
    return 1


def km(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, x)))


@lru_cache(maxsize=1)
def _data():
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {"halls": {}, "places": []}
    by_name: dict[str, list] = {}
    by_stem: dict[str, list] = {}
    places = list(d.get("places", []))
    try:       # 브이월드 최신 행정경계(법정동 5천여 곳): '모현동1가' 로 들어 있어도 '모현동' 으로 찾을 수 있게 같이 올린다
        for e in json.loads((Path(__file__).parent / "geo_admin.json").read_text(encoding="utf-8")).get("emd", []):
            nm = e["name"]
            places.append([nm, e["lat"], e["lon"]])
            m = re.match(r"^(.+?동)\d*가$", nm)
            if m:
                places.append([m.group(1), e["lat"], e["lon"]])
    except (OSError, ValueError, KeyError):
        pass
    for name, lat, lon in places:
        by_name.setdefault(name, []).append((lat, lon))
        if name[-1] in "읍면동리":                   # '배방' → 배방읍, '함덕' → 함덕리 처럼 끝말 없이 쓴 경우
            by_stem.setdefault(name[:-1], []).append((name, lat, lon))
        m = re.match(r"^(.+?)\d+동$", name)          # '복대동' 이라고 쓰면 복대1동·복대2동 중 가까운 곳
        if m:
            by_name.setdefault(m.group(1) + "동", []).append((lat, lon))
            by_stem.setdefault(m.group(1), []).append((name, lat, lon))
    return d.get("halls", {}), by_name, by_stem


@lru_cache(maxsize=1)
def _sgg_bbox() -> dict:
    """시군구 → 경계 범위 [최소경도, 최소위도, 최대경도, 최대위도] (app/geo_admin.json, 시 아래 구들은 합침). 땅이 넓은 군(평창군 등)은
    군청에서 40km 넘게 떨어진 면도 그 군 안이므로, '군청에서 30km 안' 대신 이 범위를 함께 쓴다."""
    out: dict = {}
    try:
        for s in json.loads((Path(__file__).parent / "geo_admin.json").read_text(encoding="utf-8")).get("sgg", []):
            parts = s["full"].split()
            if len(parts) < 2:
                continue
            prov, bb = regions._province_of(parts[0]), s["bbox"]
            k = (prov, parts[1])
            old = out.get(k)
            out[k] = bb if not old else [min(old[0], bb[0]), min(old[1], bb[1]), max(old[2], bb[2]), max(old[3], bb[3])]
    except (OSError, ValueError, KeyError):
        pass
    return out


def _bbox_of(loc: dict):
    k = (loc.get("province"), (loc.get("name") or "").split(" ", 1)[-1])
    return _sgg_bbox().get(k)


# ── 좌표 → 시군구: 같은 지명이 여러 곳에 있어 '이름이 같다'만으로는 같은 곳인지 알 수 없다 (CCTV '이름 일치' 확인용) ──
def _sgg_key(full: str):
    """'경기도 안산시 단원구 고잔동' → ('경기도', '안산시'), '세종특별자치시 조치원읍' → ('세종특별자치시', None)"""
    parts = full.split()
    return (regions._province_of(parts[0]), parts[1] if len(parts) >= 3 else None) if parts else None


@lru_cache(maxsize=1)
def _emd_cells() -> dict:
    """읍면동 5천여 곳의 경계 범위(app/geo_admin.json emd)를 0.1도 칸에 나눠 둔다"""
    cells: dict = {}
    try:
        for e in json.loads((Path(__file__).parent / "geo_admin.json").read_text(encoding="utf-8")).get("emd", []):
            b, key = e["bbox"], _sgg_key(e["full"])
            for gx in range(int(b[0] * 10), int(b[2] * 10) + 1):
                for gy in range(int(b[1] * 10), int(b[3] * 10) + 1):
                    cells.setdefault((gx, gy), []).append((b, e["lat"], e["lon"], key))
    except (OSError, ValueError, KeyError):
        pass
    return cells


def sgg_at(lat: float, lon: float):
    """좌표가 들어 있는 시군구 키 (시도, 시군구 첫 낱말). 경계 범위가 겹치면 중심이 가까운 읍면동 쪽. 모르면 None (바다 위 등)"""
    m = 0.002
    inside = [(km(lat, lon, la, lo), key) for b, la, lo, key in _emd_cells().get((int(lon * 10), int(lat * 10)), [])
              if b[0] - m <= lon <= b[2] + m and b[1] - m <= lat <= b[3] + m]
    return min(inside)[1] if inside else None


def area_check(region: str):
    """사건 시군구 안인지 묻는 함수 (위도, 경도) → True / False / None(모름). 지역을 모르면 None"""
    loc = regions.resolve(region or "")
    if not loc.get("province"):
        return None
    name = loc.get("name") or ""
    key = (loc["province"], name.split(" ", 1)[1] if " " in name else None)

    def check(la: float, lo: float):
        k = sgg_at(la, lo)
        return None if k is None else k == key
    return check


def hall(region: str) -> dict | None:
    """시군구청 위치 {"lat","lon","label"} (없으면 None)."""
    h = _data()[0].get(region)
    return {"lat": h[0], "lon": h[1], "label": h[2]} if h else None


def _tokens(region: str, place: str) -> list[str]:
    out = []
    for t in re.split(r"[\s()\[\],·/]+", place or ""):
        t = t.strip()
        if len(t) < 2 or t in (region or "") or t in _GENERIC or t in out:
            continue
        out.append(t)
    return out


def _with(base: dict, found: dict) -> dict:
    """찾은 지점에 어느 시군구 기준인지(region)와 글의 지역으로 옮겼는지(moved)를 이어 붙인다."""
    found.update(region=base["region"], moved=base["moved"], reported=base["reported"])
    if base["moved"]:
        found["detail"] += f" · 글에 적힌 지역({base['region']}) 기준, 제보를 올린 곳은 {base['reported']}"
    return found


def basis(region: str, place: str = "", vw=None) -> dict | None:
    """기준점 {"lat","lon","label","kind": place|hall|center, "detail"}. 지역 위치를 모르면 None.
    src: address(제보에 적힌 주소) / search(브이월드로 찾은 건물·시설 이름) — 이 둘만 건물 하나를 가리킨다 (건물 정보 조회, app/building.py)"""
    loc = regions.resolve(region)
    reported = loc["name"]
    # 제보를 올린 곳과 글 속 사건 지역이 다를 수 있다 (평창에서 올렸는데 '홍천군 두촌면 두촌교' 사고). 글에 다른 시군구가 적혔고
    # 제보 지역 이름은 글에 없으면, 글의 지역을 기준으로 삼는다
    moved = False
    if place and loc.get("lat") is not None and loc["name"].split(" ", 1)[-1] not in place:
        other = next((m for m in regions.mentioned(place) if m["name"] != loc["name"]), None)
        if other:
            loc, moved = other, True
    base = hall(loc["name"]) if loc.get("lat") is not None else None
    if base:
        base = {**base, "kind": "hall", "detail": "시군구청"}
    elif loc.get("lat") is not None:
        base = {"lat": loc["lat"], "lon": loc["lon"], "label": f"{loc['name']} 중심", "kind": "center", "detail": "시군구 경계 중심"}
    else:
        return None
    base["region"], base["moved"], base["reported"] = loc["name"], moved, reported
    bb = _bbox_of(loc)
    inside = (lambda la, lo: bb[1] - 0.01 <= la <= bb[3] + 0.01 and bb[0] - 0.01 <= lo <= bb[2] + 0.01) if bb else (lambda la, lo: False)
    reach = MAX_KM if not bb else min(80.0, max(MAX_KM, max(km(base["lat"], base["lon"], y, x) for y in (bb[1], bb[3]) for x in (bb[0], bb[2]))))
    if moved:
        base["detail"] += f" · 제보를 올린 곳({reported})이 아니라 글에 적힌 지역 기준"
    sgg = loc["name"].split(" ", 1)[-1]
    gu = district_in(place)
    area = f"{loc['province']} {sgg}" + (f" {gu}" if gu and gu not in sgg else "")
    addr = address_in(place)
    if addr and vw is not None:                 # 주소가 적혀 있으면 그 주소가 가장 정확하다
        hit = vw.address(f"{area} {addr['text']}", addr["kind"], base["lat"], base["lon"], radius_km=reach)
        if hit:
            return _with(base, {"lat": hit["lat"], "lon": hit["lon"], "label": addr["text"], "kind": "place", "detail": "제보에 적힌 주소",
                                "address": f"{area} {addr['text']}", "src": "address"})
    _, by_name, by_stem = _data()
    best = None
    miss = []                                   # 사전에 없는 낱말 (시설·건물·도로명) — 브이월드로 찾는다
    addr_words = set(addr["text"].split()) if addr else set()
    for t in _tokens(loc["name"], place):
        if _DISTRICT.match(t) or t in addr_words or not re.search(r"[가-힣A-Za-z]", t):
            continue                            # '일산동구'는 지역을 좁히는 말, 숫자만은 검색어가 아님
        cands = [(t, la, lo) for la, lo in by_name.get(t, [])]
        if not cands and t[-1] not in "역리가동읍면":
            cands = by_stem.get(t, [])
        near = [(km(base["lat"], base["lon"], la, lo), name, la, lo) for name, la, lo in cands]
        near = [n for n in near if n[0] <= MAX_KM or inside(n[2], n[3])]
        if not near:
            miss.append(t)
            continue
        d, name, la, lo = min(near)
        rank = KIND.get(name[-1], 0)
        if best is None or rank >= best[0]:
            best = (rank, name, la, lo)
    if best and best[0] >= 3:                   # 역·마을(리)은 사전이 더 믿을 만하다
        rank, name, la, lo = best
        return _with(base, {"lat": la, "lon": lo, "label": name, "kind": "place", "detail": f"제보 장소의 {KIND_WORD.get(rank, '지명')}"})
    if vw is not None and miss:                 # 건물·아파트·시설 이름 ('디아뜨크리스탈', '흰돌마을3단지')
        hit = vw.locate(area, base["lat"], base["lon"], miss, radius_km=reach)
        if hit:
            det = "제보 장소 (브이월드 검색" + (f", {hit['address']}" if hit.get("address") else "") + ")"
            if (hit.get("same_name") or 1) > 1:
                det += f" · 같은 이름이 이 지역에 {hit['same_name']}곳 있어 그중 하나"
            return _with(base, {"lat": hit["lat"], "lon": hit["lon"], "label": hit["label"], "kind": "place", "detail": det, "src": "search",
                                "same_name": hit.get("same_name") or 1})
    if best:
        rank, name, la, lo = best
        return _with(base, {"lat": la, "lon": lo, "label": name, "kind": "place", "detail": f"제보 장소의 {KIND_WORD.get(rank, '지명')}"})
    wanted = ([addr["text"]] if addr else []) + [t for t in miss if t not in _GENERIC]
    if wanted:                                  # 장소가 적혀 있는데 위치를 못 찾았으면 그렇다고 알린다 (조용히 시청으로 가지 않게)
        busy = vw is not None and getattr(vw, "last_error", "")
        base["detail"] += f" · '{wanted[0]}' 위치를 " + ("찾는 중 브이월드가 응답하지 않아(다음에 다시 찾음)" if busy else "찾지 못해") + " 시군구청 기준"
        base["missed"] = wanted[0]
    return base


# ── 사건 지역: 제보를 올린 곳(제보톡 위치)과 사건이 일어난 곳은 다를 수 있다 ──
# 예) 평창에서 '홍천군 두촌면 역내리 두촌교 10중 추돌' 안내문을 올림 → 사건 지역은 홍천군.
# 판독 직후(service.process) 이 결과로 제보의 지역을 바꾸고, 올린 곳은 reported_region 에 남긴다.
_TAG = re.compile(r"\[([가-힣]{2,6}[시군구])\]")                  # 안내문 끝의 '[홍천군]' 같은 기관 표시
_ADMIN_NEXT = re.compile(r"^[가-힣0-9]{1,8}(읍|면|동|리|가)$")    # '홍천군 두촌면' 처럼 시군구 바로 뒤에 읍면동이 오는 경우

# ── 동·읍·면 이름 → 시군구: 같은 이름이 여러 시군구에 있다 (전국 법정동 이름 중 590개, 고잔동 = 인천 남동구·경기 안산시 단원구) ──
# 2026-11-26 인천 남동공단 화재: 남동구에서 올린 '고잔동257-38 이라고하네요' 글을 AI 가 안산으로 짐작해 옮겼고, 연수구에서
# '고잔동 쪽에 불났나봐요'라고 올린 2건은 연수구에 남아 한 화재가 사건 카드 3장이 됐다.
# → 글에 적힌 동 이름이 실제로 어느 시군구에 있는지 확인해서 정한다:
#    글에 그 동이 있는 시군구 이름까지 적혔으면 그곳 / 제보 지역에 그 동이 있으면 그대로 / 없으면 가까운 곳(멀리서 연기를 본 제보)
NEAR_KM = 12     # 서버 DB 11월 재난 관련 6,136건으로 확인: 맞게 옮긴 것은 모두 10km 안, 19km(김해 '칠산동' → 부산 동래구)는 틀림
_WORD = re.compile(r"[가-힣]+")
_LOT_AFTER = re.compile(r"^\s?(?:산\s?)?\d+(?:-\d+|\s?번지)")


@lru_cache(maxsize=1)
def _dong_index() -> dict:
    """읍면동 이름 → [(시군구 이름(regions 기준), 구 이름(없으면 ''), 위도, 경도)]. 자료: 브이월드 법정동 (app/geo_admin.json)."""
    out: dict[str, list] = {}
    try:
        emd = json.loads((Path(__file__).parent / "geo_admin.json").read_text(encoding="utf-8")).get("emd", [])
    except (OSError, ValueError):
        return out
    for e in emd:
        parts = (e.get("full") or "").split()
        if len(parts) < 2:
            continue
        r = regions.resolve(" ".join(parts[:-1]))
        if r.get("lat") is None:
            continue
        row = (r["name"], parts[-2] if len(parts) >= 4 and parts[-2].endswith("구") else "", e["lat"], e["lon"])
        names = {e["name"]}
        m = re.match(r"^(.+?동)\d*가$", e["name"])                    # '모현동1가' 는 '모현동' 으로도
        if m:
            names.add(m.group(1))
        for nm in names:
            if nm[-1] in "동읍면" and row not in out.setdefault(nm, []):
                out[nm].append(row)
    return out


def dongs_in(text: str) -> list[str]:
    """글에 적힌 읍·면·동 이름 (법정동 사전에 있는 것, 적힌 순서). '고잔동257-38'·'고잔동쪽에' 처럼 붙여 써도 찾는다.
    두 글자 이름('이동'·'중동'·'남면')은 보통 낱말과 헷갈리므로 '중동 257-38' 처럼 바로 뒤에 지번이 올 때만 동 이름으로 본다."""
    idx, out, t = _dong_index(), [], text or ""
    for m in _WORD.finditer(t):
        w = m.group(0)
        for end in range(len(w), 1, -1):
            nm = w[:end]
            if nm[-1] not in "동읍면" or nm not in idx:
                continue
            if len(nm) < 3 and not (end == len(w) and _LOT_AFTER.match(t[m.end():])):
                continue
            if w[end:end + 1] in ("구", "시", "군") and w[:end + 1] in _sgg_words():
                continue                                              # '일산동구'는 구 이름이지 '일산동'(울산 동구)이 아니다
            if nm not in out:
                out.append(nm)
            break
    return out


def _blank_dongs(s: str) -> str:
    """동 이름을 지운 글 — '신안동' 속 '안동', '성산동' 속 '성산', '연수동' 속 '연수'를 시군구 이름으로 읽지 않게."""
    for d in dongs_in(s):
        s = s.replace(d, " ")
    return s


def _names_of(region: str, gu: str = "") -> list[str]:
    """글에서 이 시군구를 가리키는 말: '남동구'·'남동', '안산시'·'안산', 구가 있으면 '단원구'·'단원'."""
    out = []
    for n in (region.split(" ", 1)[-1], gu):
        if n:
            out.append(n)
            if len(n) >= 3:
                out.append(n[:-1])
    return out


@lru_cache(maxsize=1)
def _sgg_words() -> frozenset:
    """시군구·구 이름과 줄인 이름 전부 ('연수구'·'연수', '안산시'·'안산', '단원구'·'단원')."""
    out = set()
    for name, _, _ in regions.points():
        out.update(_names_of(name))
    for rows in _dong_index().values():
        for reg, gu, _, _ in rows:
            if gu:
                out.update(_names_of(reg, gu))
    return frozenset(out)


def _by_dong(loc: dict, place: str, text: str, here_said: bool) -> dict:
    """글의 동 이름으로 본 사건 지역 {"verdict": "stay"(제보 지역 그대로) | "move" | ""(모름), "hit": 옮길 곳}."""
    out = {"verdict": "", "hit": None}
    names = list(dict.fromkeys(dongs_in(place) + dongs_in(text)))
    if not names:
        return out
    here = loc["name"]
    ref = hall(here) or loc
    cands: dict[str, tuple] = {}                                          # 그 동이 있는 시군구 → (제보 지역에서 거리, 동, 구)
    for d in names:
        for reg, gu, la, lo in _dong_index()[d]:
            dist = km(ref["lat"], ref["lon"], la, lo)
            if reg not in cands or dist < cands[reg][0]:
                cands[reg] = (dist, d, gu)
    said = _blank_dongs(text or place)   # 시군구 이름이 '적혔는지'는 제보자가 쓴 글로 본다 (AI 가 장소 앞에 붙인 시군구는 틀릴 수 있다)
    written = [reg for reg, (_, _, gu) in cands.items() if any(n in said for n in _names_of(reg, gu))]
    if here in written or (not written and here in cands):
        out["verdict"] = "stay"
        return out
    if here_said:                   # 글에 제보 지역 이름도 나오면 두 지역 이야기일 수 있어 옮기지 않는다
        return out
    if len(written) == 1:
        pick = written[0]
    else:
        ranked = sorted(written or cands, key=lambda reg: cands[reg][0])
        d1 = cands[ranked[0]][0]
        if d1 > NEAR_KM or (len(ranked) > 1 and cands[ranked[1]][0] < max(2 * d1, d1 + 5)):
            return out              # 멀거나, 비슷한 거리에 같은 이름이 또 있으면 추측하지 않는다
        pick = ranked[0]
    r = regions.resolve(pick)
    if r.get("lat") is None or r["name"] == here:
        return out
    out.update(verdict="move", hit={"name": r["name"], "province": r["province"], "lat": r["lat"], "lon": r["lon"],
                                    "why": f"글 속 동 이름 '{cands[pick][1]}'" + ("" if written else f" (가장 가까운 곳 {cands[pick][0]:.0f}km)")})
    return out


def fix_region_words(analysis: dict, region: str) -> bool:
    """AI 가 장소·요약에서 동 이름 앞에 잘못 붙인 시군구를 사건 지역으로 고친다 ('연수구 고잔동'·'안산 고잔동' → '남동구 고잔동').
    그 동이 사건 지역(region)에 있고, 앞에 붙은 말이 다른 시군구 이름일 때만. 고쳤으면 True (처음 글은 place_ai·summary_ai 에 남긴다)."""
    idx, changed = _dong_index(), False
    for key in ("place", "summary"):
        s = analysis.get(key) or ""
        new = s
        for d in dongs_in(s):
            rows = [row for row in idx.get(d, []) if row[0] == region]
            if not rows:
                continue
            mine = {n for row in rows for n in _names_of(region, row[1])}
            right = rows[0][1] or region.split(" ", 1)[-1]

            def sub(m, d=d, mine=mine, right=right):
                w = m.group(1)
                return m.group(0) if w in mine or w not in _sgg_words() else f"{right}{m.group(2)}{d}"
            new = re.sub(rf"([가-힣]{{2,5}})(\s?){re.escape(d)}", sub, new)
        if new != s:
            analysis.setdefault(f"{key}_ai", s)
            analysis[key] = new
            changed = True
    return changed


def event_region(reported: str, analysis: dict | None, text: str = "") -> dict | None:
    """사건이 다른 시군구에서 일어났으면 그 시군구 {"name","province","lat","lon","why"}, 아니면 None.
    1) AI 가 적은 사건 지역(event_region) — 단, 그 지역 이름이 글에 없고 글의 동 이름이 제보 지역에 있으면 따르지 않는다
    2) 글·장소의 동 이름 (위 _by_dong) → 3) AI 가 읽은 장소(place)에 적힌 시군구 → 4) 글의 '[홍천군]' 표시나 '홍천군 두촌면' 같은 주소꼴.
    제보 지역 이름이 장소·글에도 있으면 그대로 둔다 (그 지역 이야기일 가능성이 크다). 여러 시도에 있는 이름은 추측하지 않는다."""
    loc = regions.resolve(reported)
    if loc.get("lat") is None:
        return None
    here = loc["name"].split(" ", 1)[-1]
    stem = here[:-1] if len(here) >= 3 else here                      # '남양주시' → '남양주' ('남양주도' 처럼 줄여 써도 같은 지역)
    says_here = lambda s: bool(s) and (here in s or (len(stem) >= 2 and stem in s))
    a = analysis or {}
    place = a.get("place") or ""
    bd = _by_dong(loc, place, text or "", says_here(_blank_dongs(text or "")))

    def ok(m, why):
        if m and m.get("lat") is not None and m["name"] != loc["name"]:
            return {**m, "why": why}
        return None

    ai = (a.get("event_region") or "").strip()
    if ai and not says_here(ai):
        r = regions.resolve(ai)
        tgt = ok({"name": r["name"], "province": r["province"], "lat": r["lat"], "lon": r["lon"]}, "AI 판독") if r.get("lat") is not None else None
        tgt = tgt or ok(next(iter(regions.mentioned(ai)), None), "AI 판독")
        if tgt:
            if any(n in _blank_dongs(text or place) for n in _names_of(tgt["name"])):
                return tgt                                            # 글에 그 지역 이름이 적혀 있다
            if bd["verdict"] == "stay":
                return None                                           # 제보 지역에도 같은 이름의 동이 있다 (AI 의 짐작)
            return bd["hit"] or tgt
    if bd["verdict"] == "move":
        return bd["hit"]
    if bd["verdict"] == "stay":
        return None
    if place and not says_here(place) and not says_here(text):       # 글에 제보 지역도 나오면 두 지역 이야기일 수 있어 그대로
        hit = ok(next(iter(regions.mentioned(place)), None), "글 속 장소")
        if hit:
            return hit
    text = text or ""
    if text and not says_here(text):
        tags = [m for t in _TAG.findall(text) for m in regions.mentioned(t)]
        hit = ok(tags[0] if len({m["name"] for m in tags}) == 1 else None, "글의 기관 표시")
        if hit:
            return hit
        toks = [t for t in re.split(r"[\s()\[\],·/]+", text) if t]
        addr = []
        for i, t in enumerate(toks[:-1]):
            if _ADMIN_NEXT.match(toks[i + 1]):
                addr += regions.mentioned(" ".join(toks[max(0, i - 1):i + 1]))
        names = {m["name"] for m in addr}
        hit = ok(addr[0] if len(names) == 1 else None, "글 속 주소")
        if hit:
            return hit
    return None
