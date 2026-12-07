"""제보의 행정구역 문자열을 시군구 표준 이름과 좌표로 바꾼다.

제보톡이 주는 지역 표기는 "서울특별시 강남구", "서울 강남구", "강남구" 등 형태가 다를 수 있어
시도 약칭과 시군구 이름으로 맞춘다. 좌표는 시군구 경계의 중심점(app/static/regions.json).
"""
import json
import re
from pathlib import Path

_DATA = json.loads((Path(__file__).parent / "static" / "regions.json").read_text(encoding="utf-8"))

PROVINCE_SHORT = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
    "경기도": "경기", "강원도": "강원", "충청북도": "충북", "충청남도": "충남",
    "전라북도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
    "제주특별자치도": "제주",
}
# 이후 바뀐 명칭과 흔한 표기
PROVINCE_ALIASES = {
    "강원특별자치도": "강원도", "전북특별자치도": "전라북도", "전북자치도": "전라북도", "서울시": "서울특별시",
    "부산시": "부산광역시", "대구시": "대구광역시", "인천시": "인천광역시", "광주시": "광주광역시",
    "대전시": "대전광역시", "울산시": "울산광역시", "세종시": "세종특별자치시", "제주도": "제주특별자치도",
}
for full, short in PROVINCE_SHORT.items():
    PROVINCE_ALIASES.setdefault(short, full)

# 통합 시도: 한 이름 아래 여러 옛 시도가 들어 있다. 구 이름은 앞쪽(광주), 시·군 이름은 뒤쪽(전남)에서 찾는다.
MERGED_PROVINCES = {
    "전남광주통합특별시": ["광주광역시", "전라남도"],
    "전남광주특별시": ["광주광역시", "전라남도"],
}

# 2013년 경계 자료(regions.json)에 없는 이후의 명칭. 좌표는 대략적인 중심점이라 경계 자료를 바꿀 때 함께 확인한다.
#  - 인천 남구 → 미추홀구(2018), 2026 개편: 서구 → 서해구·검단구, 중구·동구 → 제물포구·영종구
_EXTRA = [
    {"code": "23030", "name": "미추홀구", "province": "인천광역시", "lat": 37.4636, "lon": 126.6504},
    {"code": "23080", "name": "서해구", "province": "인천광역시", "lat": 37.5330, "lon": 126.6500},
    {"code": "23081", "name": "검단구", "province": "인천광역시", "lat": 37.5950, "lon": 126.7000},
    {"code": "23010", "name": "제물포구", "province": "인천광역시", "lat": 37.4750, "lon": 126.6350},
    {"code": "23011", "name": "영종구", "province": "인천광역시", "lat": 37.4900, "lon": 126.4900},
    # 2023-07 경상북도 군위군 → 대구광역시 편입 (경계 자료에는 경북으로 남아 있어 '대구 군위군' 제보가 좌표 없이 빠졌음). 좌표는 브이월드 2026-11 행정경계의 중심
    {"code": "27720", "name": "군위군", "province": "대구광역시", "lat": 36.17012, "lon": 128.64812},
]
_DATA = _DATA + _EXTRA

_BY_PROV: dict[str, list[dict]] = {}
for r in _DATA:
    _BY_PROV.setdefault(r["province"], []).append(r)


def _province_of(text: str) -> str | None:
    for token in re.split(r"\s+", text.strip()):
        if token in MERGED_PROVINCES:
            return token
        if token in PROVINCE_SHORT:
            return token
        if token in PROVINCE_ALIASES:
            return PROVINCE_ALIASES[token]
    return None


def resolve(region_text: str) -> dict:
    """{"name": "서울 강남구", "province": "서울특별시", "lat":..., "lon":...} 또는 좌표 없는 원문."""
    text = (region_text or "").strip()
    prov = _province_of(text)
    if prov in MERGED_PROVINCES:
        candidates = [r for p in MERGED_PROVINCES[prov] for r in _BY_PROV.get(p, [])]
    else:
        candidates = _BY_PROV.get(prov, _DATA) if prov else _DATA
    tokens = [t for t in re.split(r"\s+", text) if t]
    hits = [r for r in candidates if r["name"] in tokens or any(t.startswith(r["name"]) for t in tokens)]
    best = None
    if hits:
        # 시도를 모르는데 "북구"처럼 여러 시도에 있는 이름이면 추측하지 않고 미해결로 둔다
        if prov or len({h["province"] for h in hits}) == 1:
            best = hits[0]
    elif prov:  # "수원시장안구" 같은 구 단위 → 시 이름으로 재시도 (시도를 아는 경우에만, 앞 두 글자 이상)
        for r in candidates:
            if len(r["name"]) >= 3 and r["name"][:-1] in text:
                best = r
                break
    if best is None and prov == "세종특별자치시":
        best = next((r for r in _DATA if r["province"] == prov), None)
    if best:
        short = PROVINCE_SHORT.get(best["province"], best["province"])
        name = short if best["province"] == "세종특별자치시" else f"{short} {best['name']}"
        return {"name": name, "province": best["province"], "lat": best["lat"], "lon": best["lon"]}
    return {"name": text or "지역 미상", "province": prov or "", "lat": None, "lon": None}


def mentioned(text: str) -> list[dict]:
    """글에 적힌 시군구 (resolve 결과 목록, 적힌 순서). '홍천군두촌면' 처럼 붙여 써도 찾는다.
    '북구'·'고성군'처럼 여러 시도에 있는 이름은 바로 앞에 시도가 적혔을 때만 (모르면 추측하지 않는다)."""
    by_name: dict[str, list[dict]] = {}
    for r in _DATA:
        by_name.setdefault(r["name"], []).append(r)
    tokens = [t for t in re.split(r"[\s()\[\],·/]+", text or "") if t]
    out, seen = [], set()
    for i, t in enumerate(tokens):
        for name, rows in by_name.items():
            if len(name) < 3 or not t.startswith(name):
                continue
            if len(rows) > 1:
                prov = _province_of(tokens[i - 1]) if i else None
                rows = [r for r in rows if prov and (r["province"] == prov or prov in MERGED_PROVINCES and r["province"] in MERGED_PROVINCES[prov])]
                if len(rows) != 1:
                    continue
            r = rows[0]
            short = PROVINCE_SHORT.get(r["province"], r["province"])
            full = short if r["province"] == "세종특별자치시" else f"{short} {r['name']}"
            if full not in seen:
                seen.add(full)
                out.append({"name": full, "province": r["province"], "lat": r["lat"], "lon": r["lon"]})
    return out


def points() -> list[tuple[str, float, float]]:
    """(지역 이름, 위도, 경도) 목록. 레이더·강수를 시군구 중심점에서 읽는 데 쓴다. 이름은 resolve() 가 돌려주는 것과 같다."""
    out = []
    for r in _DATA:
        short = PROVINCE_SHORT.get(r["province"], r["province"])
        out.append((short if r["province"] == "세종특별자치시" else f"{short} {r['name']}", r["lat"], r["lon"]))
    return out


def all_names() -> list[str]:
    names = []
    for r in _DATA:
        short = PROVINCE_SHORT.get(r["province"], r["province"])
        names.append(short if r["province"] == "세종특별자치시" else f"{short} {r['name']}")
    return sorted(set(names))
