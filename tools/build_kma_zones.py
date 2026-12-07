"""기상청 특보구역코드 안내(xlsx) → app/kma_zones.json
기상청이 구역을 바꾸면(예: 시 신설·분할) 새 xlsx 를 받아 다시 실행한다.

    python tools/build_kma_zones.py "C:/.../기상청21_기상특보 조회서비스_오픈API활용가이드_특보구역코드안내(260601).xlsx"

결과: {"L1012000": ["경기도", "성남시"], "L1100100": ["서울특별시", null], ...}
  [시도, 시·군 이름] — 시·군을 알 수 있으면 그 시·군에만 특보를 적용하고, null 이면 시도 전체로 본다
  (서울동남권·광주서부·인천영종처럼 구 여러 개를 묶은 권역).
"""
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
OUT = Path(__file__).resolve().parent.parent / "app" / "kma_zones.json"
# 기상청 시도 이름 → 이 프로그램(regions.py)의 시도 이름
PROVINCE = {"전북자치도": "전라북도", "제주도": "제주특별자치도"}
# 전국 바로 아래에 있지만 시도가 아닌 섬 구역 → (시도, 시·군)
ISLANDS = {"울릉도.독도": ("경상북도", "울릉군"), "흑산도.홍도": ("전라남도", "신안군")}


def read_sheet(path: Path, index: int) -> list[list[str]]:
    z = zipfile.ZipFile(path)
    ss = ["".join(t.text or "" for t in si.iter("{%s}t" % NS["m"]))
          for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)]
    rows = []
    for row in ET.fromstring(z.read(f"xl/worksheets/sheet{index}.xml")).iter("{%s}row" % NS["m"]):
        cells = {}
        for c in row.findall("m:c", NS):
            col = re.match(r"[A-Z]+", c.get("r")).group()
            v = c.find("m:v", NS)
            cells[col] = "" if v is None else (ss[int(v.text)] if c.get("t") == "s" else v.text)
        rows.append([cells.get(k, "") for k in "ABCDEFG"])
    return rows


def is_city(name: str, province: str) -> bool:
    """'광명시', '연천군'처럼 시·군인가 ('광주광역시'·'서울동남권' 같은 시도 이름이나 권역은 아님)."""
    return bool(re.search(r"[시군]$", name)) and not re.search(r"광역시|특별시|특별자치시|특별자치도", name) and name != province


def build(xlsx: Path) -> dict:
    rows = [r for r in read_sheet(xlsx, 2)[1:] if r[0].startswith("L")]  # S로 시작하는 구역은 바다
    by = {r[0]: {"id": r[0], "up": r[4], "name": r[6] or r[5]} for r in rows}
    out = {}
    for zid, z in by.items():
        if zid == "L1000000":
            continue
        chain = [z]
        while chain[-1]["up"] in by and chain[-1]["up"] != "L1000000" and len(chain) < 6:
            chain.append(by[chain[-1]["up"]])
        top = chain[-1]  # 전국 바로 아래
        if top["name"] in ISLANDS:
            out[zid] = list(ISLANDS[top["name"]])
            continue
        if top["up"] != "L1000000" or top["name"] == "서해5도":
            continue
        province = PROVINCE.get(top["name"], top["name"])
        city = None
        if len(chain) >= 2 and is_city(chain[-2]["name"], province):
            city = chain[-2]["name"]
        out[zid] = [province, city]
    return out


if __name__ == "__main__":
    zones = build(Path(sys.argv[1]))
    OUT.write_text(json.dumps(zones, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"구역 {len(zones)}개 저장 → {OUT}  (시·군 단위 {sum(1 for v in zones.values() if v[1])}, 시도 전체 {sum(1 for v in zones.values() if not v[1])})")
