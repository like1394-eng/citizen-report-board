"""공식 데이터(기상특보 등) 공급.

source: static  config.yaml 의 static 목록을 그대로 쓴다 (시연·시험용. 비워 두면 특보 없음)
source: kma     기상청 특보를 주기적으로 받아 온다 (공공데이터포털 '기상청_기상특보 조회서비스', KMA_API_KEY 환경변수)

반환 형식: {"서울특별시": {...}, "경기 광명시": {"name": "호우경보", "types": ["호우","침수","하천범람"], "weight": 0.7}, ...}
  키는 시도 이름(권역·시도 단위 특보) 또는 시·군 지역 이름(시·군 단위 특보). 점수 계산(scoring.py)이 둘 다 찾는다.
기상청 응답 해석은 fetch_kma → parse_pwncd(구역별 발표·해제 → 지금 상태), 가중치 부여는 build_current() 가 맡는다.
"""
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import regions

log = logging.getLogger("official")
KST = timezone(timedelta(hours=9))

# 특보 종류 → 관련 재난 유형과 가중치
WARNING_MAP = {
    "호우경보": (["호우", "침수", "하천범람", "산사태"], 0.7),
    "호우주의보": (["호우", "침수", "하천범람", "산사태"], 0.4),
    "태풍경보": (["태풍", "강풍", "호우", "침수", "하천범람"], 0.7),
    "태풍주의보": (["태풍", "강풍", "호우", "침수"], 0.4),
    "강풍경보": (["강풍"], 0.6), "강풍주의보": (["강풍"], 0.3),
    "대설경보": (["대설"], 0.7), "대설주의보": (["대설"], 0.4),
    "건조경보": (["화재"], 0.4), "건조주의보": (["화재"], 0.2),
    "폭염경보": (["폭염"], 0.7), "폭염주의보": (["폭염"], 0.4),
    "한파경보": (["한파"], 0.7), "한파주의보": (["한파"], 0.4),
}

# 기상청 특보에 쓰이는 시도 이름 → 이 프로그램의 시도 이름 (regions.py 와 같은 표기)
PROVINCE_ALIASES = {
    "강원특별자치도": "강원도", "전북특별자치도": "전라북도",
    "서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시", "인천": "인천광역시", "광주": "광주광역시",
    "대전": "대전광역시", "울산": "울산광역시", "세종": "세종특별자치시", "경기": "경기도", "강원": "강원도",
    "충북": "충청북도", "충남": "충청남도", "전북": "전라북도", "전남": "전라남도", "경북": "경상북도",
    "경남": "경상남도", "제주": "제주특별자치도",
}


def build_current(warnings: list[tuple[str, str]]) -> dict:
    """[(시도, 특보 이름), ...] → {시도: {name, types, weight}}. 모르는 특보는 건너뛰고, 한 시도에 여러 개면 가중치가 큰 것."""
    out: dict = {}
    for prov, name in warnings:
        name = (name or "").strip()
        if name not in WARNING_MAP:
            continue
        prov = PROVINCE_ALIASES.get((prov or "").strip(), (prov or "").strip())
        types, weight = WARNING_MAP[name]
        if prov not in out or weight > out[prov]["weight"]:
            out[prov] = {"name": name, "types": types, "weight": weight}
    return out


