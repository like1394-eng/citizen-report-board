"""도로 CCTV 실시간 영상 (국토교통부 국가교통정보센터 ITS 오픈API 'CCTV 화상자료').

- 고속도로(ex)·국도(its) CCTV 전국 약 1만 1천 대. 영상은 HLS(https), 다른 사이트 재생 허용(CORS *).
- 하루 호출 한도가 1,000건이라: 전국 목록은 refresh_hours(기본 12시간)마다 2번(고속도로·국도)만 받아
  data/cctv_list.json 에 저장하고, 영상 주소는 2시간짜리 서명이 붙으므로 영상을 누를 때 그 카메라 주변만 다시 물어
  새 주소를 받는다(reuse_min 분 동안 재사용). 하루 호출 수를 세어 daily_limit 의 95%를 넘기면 더 부르지 않는다.
- '근처'는 기준점(제보에 적힌 주소·지명, 못 찾으면 시군구청)에서 가까운 순. 제보에서 읽은 장소(다리·역·동 이름 등)가
  카메라 이름에 들어 있으면 맨 위로 올리되, 같은 지명이 전국에 많으므로(고잔동 = 인천 남동구·안산, 고잔리 = 평택)
  그 카메라가 같은 시군구 안이거나 기준점 가까이일 때만 올린다 (rank 설명).
- 인증키: 환경변수 ITS_API_KEY (its.go.kr 마이페이지 → 인증키 상세정보 → 서비스 이용에 'CCTV 화상자료'가 체크돼 있어야 함).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("cctv")

API = "https://openapi.its.go.kr:9443/cctvInfo"
KOREA = {"minX": "124.5", "maxX": "131.0", "minY": "33.0", "maxY": "38.7"}
KINDS = {"ex": "고속도로", "its": "국도"}
KST = timezone(timedelta(hours=9))

# 장소 글에서 버리는 말 (위치를 좁히지 못하는 일반 단어)
_GENERIC = set("도로 도로변 농로 차로 대로 고속도로 국도 지방도 골목 골목길 길 큰길 거리 사거리 삼거리 오거리 교차로 다리 주변 인근 일대 근처 "
               "앞 뒤 옆 부근 주택 주택가 마당 아파트 단지 야산 산 하천 개천 현장 마을 동네 시내 읍내 지역 구역 전역 방향 쪽 입구 출구".split())
# 이름 끝의 이 말을 떼고 비교한다: '두정역'→'두정', '신평교'→'신평', '판교IC'→'판교'
_SUFFIX = re.compile(r"(나들목|분기점|교차로|사거리|삼거리|오거리|요금소|휴게소|터널|IC|JC|TG|역|동|읍|면|리|교|로|길)$", re.I)


def cam_id(kind: str, name: str, lon: float, lat: float) -> str:
    return hashlib.sha1(f"{kind}|{name}|{lon:.4f}|{lat:.4f}".encode("utf-8")).hexdigest()[:12]


def dist_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(min(1.0, a)))


def parse(data: list, kind: str) -> list[dict]:
    """ITS 응답의 data 목록 → [{"id","kind","name","lon","lat","url"}] (좌표·이름이 없는 것은 버린다)."""
    out = []
    for it in data or []:
        if not isinstance(it, dict):
            continue
        try:
            lon, lat = float(it.get("coordx")), float(it.get("coordy"))
        except (TypeError, ValueError):
            continue
        name = str(it.get("cctvname") or "").strip()
        if not name or not (33 <= lat <= 39 and 124 <= lon <= 132):
            continue
        out.append({"id": cam_id(kind, name, lon, lat), "kind": kind, "name": name, "lon": round(lon, 5), "lat": round(lat, 5),
                    "url": str(it.get("cctvurl") or "")})
    return out


def response_rows(d: dict, kind: str) -> list[dict]:
    """ITS 응답 {"response": {"data": [...]}} → 카메라 목록. 카메라가 1대뿐이면 ITS 는 목록이 아니라 객체 하나로 준다."""
    data = (d.get("response") or {}).get("data") or []
    if isinstance(data, dict):
        data = [data]
    return parse(data, kind)


def place_stems(region: str, place: str) -> list[str]:
    """제보 장소 글에서 카메라 이름과 맞춰 볼 낱말 (지역 이름·일반 단어는 뺀다)."""
    stems = []
    for t in re.split(r"[\s()\[\],·/]+", place or ""):
        if not t or t in (region or "") or t in _GENERIC:
            continue
        s = _SUFFIX.sub("", t)
        if len(s) >= 2 and s not in _GENERIC and s not in stems:
            stems.append(s)
    return stems


NAME_NEAR_KM = 8.0   # 이름이 같은 카메라를 지역 확인 없이 믿는 거리 (인천 고잔동 ↔ 안산 고잔동이 약 15km)
_ROUTE = re.compile(r"^\s*\[[^\]]*\]\s*")


@lru_cache(maxsize=20000)
def _cam_words(name: str) -> tuple:
    """카메라 이름의 장소 낱말: '[서해안선] 고잔1교' → ('고잔1교',). 노선 표시([서해안선])는 뺀다 ('해안'이 노선 이름에 맞던 문제).
    '[포천]모현터널'처럼 붙은 대괄호는 낱말 사이 구분으로 보고, 띄어 쓴 두 낱말을 붙인 것도 넣는다 ('의성 봉양교차로' ↔ '의성봉양')"""
    w = [x for x in re.split(r"[\s()\[\]·,/]+", _ROUTE.sub("", name)) if x]
    return tuple(w + [a + b for a, b in zip(w, w[1:])])


def name_hit(stems: list[str], name: str) -> str | None:
    """장소 낱말이 카메라 이름 낱말의 첫머리와 맞으면 그 낱말. 중간에 끼어 맞는 것은 뺀다 ('목동' ≠ '이목동', '산곡' ≠ '하산곡')"""
    words = _cam_words(name)
    return next((s for s in stems if any(w.startswith(s) for w in words)), None)


def rank(cams: list[dict], lat: float, lon: float, stems: list[str], n: int = 8, max_km: float = 25.0,
         area=None, precise: bool = False) -> list[dict]:
    """가까운 순 (장소 이름이 카메라 이름에 들어 있으면 먼저). max_km 안에 없으면 max_km×2 안에서 가장 가까운 3대만,
    그보다 멀면 빈 목록 (예: 제주는 ITS 고속도로·국도 CCTV 가 없어 100km 밖 완도 카메라를 보여 주지 않는다).

    같은 지명이 많아 이름만 보고 올리면 틀린다 (2026-12-06: 인천 남동구 '고잔동 257-38' 화재에 40km 떨어진 평택 청북읍
    고잔리의 '[서해안선] 고잔1교'가 맨 위. 11월 기록으로 재 보니 이름 일치로 맨 위에 온 418건 중 119건이 다른 시군구의 같은 이름).
    그래서 '이름 일치'는 아래일 때만 인정한다:
      · 기준점에서 NAME_NEAR_KM 안이면 인정 (시군구 경계 바로 너머 다리·나들목)
      · 그보다 멀면 그 카메라가 사건 시군구 안(area(위도, 경도) is True)일 때만, max_km 까지
        (기준점이 시군구청·중심일 때는 max_km×2 까지: 군청에서 먼 면의 다리)
    인정되지 않은 이름 일치는 보통 카메라처럼 거리로만 줄 세운다."""
    rows, far = [], []
    for c in cams:
        km = dist_km(lat, lon, c["lat"], c["lon"])
        hit = name_hit(stems, c["name"]) if stems else None
        if hit and km > NAME_NEAR_KM:
            inside = area is not None and area(c["lat"], c["lon"]) is True
            if not inside or km > max_km * (1 if precise else 2):
                hit = None
        if km <= max_km or hit:
            rows.append((0 if hit else 1, km, c, hit))
        elif km <= max_km * 2:
            far.append((1, km, c, None))
    if not rows:
        rows = sorted(far, key=lambda r: r[1])[:3]
    rows.sort(key=lambda r: (r[0], r[1]))
    return [{"id": c["id"], "name": c["name"], "kind": KINDS.get(c["kind"], c["kind"]), "km": round(km, 1),
             "lat": c["lat"], "lon": c["lon"], "match": hit} for _, km, c, hit in rows[:n]]


class Cctv:
    def __init__(self, cfg: dict):
        c = cfg.get("cctv") or {}
        self.enabled = bool(c.get("enabled", True))
        self.key_env = c.get("api_key_env", "ITS_API_KEY")
        self.refresh_s = float(c.get("refresh_hours", 12)) * 3600
        self.reuse_s = float(c.get("reuse_min", 50)) * 60
        self.limit = int(c.get("daily_limit", 1000))
        self.near_n = int(c.get("near_count", 8))
        self.near_km = float(c.get("near_km", 25))
        self.path = Path(c.get("cache", "data/cctv_list.json"))
        self.calls_path = self.path.with_name(self.path.stem + "_calls.json")   # 오늘 호출 수 (재시작해도 이어서 센다)
        self.cams: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.updated_at = 0.0                      # 전국 목록을 받은 시각 (epoch ms)
        self.calls = {"day": "", "n": 0}           # 오늘 ITS 를 부른 횟수 (한도 보호)
        self.last_error = ""
        self.last_error_at = 0.0
        self._lock = threading.Lock()
        self._load()

    # ── 상태 ──
    def key(self) -> str:
        return os.environ.get(self.key_env, "")

    def summary(self) -> dict:
        today = datetime.now(KST).strftime("%Y-%m-%d")
        return {"enabled": self.enabled, "nokey": self.enabled and not self.key(), "count": len(self.cams),
                "updated_at": self.updated_at, "ok": bool(self.cams) and not self.last_error,
                "last_error": self.last_error, "last_error_at": self.last_error_at,
                "calls_today": self.calls["n"] if self.calls["day"] == today else 0, "daily_limit": self.limit}

    # ── 저장·불러오기 ──
    def _load(self):
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.cams = d.get("cams") or []
        self.by_id = {c["id"]: c for c in self.cams}
        self.updated_at = float(d.get("updated_at") or 0)
        try:
            self.calls = json.loads(self.calls_path.read_text(encoding="utf-8")) or self.calls
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"updated_at": self.updated_at,
                                       "cams": [{k: c[k] for k in ("id", "kind", "name", "lon", "lat")} for c in self.cams]},
                                      ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            log.warning("CCTV 목록 저장 실패: %s", e)

    # ── ITS 호출 ──
    def _count_call(self):
        today = datetime.now(KST).strftime("%Y-%m-%d")
        with self._lock:
            if self.calls.get("day") != today:
                self.calls = {"day": today, "n": 0}
            if self.calls["n"] >= int(self.limit * 0.95):
                raise RuntimeError(f"오늘 ITS 호출 한도에 가까워 멈춤 ({self.calls['n']}/{self.limit}건, 자정에 풀림)")
            self.calls["n"] += 1
            calls = dict(self.calls)
        try:
            self.calls_path.parent.mkdir(parents=True, exist_ok=True)
            self.calls_path.write_text(json.dumps(calls), encoding="utf-8")
        except OSError:
            pass

    def _call(self, kind: str, box: dict, timeout: float = 30) -> list[dict]:
        key = self.key()
        if not key:
            raise RuntimeError(f"인증키 없음 (환경변수 {self.key_env})")
        self._count_call()
        q = {"apiKey": key, "type": kind, "cctvType": "4", "getType": "json", **box}   # 4 = 실시간 스트리밍(HLS, https)
        req = urllib.request.Request(API + "?" + urllib.parse.urlencode(q), headers={"User-Agent": "jebotalk-alert"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(_its_error(e.code, e.read())) from None
        try:
            d = json.loads(body)
        except ValueError:
            raise RuntimeError("ITS 응답을 읽지 못함: " + body[:120].decode("utf-8", "replace")) from None
        if not isinstance(d, dict) or not isinstance(d.get("response"), dict):
            raise RuntimeError(_its_error(200, body))
        return response_rows(d, kind)

    # ── 전국 목록 ──
    def stale(self, now_ms: float | None = None) -> bool:
        now_ms = now_ms or time.time() * 1000
        return not self.cams or now_ms - self.updated_at > self.refresh_s * 1000

    def refresh(self, force: bool = False) -> bool:
        """전국 목록을 다시 받는다 (2번 호출). 받았으면 True."""
        if not self.enabled or not self.key() or (not force and not self.stale()):
            return False
        try:
            cams = self._call("ex", KOREA, timeout=90) + self._call("its", KOREA, timeout=90)
        except Exception as e:  # noqa: BLE001 — 실패해도 예전 목록으로 계속 쓴다
            self.last_error, self.last_error_at = str(e), time.time() * 1000
            log.warning("CCTV 목록 받기 실패: %s", e)
            self._save()
            return False
        if not cams:
            self.last_error, self.last_error_at = "ITS 가 CCTV 를 0대로 돌려줌", time.time() * 1000
            return False
        now = time.time() * 1000
        with self._lock:
            self.cams = cams
            self.by_id = {c["id"]: {**c, "url_at": now} for c in cams}
            self.updated_at = now
            self.last_error = ""
        self._save()
        log.info("CCTV 목록 %d대 (고속도로 %d, 국도 %d)", len(cams), sum(c["kind"] == "ex" for c in cams), sum(c["kind"] == "its" for c in cams))
        return True

    # ── 근처 CCTV ──
    def near(self, lat: float, lon: float, region: str = "", place: str = "", n: int | None = None,
             area=None, precise: bool = False) -> list[dict]:
        return rank(self.cams, lat, lon, place_stems(region, place), n or self.near_n, self.near_km, area, precise)

    def points(self) -> list[list]:
        """지도 레이어용 짧은 목록: [id, 이름, 경도, 위도, 0=고속도로/1=국도]."""
        return [[c["id"], c["name"], c["lon"], c["lat"], 0 if c["kind"] == "ex" else 1] for c in self.cams]

    # ── 영상 주소 (누를 때마다 새로, 잠시 재사용) ──
    def stream(self, cid: str, fresh: bool = False) -> dict:
        """영상 주소. fresh=True 면 재사용하지 않고 새로 받는다 (영상이 끊겨 다시 연결할 때)."""
        c = self.by_id.get(cid)
        if not c:
            raise KeyError("그 CCTV 를 목록에서 찾지 못함 (목록이 바뀌었을 수 있음, 다시 열어 주세요)")
        now = time.time() * 1000
        if not fresh and c.get("url") and now - c.get("url_at", 0) < self.reuse_s * 1000:
            return _out(c)
        d = 0.003   # 약 300m 네모 안의 카메라만 다시 묻는다
        box = {"minX": f"{c['lon'] - d:.5f}", "maxX": f"{c['lon'] + d:.5f}", "minY": f"{c['lat'] - d:.5f}", "maxY": f"{c['lat'] + d:.5f}"}
        try:
            got = self._call(c["kind"], box)
        except Exception as e:  # noqa: BLE001
            self.last_error, self.last_error_at = str(e), now
            raise
        best = next((g for g in got if g["id"] == cid), None) or next((g for g in got if g["name"] == c["name"]), None)
        if not best and got:
            best = min(got, key=lambda g: dist_km(c["lat"], c["lon"], g["lat"], g["lon"]))
        if not best or not best["url"]:
            raise RuntimeError("ITS 가 이 CCTV 의 영상 주소를 주지 않음 (점검 중일 수 있음)")
        with self._lock:
            c.update(url=best["url"], url_at=now)
        if self.last_error and "한도" not in self.last_error:
            self.last_error = ""
        return _out(c)


def _out(c: dict) -> dict:
    return {"id": c["id"], "name": c["name"], "kind": KINDS.get(c["kind"], c["kind"]), "lat": c["lat"], "lon": c["lon"],
            "url": c["url"], "url_at": c.get("url_at", 0)}


def _its_error(code: int, body: bytes) -> str:
    try:
        h = json.loads(body).get("header") or {}
        msg, rc = h.get("resultMsg") or "", h.get("resultCode")
    except (ValueError, AttributeError):
        msg, rc = body[:120].decode("utf-8", "replace"), None
    if rc == 4009:
        return "이 인증키에 'CCTV 화상자료' 이용이 추가되지 않음 (its.go.kr 마이페이지 → 인증키 상세정보 → 서비스 이용)"
    return f"ITS 오류 {rc or code}: {msg}".strip()
