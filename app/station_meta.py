"""기상청 관측소의 지역 이름과 산지 여부 (적설·강수·바람 '어디인지' 표시용).

- 주소: app/station_addr.csv (stn,name,address — 기상청 지점정보, 산지 관측소는 주소가 '(산지)'로 시작).
  data/aws_stations.csv 는 git 에 없어 PC 마다 다를 수 있으므로 표시용 주소는 프로그램과 함께 둔다.
- 산지: 주소의 '(산지)' 표시, 또는 표시는 없지만 산 정상·국립공원 안에 있는 관측소(MOUNTAIN_EXTRA).
  산지 관측소는 눈·비·바람이 사람이 사는 곳보다 훨씬 많거나 세므로 '생활권' 값과 따로 본다.
"""
from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

# 지점 높이를 주는 기상청 API허브 지점정보가 응답하지 않아(2026-11-20 504) 이름으로 정해 둔다.
MOUNTAIN_EXTRA = frozenset("설천봉 덕유산 지리산 성삼재 가야산 주왕산 무등산 용문산 치악산 속리산 계룡산 광덕산 팔공산 광양백운산 토함산 원효봉 새별오름".split())


@lru_cache(maxsize=1)
def station_addr() -> dict[int, str]:
    try:
        with open(Path(__file__).parent / "station_addr.csv", encoding="utf-8-sig", newline="") as f:
            return {int(r["stn"]): (r.get("address") or "") for r in csv.DictReader(f)}
    except (OSError, ValueError, KeyError):
        return {}


def short_area(addr: str) -> str:
    """'(산지)제주특별자치도 제주시 오라이동' → '제주시 오라이동' (시도 이름은 빼고 두 단계까지)."""
    parts = (addr or "").replace("(산지)", " ").split()
    if parts and parts[0].endswith(("도", "특별시", "광역시", "특별자치시")):
        parts = parts[1:]
    return " ".join(parts[:2])


def address_of(stn, known: str = "") -> str:
    return (known or station_addr().get(stn) or "").strip()


def is_mountain(name: str, addr: str) -> bool:
    return (addr or "").startswith("(산지)") or (name or "") in MOUNTAIN_EXTRA