class Official:
    def __init__(self, cfg: dict, refresh_now: bool = True):
        self.cfg = cfg.get("official", {})
        self.current: dict = {}
        self.details: list = []   # 발효 중인 특보 구역별 목록 (기상청 연동일 때만)
        self.prelim: list = []    # 예비특보(아직 발효 전) 목록 — 기상청 API허브가 될 때만
        self.items: list = []     # 마지막으로 받은 특보코드조회 원본 (통계 보고서용 기록, app/records.py)
        self.status: dict = {"source": self.cfg.get("source", "static"), "ok": None, "last_success": None, "last_error": None}
        # 서버는 refresh_now=False 로 만들고 켜진 직후 뒤에서 첫 갱신을 한다 (기상청 API허브가 느리면 20초 넘게 걸려
        # 그동안 상황판이 뜨지 않았음). 직접 입력(static)은 바로 끝나므로 언제나 지금 읽는다.
        if refresh_now or self.cfg.get("source", "static") == "static":
            self.refresh()

    @property
    def refresh_sec(self) -> int:
        return int(self.cfg.get("refresh_sec", 300))

    def refresh(self) -> bool:
        """특보 목록을 다시 읽는다. 바뀌었으면 True. 실패하면 이전 값을 그대로 두고 오류만 기록한다."""
        src = self.cfg.get("source", "static")
        before = self.current
        details: list = []
        prelim: list = self.prelim
        try:
            if src == "static":
                new = {o["province"]: {"name": o["name"], "types": o["types"], "weight": o["weight"]}
                       for o in self.cfg.get("static") or []}
            elif src == "kma":
                items = fetch_kma_items(self.cfg.get("kma", {}))
                self.items = items
                new = build_current(parse_pwncd(items))
                details = parse_details(items)
                try:                                         # 해제 예고·예비특보는 덤이라 실패해도 특보 자체는 그대로 쓴다
                    end, prelim = hub_extras(fetch_hub_now(self.cfg.get("hub", {})))
                    for d in details:
                        d["end"] = end.get((d["code"], d["kind"]), "")
                    self.status.update(hub_ok=True, hub_error=None)
                except Exception as e:
                    self.status.update(hub_ok=False, hub_error=f"{type(e).__name__}: {e}")
                    log.warning("특보 보강(API허브) 실패: %s", e)
            else:
                raise ValueError(f"알 수 없는 official.source: {src}")
        except NotImplementedError as e:
            self.status.update(ok=False, last_error=str(e))
            log.warning("%s", e)
            return False
        except Exception as e:  # 네트워크·키·형식 오류: 오래된 특보를 지우지 않는다 (특보가 갑자기 사라진 것처럼 보이면 위험)
            self.status.update(ok=False, last_error=f"{type(e).__name__}: {e}")
            log.warning("특보 갱신 실패: %s", e)
            return False
        self.current = new
        self.details = details
        self.prelim = prelim
        self.status.update(ok=True, last_success=time.time() * 1000, last_error=None)
        return new != before

    def fast_mode(self) -> bool:
        return bool(self.current)


# ── 기상청 '특보코드조회(getPwnCd)' 해석 (활용가이드 260601 기준) ──
# 이 기능은 구역마다 특보의 발표·해제를 한 줄씩 돌려준다. 최근 며칠치를 시간순으로 훑어 구역별 '지금 상태'를 만든다.
KMA_TYPES = {1: "강풍", 2: "호우", 3: "한파", 4: "건조", 7: "태풍", 8: "대설", 12: "폭염"}  # 이 외(풍랑·황사 등)는 다루지 않음
# 점수에는 쓰지 않고 상단 풍선에 참고로만 보여 주는 특보 (바다·기타)
KMA_REF_TYPES = {5: "폭풍해일", 6: "풍랑", 9: "황사", 11: "지진해일"}
KMA_ACTIVE = {"1", "3", "6", "7"}    # 발표, 연장, 정정, 변경발표 → 특보가 걸려 있음
KMA_ENDED = {"2", "8"}               # 해제, 변경해제
_ZONES: dict | None = None


def _zones() -> dict:
    global _ZONES
    if _ZONES is None:
        _ZONES = json.loads((Path(__file__).parent / "kma_zones.json").read_text(encoding="utf-8"))
    return _ZONES


def zone_key(area_code: str) -> str | None:
    """특보구역코드 → 점수 계산에 쓰는 키. 시·군 단위면 '경기 광명시' 같은 지역 이름, 권역이면 시도 이름."""
    z = _zones().get(area_code)
    if not z:
        return None
    province, city = z
    if not city and area_code.startswith(("L10913", "L10914", "L10905", "L10910")):
        # 제주는 기상청이 구역을 '제주시동부'처럼 나누는데 표에는 시 이름이 비어 있다. 지도에 시 위치로 찍히도록 시로 맞춘다
        # (서귀포 구역=L10914xx → 서귀포시, 제주시 구역·추자도·산지 → 제주시)
        city = "서귀포시" if area_code.startswith("L10914") else "제주시"
    if city:
        loc = regions.resolve(f"{province} {city}")
        if loc["lat"] is not None:
            return loc["name"]
    return province


# ── 바다 특보 구역(앞바다·먼바다) 대표 위치 ──
# 기상청은 바다 구역의 좌표를 따로 주지 않아, 기상청 특보구역 지도(예특보구역 레이어)를 보고 구역 한가운데쯤을 어림잡아 정한 값이다.
# 지도에 '이 부근'을 보여 주기 위한 참고용이며 구역의 정확한 경계·중심이 아니다. 키는 특보구역코드.
SEA_POS = {
    # 동해
    "S1131100": (35.50, 129.50), "S1131200": (36.05, 129.55), "S1131300": (36.85, 129.55),      # 울산·경북남부·경북북부 앞바다
    "S1151100": (38.25, 128.75), "S1151200": (37.80, 129.15), "S1151300": (37.30, 129.35),      # 강원북부·중부·남부 앞바다
    "S1132110": (34.85, 130.40), "S1132120": (34.85, 131.60),                                   # 동해남부 남쪽 안쪽·바깥 먼바다
    "S1132210": (36.40, 130.30), "S1132220": (36.40, 131.90),                                   # 동해남부 북쪽 안쪽·바깥 먼바다
    "S1152010": (38.10, 129.80), "S1152020": (38.10, 131.90),                                   # 동해중부 안쪽·바깥 먼바다
    # 서해
    "S1231100": (35.90, 126.40), "S1231200": (35.50, 126.45), "S1231300": (35.15, 126.25),      # 전북북부·전북남부·전남북부서해 앞바다
    "S1231400": (34.75, 126.00), "S1231500": (34.35, 126.10),                                   # 전남중부·남부서해 앞바다
    "S1251100": (37.65, 126.20), "S1251200": (37.20, 126.40),                                   # 인천·경기북부·남부 앞바다
    "S1251300": (36.85, 126.20), "S1251400": (36.35, 126.35),                                   # 충남북부·남부 앞바다
    "S1232110": (35.15, 125.10), "S1232120": (35.15, 123.40),                                   # 서해남부 북쪽 안쪽·바깥 먼바다
    "S1232210": (33.75, 124.70), "S1232220": (33.30, 123.40),                                   # 서해남부 남쪽 안쪽·바깥 먼바다
    "S1252010": (37.00, 125.10), "S1252020": (37.00, 123.40),                                   # 서해중부 안쪽·바깥 먼바다
    # 남해
    "S1311100": (35.00, 129.15), "S1311200": (34.65, 127.85), "S1311300": (34.65, 128.30),      # 부산·경남서부·경남중부 앞바다
    "S1311400": (34.85, 128.85), "S1321100": (34.25, 126.75), "S1321200": (34.45, 127.40),      # 거제동부·전남서부·전남동부 남해 앞바다
    "S1312010": (33.80, 129.00), "S1312020": (32.10, 129.05),                                   # 남해동부 안쪽·바깥 먼바다
    "S1322100": (33.70, 126.00), "S1322200": (33.80, 127.25),                                   # 남해서부 서쪽·동쪽 먼바다
    # 제주
    "S1323100": (33.75, 126.55), "S1323200": (33.40, 127.00), "S1323300": (33.05, 126.55), "S1323400": (33.40, 126.00),   # 제주도 북·동·남·서부 앞바다
    "S1324020": (32.20, 125.15), "S1324110": (32.95, 126.95), "S1324210": (33.00, 125.50),      # 제주도 남쪽 바깥·남동쪽 안쪽·남서쪽 안쪽 먼바다
}

# ── 기상청 API허브 '특보현황 조회(wrn_now_data_new)': 해제 예고 시점과 예비특보를 얻는다 ──
HUB_NOW_URL = "https://apihub.kma.go.kr/api/typ01/url/wrn_now_data_new.php"
SLOT = {"0259": "새벽(00~03시)", "0559": "새벽(03~06시)", "0859": "아침(06~09시)", "1159": "오전(09~12시)", "1459": "낮(12~15시)",
        "1759": "늦은 오후(15~18시)", "2059": "저녁(18~21시)", "2359": "밤(21~24시)", "1158": "오전(06~12시)", "1758": "오후(12~18시)",
        "0558": "새벽(00~06시)", "2358": "밤(18~24시)", "1458": "오후(12~18시)"}


def parse_hub_now(text: str) -> list[dict]:
    """특보현황 조회 본문 → [{code,name,tm_fc,tm_ef,kind,lvl,cmd,end}, ...]. '#' 로 시작하는 줄은 설명이라 건너뛴다."""
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = [x.strip() for x in line.split(",")]
        if len(f) < 10:
            continue
        rows.append({"code": f[2], "name": f[3], "tm_fc": f[4], "tm_ef": f[5], "kind": f[6], "lvl": f[7], "cmd": f[8], "end": f[9]})
    return rows


def fetch_hub_now(hub_cfg: dict) -> list[dict]:
    key = os.environ.get(hub_cfg.get("api_key_env", "KMA_HUB_KEY"), "")
    if not key:
        raise NotImplementedError("환경변수 KMA_HUB_KEY 가 없습니다 (기상청 API허브 인증키)")
    url = hub_cfg.get("url", HUB_NOW_URL) + "?" + urllib.parse.urlencode({"fe": "f", "tm": "", "disp": 0, "help": 0, "authKey": key})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "jebotalk-alert"}), timeout=20) as r:
        raw = r.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp949", "replace")
    if "#START" not in text:                       # 정상 응답에는 항상 들어 있는 머리말 — 없으면 오류 안내문이다
        raise RuntimeError("기상청 API허브 응답 오류: " + re.sub(r"\s+", " ", text)[:120])
    return parse_hub_now(text)


def hub_extras(rows: list[dict]) -> tuple[dict, list[dict]]:
    """허브 행 → ({(구역코드, 특보종류): 해제 예고 시점}, 예비특보 목록)."""
    end, prelim = {}, []
    for r in rows:
        if r["lvl"] == "예비":
            tm = r["tm_ef"]
            eff = f"{tm[4:6]}/{tm[6:8]} {SLOT.get(tm[8:12], '')}".strip() if len(tm) >= 12 else ""
            prelim.append({"code": r["code"], "area": r["name"], "kind": r["kind"], "tm_fc": int(r["tm_fc"] or 0), "eff": eff})
        elif r["end"]:
            end[(r["code"], r["kind"])] = r["end"]
    prelim.sort(key=lambda d: (d["kind"], d["area"]))
    return end, prelim


def _states(items: list[dict]) -> dict:
    """구역·종류별 지금 상태 {(구역코드, 종류번호): (경보|주의보|None, 마지막 항목)}.

    같은 구역·종류 안에서 시간순으로 마지막 상태를 따른다. 같은 발표 안에서는 해제를 먼저, 발표를 나중에 처리해서
    '경보 해제 + 주의보 발표'처럼 한 번에 바뀌는 경우에도 최종적으로 주의보가 남게 한다. 취소된 특보(cancel=1)는 없던 것으로 본다.
    """
    events = [e for e in items if str(e.get("cancel", "0")) != "1" and str(e.get("command")) in KMA_ACTIVE | KMA_ENDED]
    events.sort(key=lambda e: (str(e.get("tmFc", "")), int(e.get("tmSeq") or 0), str(e.get("command")) in KMA_ACTIVE))
    state: dict = {}
    for e in events:
        try:
            var = int(e["warnVar"])
        except (KeyError, TypeError, ValueError):
            continue
        k = (str(e.get("areaCode", "")), var)
        level = ("경보" if str(e.get("warnStress")) in ("1", "2") else "주의보") if str(e["command"]) in KMA_ACTIVE else None
        state[k] = (level, e)
    return state


def parse_pwncd(items: list[dict]) -> list[tuple[str, str]]:
    """특보코드조회 항목들 → [(키, 특보 이름), ...] (지금 발효 중인 것만)."""
    out = []
    for (area, var), (level, _e) in _states(items).items():
        if level and var in KMA_TYPES:
            key = zone_key(area)
            if key:
                out.append((key, KMA_TYPES[var] + level))
    return out


def _land_pos(key: str) -> tuple[float, float] | None:
    """점수 키(시·군 이름 또는 시도 이름) → 지도에 찍을 위치."""
    loc = regions.resolve(key)
    if loc["lat"] is not None:
        return loc["lat"], loc["lon"]
    pts = [(la, lo) for _n, la, lo in regions.points() if _n.startswith(regions.PROVINCE_SHORT.get(key, key) + " ")]
    if not pts:
        return None
    return round(sum(p[0] for p in pts) / len(pts), 4), round(sum(p[1] for p in pts) / len(pts), 4)


def parse_details(items: list[dict]) -> list[dict]:
    """지금 발효 중인 특보를 구역별로 풀어 쓴 목록 (상단 '공식 특보' 풍선·바다 특보 표시용).
    [{"code": 구역코드, "key": 점수 키, "area": 기상청 구역 이름, "kind": 호우·풍랑 등, "name": "호우주의보",
      "tm_fc": 발표시각, "start": 발효시각, "ref": 참고용(바다 등) 여부, "lat","lon": 바다 구역 대표 위치(있을 때만)}, ...]
    시각은 기상청 원본 숫자(202610191800 = 2026-10-19 18:00)이며, 값이 없으면 0."""
    out = []
    for (area, var), (level, e) in _states(items).items():
        if not level or (var not in KMA_TYPES and var not in KMA_REF_TYPES):
            continue
        ref = var not in KMA_TYPES                      # 풍랑·황사 등: 점수에 쓰지 않고 풍선·지도 표시로만
        land = area.startswith("L")                     # 황사처럼 육상 구역에 내리는 참고용 특보
        key = zone_key(area) if (not ref or land) else None
        if not key and not ref:
            continue
        area_name = str(e.get("areaName") or key or area)
        kind = KMA_TYPES.get(var) or KMA_REF_TYPES[var]
        d = {"code": area, "key": key or area_name, "area": area_name, "kind": kind, "name": kind + level,
             "tm_fc": int(e.get("tmFc") or 0), "start": int(e.get("startTime") or 0), "ref": ref}
        if area in SEA_POS:
            d["lat"], d["lon"] = SEA_POS[area]
        elif ref and land and key:                      # 시·군이면 그 시·군 위치, 시도 단위 구역이면 그 시도 시·군들의 평균 위치
            pos = _land_pos(key)
            if pos:
                d["lat"], d["lon"] = pos
        out.append(d)
    out.sort(key=lambda d: (d["ref"], d["key"], d["name"], d["area"]))
    return out


def _items(body: dict) -> list[dict]:
    """공공데이터포털 JSON 응답에서 항목 목록을 꺼낸다 (결과 코드 확인 포함)."""
    resp = body.get("response", body)
    header = resp.get("header", {})
    code = str(header.get("resultCode", "00"))
    if code not in ("0", "00"):
        if code in ("3", "03"):  # NODATA_ERROR: 조회 기간에 특보가 없음
            return []
        raise RuntimeError(f"기상청 오류 {code}: {header.get('resultMsg', '')}")
    items = (resp.get("body") or {}).get("items") or {}
    items = items.get("item", []) if isinstance(items, dict) else items
    return [items] if isinstance(items, dict) else list(items)


def fetch_kma_items(kma_cfg: dict, start=None, end=None) -> list[dict]:
    """기상청 특보코드조회를 최근 며칠치(또는 start~end 날짜) 받아 항목 목록 그대로 돌려준다."""
    key = os.environ.get(kma_cfg.get("api_key_env", "KMA_API_KEY"), "")
    if not key:
        raise NotImplementedError("기상청 특보: 환경변수 KMA_API_KEY 가 없습니다 (공공데이터포털 인증키)")
    key = urllib.parse.unquote(key)  # '인코딩 키'를 넣었어도 이중 인코딩되지 않게
    today = datetime.now(KST).date()
    days = int(kma_cfg.get("window_days", 7))
    rows = int(kma_cfg.get("num_of_rows", 500))
    base = {**(kma_cfg.get("params") or {}), "serviceKey": key, "dataType": "JSON", "numOfRows": rows,
            "fromTmFc": (start or today - timedelta(days=days)).strftime("%Y%m%d"), "toTmFc": (end or today).strftime("%Y%m%d")}
    items: list[dict] = []
    for page in range(1, int(kma_cfg.get("max_pages", 20)) + 1):
        url = kma_cfg.get("url", "") + "?" + urllib.parse.urlencode({**base, "pageNo": page})
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "jebotalk-alert"}), timeout=20) as r:
            text = r.read().decode("utf-8")
        try:
            body = json.loads(text)
        except json.JSONDecodeError:  # 키 오류 등은 XML 로 온다
            raise RuntimeError("기상청 응답이 JSON 이 아닙니다: " + re.sub(r"\s+", " ", text)[:150]) from None
        got = _items(body)
        items += got
        total = int((body.get("response", body).get("body") or {}).get("totalCount") or 0)
        if not got or len(items) >= total:
            break
    return items


def fetch_kma(kma_cfg: dict) -> list[tuple[str, str]]:
    """기상청 특보코드조회를 받아 [(키, 특보 이름), ...] 로 돌려준다."""
    return parse_pwncd(fetch_kma_items(kma_cfg))
