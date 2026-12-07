"""기상청 '관측지점정보' CSV(META_관측지점정보_*.csv, 한글 CP949) → AWS 관측소 위치 목록(stn, lat, lon, name).

파일 한 줄은 '지점의 한 시기' 기록이다. 같은 지점이 여러 줄(이전·이동·장비 변경)이고, 북한·해외 지점도 섞여 있어서
  1) 종료일이 비어 있는(현재 운영) 줄만 쓰고
  2) 한 지점에 그런 줄이 여럿이면 시작일이 가장 늦은 줄의 위경도를 쓰고
  3) 남한 범위(위도 31.5~39.0, 경도 123.5~132.5) 밖은 뺀다.
기존 문서에서 위경도를 확인한 33곳과 비교해 모두 1km 안에서 일치했다 (2026-10-20 확인).
"""
import csv
import io
import math

SOUTH = (31.5, 39.0, 123.5, 132.5)   # 남한 범위: 위도 최소·최대, 경도 최소·최대


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp949", "replace")


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def merge(*results: list[dict]) -> list[dict]:
    """여러 파일의 변환 결과를 합친다. 위치(위도·경도·이름)는 먼저 준 파일이 우선이고, 주소는 비어 있으면 뒤 파일에서 채운다."""
    merged: dict[int, dict] = {}
    for res in results:
        for s in res:
            m = merged.setdefault(s["stn"], dict(s))
            if not m.get("address") and s.get("address"):
                m["address"] = s["address"]
    return [merged[k] for k in sorted(merged)]


def build(raw: bytes, only_ids=None) -> tuple[list[dict], dict]:
    """CSV 바이트 → ([{stn, lat, lon, name, address}...], 집계). only_ids 를 주면 그 지점번호만 남긴다."""
    rows = [r for r in csv.reader(io.StringIO(decode(raw))) if r and any(c.strip() for c in r)]
    if not rows:
        raise ValueError("관측지점정보 파일이 비어 있습니다")
    hdr = [h.strip() for h in rows[0]]
    need = ["지점", "시작일", "종료일", "지점명", "위도", "경도"]
    miss = [h for h in need if h not in hdr]
    if miss:
        raise ValueError(f"관측지점정보 파일에 필요한 열이 없습니다: {', '.join(miss)} (열: {', '.join(hdr[:8])}…)")
    ix = {h: i for i, h in enumerate(hdr)}
    g = lambda r, h: (r[ix[h]].strip() if ix[h] < len(r) else "")
    stats = {"data_rows": len(rows) - 1, "stations": 0, "active_rows": 0, "south": 0, "moved_over_1km": 0}
    by: dict[str, list] = {}
    for r in rows[1:]:
        by.setdefault(g(r, "지점"), []).append(r)
    stats["stations"] = len(by)
    out = []
    for stn, rs in by.items():
        if not stn.isdigit() or (only_ids is not None and int(stn) not in only_ids):
            continue
        act = [r for r in rs if not g(r, "종료일") and _f(g(r, "위도")) is not None and _f(g(r, "경도")) is not None]
        stats["active_rows"] += len(act)
        act = [r for r in act if SOUTH[0] <= _f(g(r, "위도")) <= SOUTH[1] and SOUTH[2] <= _f(g(r, "경도")) <= SOUTH[3]]
        if not act:
            continue
        stats["south"] += 1
        best = max(act, key=lambda r: g(r, "시작일"))
        old = min(act, key=lambda r: g(r, "시작일"))
        # 주소: 선택한 줄에 없으면 같은 지점의 다른 현재 줄, 그래도 없으면 과거 줄에서 (최근 것부터)
        addr = ""
        if "지점주소" in ix:
            for r in sorted(act, key=lambda r: g(r, "시작일"), reverse=True) + sorted(rs, key=lambda r: g(r, "시작일"), reverse=True):
                if g(r, "지점주소"):
                    addr = g(r, "지점주소")
                    break
        if len(act) > 1 and math.hypot((_f(g(best, "위도")) - _f(g(old, "위도"))) * 111,
                                       (_f(g(best, "경도")) - _f(g(old, "경도"))) * 88) > 1:
            stats["moved_over_1km"] += 1
        out.append({"stn": int(stn), "lat": _f(g(best, "위도")), "lon": _f(g(best, "경도")), "name": g(best, "지점명"), "address": addr})
    out.sort(key=lambda d: d["stn"])
    return out, stats
