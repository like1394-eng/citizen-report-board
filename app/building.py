"""사건 장소의 건물 정보: 건축물대장 표제부 (국토교통부 건축HUB 건축물대장정보 서비스 — 세움터와 같은 자료).

흐름: 제보 장소(주소·건물 이름) → 기준점 좌표(places.basis, 브이월드 주소 변환·검색)
      → 그 좌표가 놓인 필지 번호(브이월드 연속지적도, PNU 19자리 = 시군구 5 + 법정동 5 + 대지구분 1 + 본번 4 + 부번 4)
      → 건축HUB 표제부 getBrTitleInfo (시군구코드·법정동코드·대지구분·번·지) → 사건 카드에 한 줄.
- 주소나 건물 이름으로 위치를 찾았을 때만 조회한다. 동 이름·역·시군구청 기준이면 어느 건물인지 알 수 없어 부르지 않는다.
- 필지마다 data/building_cache.json 에 저장해 다시 묻지 않는다 (찾으면 30일, 건물이 없으면 7일). 하루 호출 수를 세어 한도를 넘기지 않는다.
- 대장에 적힌 기록이라 실제(불법 증축·용도 변경)와 다를 수 있다 → 화면에 '건축물대장 기준 · 참고'로 표시.
  표제부에는 소유자 같은 개인정보가 없다.
- 인증키: 공공데이터포털 키(환경변수 KMA_API_KEY — 태풍·지진·산사태와 같은 키). 포털에서 '건축HUB 건축물대장정보 서비스' 활용 승인 필요.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("building")

KST = timezone(timedelta(hours=9))
TITLE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
HIT_TTL = 30 * 86400
MISS_TTL = 7 * 86400
PANEL = re.compile(r"샌드위치|판넬|패널")
# 건물 하나가 아니라 넓은 구역을 가리키는 이름 — 검색 결과가 그 안의 아무 건물(학교 등)이 될 수 있어 조회하지 않는다 ('남동공단' → 논곡초등학교였음)
AREA_NAME = re.compile(r"(공단|산단|산업단지|공업단지|농공단지|일대|부근|근처|주변)$")


def pnu_parts(pnu: str) -> dict | None:
    """PNU 19자리 → 건축HUB 조회 값. 필지 대지구분(1 일반, 2 산)은 대장에서 0 대지, 1 산이다."""
    if not re.fullmatch(r"\d{19}", pnu or ""):
        return None
    return {"sigunguCd": pnu[:5], "bjdongCd": pnu[5:10], "platGbCd": "1" if pnu[10] == "2" else "0", "bun": pnu[11:15], "ji": pnu[15:19]}


def _s(v) -> str:
    return str(v if v is not None else "").strip()


def _n(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _day(v) -> str:
    s = _s(v)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) and s != "00000000" else ""


def parse_titles(items: list[dict]) -> list[dict]:
    """표제부 항목 → 건물(동)마다 화면에 쓸 값. 주건축물 먼저, 연면적 큰 순."""
    out = []
    for i in items:
        struct = _s(i.get("strctCdNm")) or _s(i.get("etcStrct"))
        etc = " ".join(x for x in (_s(i.get("etcStrct")), _s(i.get("roofCdNm")), _s(i.get("etcRoof"))) if x)
        quake = _s(i.get("rserthqkDsgnApplyYn"))
        out.append({
            "name": _s(i.get("bldNm")), "dong": _s(i.get("dongNm")),
            "main": _s(i.get("mainAtchGbCd")) in ("0", ""),
            "use": _s(i.get("mainPurpsCdNm")) or _s(i.get("etcPurps")), "use_etc": _s(i.get("etcPurps")),
            "struct": struct, "panel": bool(PANEL.search(etc + " " + struct)),   # 샌드위치 패널: 불이 빨리 퍼지고 유독가스가 많음 (대장에 적혀 있을 때만)
            "floors": int(_n(i.get("grndFlrCnt"))), "basement": int(_n(i.get("ugrndFlrCnt"))),
            "area": round(_n(i.get("totArea")), 1), "height": round(_n(i.get("heit")), 1),
            "households": int(_n(i.get("hhldCnt"))), "emg_elev": int(_n(i.get("emgenUseElvtCnt"))),
            "approved": _day(i.get("useAprDay")), "permit": _day(i.get("pmsDay")),
            "quake": True if quake == "1" else False if quake == "0" else None,
            "kind": _s(i.get("regstrKindCdNm")),
            "plat": _s(i.get("platPlc")), "road": _s(i.get("newPlatPlc")),
        })
    out.sort(key=lambda b: (not b["main"], -b["area"]))
    return out


def line(b: dict) -> str:
    """건물 한 동의 한 줄: '소망코딩 · 공장 · 일반철골구조 · 지상 3층 · 연면적 619㎡ · 높이 15.2m · 2005년 사용승인 · 내진설계 미적용'"""
    parts = []
    nm = " ".join(x for x in (b["name"], b["dong"]) if x)
    if nm:
        parts.append(nm)
    if b["use"]:
        parts.append(b["use"] + (f"({b['use_etc']})" if b["use_etc"] and b["use_etc"] != b["use"] and len(b["use_etc"]) <= 14 else ""))
    if b["struct"]:
        parts.append(b["struct"])
    if b["floors"] or b["basement"]:
        parts.append(f"지상 {b['floors']}층" + (f"·지하 {b['basement']}층" if b["basement"] else ""))
    if b["area"]:
        parts.append(f"연면적 {round(b['area']):,}㎡")
    if b["height"]:
        parts.append(f"높이 {b['height']:g}m")
    if b["households"]:
        parts.append(f"{b['households']:,}세대")
    if b["approved"]:
        parts.append(f"{b['approved'][:4]}년 사용승인")
    if b["quake"] is not None:
        parts.append("내진설계 적용" if b["quake"] else "내진설계 미적용")
    return " · ".join(parts)


def group_line(main: list[dict]) -> str:
    """한 필지에 건물이 여러 동(아파트 단지·공장·학교): '흰돌마을 건물 13동 · 공동주택(아파트) · 최고 지상 15층·지하 1층 · 1,092세대 · 1994년 사용승인 · 내진설계 미적용'"""
    names = Counter(b["name"] for b in main if b["name"]).most_common(1)
    parts = [(names[0][0] + " " if names else "") + f"건물 {len(main)}동"]
    use = Counter(b["use"] for b in main if b["use"]).most_common(1)
    if use:
        parts.append(use[0][0])
    fl, bs = max(b["floors"] for b in main), max(b["basement"] for b in main)
    if fl or bs:
        parts.append(f"최고 지상 {fl}층" + (f"·지하 {bs}층" if bs else ""))
    area = sum(b["area"] for b in main)
    if area:
        parts.append(f"연면적 합계 {round(area):,}㎡")
    hh = sum(b["households"] for b in main)
    if hh:
        parts.append(f"{hh:,}세대")
    years = sorted({b["approved"][:4] for b in main if b["approved"]})
    if years:
        parts.append((years[0] if len(years) == 1 else f"{years[0]}~{years[-1]}") + "년 사용승인")
    q = [b["quake"] for b in main if b["quake"] is not None]
    if q:
        parts.append("내진설계 적용" if all(q) else "내진설계 미적용" if not any(q) else f"내진설계 적용 {sum(q)}동·미적용 {len(q) - sum(q)}동")
    return " · ".join(parts)


def summary(buildings: list[dict]) -> dict:
    """사건 카드용 요약 한 줄 (건물이 한 동이면 그 동, 여러 동이면 묶어서) + 동별 줄"""
    if not buildings:
        return {"line": "", "count": 0}
    main = [b for b in buildings if b["main"]] or buildings
    return {"line": line(main[0]) if len(main) == 1 else group_line(main), "count": len(main),
            "panel": any(b["panel"] for b in buildings), "lines": [line(b) for b in sorted(main, key=_dong_order)[:30]]}


def _dong_order(b: dict):
    """동별 줄은 동 번호 순 (301동, 302동, … — 대장 순서는 뒤섞여 있음)"""
    m = re.search(r"\d+", b["dong"])
    return (b["name"], int(m.group()) if m else 10 ** 9, b["dong"])


class Building:
    def __init__(self, cfg: dict):
        c = cfg.get("building") or {}
        self.enabled = bool(c.get("enabled", True))
        self.key_env = c.get("api_key_env", "KMA_API_KEY")
        self.url = c.get("url", TITLE_URL)
        self.timeout = float(c.get("timeout_sec", 25))
        self.daily_limit = int(c.get("daily_limit", 1000))
        self.path = Path(c.get("cache", "data/building_cache.json"))
        self.last_error = ""
        self._lock = threading.Lock()
        self._cache: dict = {}
        try:
            self._cache = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def key(self) -> str:
        return urllib.parse.unquote(os.environ.get(self.key_env, "").strip())

    def ready(self) -> bool:
        return self.enabled and bool(self.key())

    def _today(self) -> str:
        return datetime.now(KST).strftime("%Y-%m-%d")

    def calls_today(self) -> int:
        c = self._cache.get("_calls") or {}
        return int(c.get("n", 0)) if c.get("day") == self._today() else 0

    def summary_status(self) -> dict:
        return {"enabled": self.enabled, "nokey": self.enabled and not self.key(), "calls_today": self.calls_today(),
                "daily_limit": self.daily_limit, "last_error": self.last_error}

    def _fetch(self, parts: dict) -> list[dict]:
        if self.calls_today() >= self.daily_limit * 0.95:
            raise RuntimeError(f"오늘 건축물대장 조회가 한도({self.daily_limit}건)에 가까워 자정까지 쉽니다")
        q = {"serviceKey": self.key(), **parts, "_type": "json", "numOfRows": "100", "pageNo": "1"}
        req = urllib.request.Request(self.url + "?" + urllib.parse.urlencode(q), headers={"User-Agent": "Mozilla/5.0 (compatible; jebotalk-alert/1.0)"})
        for attempt in range(3):          # 건축HUB 는 한동안 안 부르다 처음 부르면 '서비스 연결실패(503)'를 내곤 한다 (12/7 시험: 2초 뒤 다시 불러도 503, 그다음엔 정상)
            with self._lock:
                self._cache["_calls"] = {"day": self._today(), "n": self.calls_today() + 1}
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    body = json.loads(r.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "ignore")
                try:
                    h = json.loads(msg)["OpenAPI_ServiceResponse"]["cmmMsgHeader"]
                    msg = h.get("returnAuthMsg") or h.get("errMsg") or ""
                except (ValueError, KeyError, TypeError):
                    msg = ""
                if e.code >= 500 and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RuntimeError(f"건축물대장 조회 실패 (HTTP {e.code}{', ' + msg if msg else ''})") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RuntimeError(f"건축물대장 조회 실패 ({e})") from None
        resp = body.get("response", body)
        head = resp.get("header") or {}
        if _s(head.get("resultCode", "00")) not in ("0", "00", "03"):
            raise RuntimeError(f"건축물대장 결과 코드 {head.get('resultCode')}: {head.get('resultMsg', '')}")
        items = ((resp.get("body") or {}).get("items")) or {}
        items = items.get("item", []) if isinstance(items, dict) else items
        return [items] if isinstance(items, dict) else list(items or [])

    def by_pnu(self, pnu: str) -> list[dict] | None:
        """필지의 건물 목록 (없으면 빈 목록). 조회하지 못하면 None (오류는 last_error)."""
        parts = pnu_parts(pnu)
        if not parts:
            return []
        now = time.time()
        hit = self._cache.get(pnu)
        if hit and now - hit.get("t", 0) < (HIT_TTL if hit.get("b") else MISS_TTL):
            return hit["b"]
        if not self.ready():
            self.last_error = f"인증키({self.key_env})가 없습니다"
            return None
        try:
            b = parse_titles(self._fetch(parts))
            self.last_error = ""
        except Exception as e:  # noqa: BLE001 — 저장하지 않아 다음에 다시 시도
            self.last_error = str(e)
            log.warning("건축물대장 조회 실패(%s): %s", pnu, e)
            self._save()
            return None
        with self._lock:
            self._cache[pnu] = {"t": now, "b": b}
        self._save()
        return b

    def for_basis(self, base: dict | None, vw) -> dict:
        """기준점(places.basis) → 사건 카드에 붙일 건물 정보.
        state: ok(건물 있음) / none(그 필지에 등록된 건물 없음) / vague(주소·건물 이름이 아님) / off / error"""
        if not self.enabled:
            return {"state": "off"}
        if not base or base.get("kind") != "place" or base.get("src") not in ("address", "search"):
            return {"state": "vague"}
        if base.get("src") == "search" and ((base.get("same_name") or 1) > 1 or AREA_NAME.search(base.get("label", "").replace(" ", ""))):
            return {"state": "vague", "why": "같은 이름이 여러 곳이거나 넓은 구역 이름이라 어느 건물인지 알 수 없음"}
        lot = vw.parcel(base["lat"], base["lon"]) if vw is not None else None
        if not lot:
            return {"state": "error" if vw is not None and vw.last_error else "none", "error": getattr(vw, "last_error", ""),
                    "label": base.get("label", "")}
        b = self.by_pnu(lot["pnu"])
        out = {"label": base.get("label", ""), "how": base.get("detail", ""), "lot": lot["addr"], "jimok": lot.get("jimok", "")}
        if b is None:
            return {**out, "state": "error", "error": self.last_error}
        return {**out, "state": "ok" if b else "none", **summary(b)}

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with self._lock:
                data = json.dumps(self._cache, ensure_ascii=False)
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass
