"""자연재난 공식 정보: 태풍·지진·산사태 예보. 제보와 맞춰 보거나, 상황판 위에 지금 상황으로 띄우는 용도.

  태풍   기상청_태풍정보 조회서비스      (공공데이터포털, KMA_API_KEY)  TyphoonInfoService/getTyphoonInfo
  지진   기상청_지진정보 조회서비스      (공공데이터포털, KMA_API_KEY)  EqkInfoService/getEqkMsg  (조회 기간은 오늘 기준 3일 전까지만 허용)
  산사태 산림청_산사태 예보발령 정보     (공공데이터포털, KMA_API_KEY)  forecastIssueService/forecastIssueList  (심의 승인 후 사용 가능)
같은 공공데이터포털 인증키 하나로 모두 호출한다. 한 곳이 실패해도 나머지와 이전 값은 그대로 두고, 이유만 기록한다.
"""
import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from .external import KST, fetch_news_google, fetch_sms, parse_time

log = logging.getLogger("hazards")

JEJU = (33.5, 126.55)       # 태풍과 한반도의 거리를 가늠하는 기준점 (제주)


def km(lat1, lon1, lat2, lon2) -> float:
    r, p = 6371.0, math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _http_json(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; jebotalk-alert/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:                      # 키 오류는 본문에 이유가 있다
        body = e.read().decode("utf-8", "ignore")
        try:
            h = json.loads(body)["OpenAPI_ServiceResponse"]["cmmMsgHeader"]
            raise RuntimeError(f"{h.get('returnAuthMsg') or h.get('errMsg')} (HTTP {e.code}) — 키가 맞지 않거나, 활용 승인 전이거나, 신청하지 않은 서비스일 수 있음") from None
        except (ValueError, KeyError, TypeError):
            raise RuntimeError(f"HTTP {e.code}") from None


def items_of(body: dict) -> list[dict]:
    """공공데이터포털 JSON 응답의 항목들 (결과 코드 확인 포함). 자료 없음(03)은 빈 목록."""
    resp = body.get("response", body)
    header = resp.get("header", {})
    code = str(header.get("resultCode", "00"))
    if code not in ("0", "00"):
        if code in ("3", "03"):
            return []
        raise RuntimeError(f"결과 코드 {code}: {header.get('resultMsg', '')}")
    items = (resp.get("body") or {}).get("items") or {}
    items = items.get("item", []) if isinstance(items, dict) else items
    return [items] if isinstance(items, dict) else list(items)


def _key(cfg: dict) -> str:
    key = os.environ.get(cfg.get("api_key_env", "KMA_API_KEY"), "")
    if not key:
        raise NotImplementedError("환경변수 KMA_API_KEY 가 없습니다 (공공데이터포털 인증키)")
    return urllib.parse.unquote(key)


def _day(ago: int) -> str:
    return (datetime.now(KST) - timedelta(days=ago)).strftime("%Y%m%d")


# ── 태풍 ──
# 활동 중인 태풍의 통보문에는 늘 '다음 정보는 ○시경에 발표될 예정임'이 들어 있다. 이것이 없고 소멸·종료 표현이 있으면 끝난 태풍이다.
# (실제 소멸 통보문의 정확한 문구는 아직 확인하지 못해, 진행 중인 태풍을 잘못 지우지 않도록 두 조건을 모두 요구한다. 못 거르면 36시간 규칙이 안전망)
_NEXT_INFO = re.compile(r"다음\s*정보는.{0,40}발표")
_ENDED = re.compile(r"소멸\s*(하였|하여|되었|됐|했|함|됨|으로\s*발표)|온대\s*저기압(으로)?\s*변질\s*(되었|되어|됐|하였|함|됨)|"
                    r"(마지막|종료|마칩|마침|마친)|더\s*이상.{0,10}(발표하지|발표되지|발표를\s*하지)")


def typhoon_ended(item: dict) -> bool:
    text = " ".join(str(item.get(k) or "") for k in ("rem", "other", "typLoc"))
    return not _NEXT_INFO.search(text) and bool(_ENDED.search(text))


def parse_typhoons(items: list[dict], now_ms: float, active_hours: float = 36) -> list[dict]:
    """태풍마다 가장 최근 통보문만 남기고, 발표한 지 active_hours 시간 안인 것만 '활동 중'으로 본다."""
    latest: dict = {}
    for i in items:
        try:
            k = int(i["typSeq"])
            order = (str(i["tmFc"]), int(i.get("tmSeq") or 0))
        except (KeyError, TypeError, ValueError):
            continue
        if k not in latest or order > latest[k][0]:
            latest[k] = (order, i)
    out = []
    for k, (_, i) in latest.items():
        issued = parse_time(i.get("tmFc"))
        if issued is None or now_ms - issued > active_hours * 3600000 or typhoon_ended(i):
            continue
        lat, lon = i.get("typLat"), i.get("typLon")
        num = lambda v: v if isinstance(v, (int, float)) else None
        out.append({"no": k, "name": i.get("typName") or "", "en": i.get("typEn") or "", "lat": num(lat), "lon": num(lon),
                    "loc": i.get("typLoc") or "", "dir": i.get("typDir") or "", "speed": num(i.get("typSp")),
                    "pressure": num(i.get("typPs")), "wind": num(i.get("typWs")),
                    # 강풍반경(초속 15m 이상 / 25m 이상, km): [긴 쪽, 짧은 쪽, 긴 쪽 방향]
                    "r15": [num(i.get("typ15")), num(i.get("typ15er")), i.get("typ15ed")],
                    "r25": [num(i.get("typ25")), num(i.get("typ25er")), i.get("typ25ed")],
                    "obs_at": parse_time(i.get("typTm")), "issued_at": issued, "rem": str(i.get("rem") or "").strip("|").strip(),
                    "img": i.get("img") or "",
                    "to_jeju_km": round(km(lat, lon, *JEJU)) if num(lat) is not None and num(lon) is not None else None})
    return sorted(out, key=lambda t: t["no"])


def fetch_typhoons(cfg: dict, now_ms: float) -> list[dict]:
    q = {"serviceKey": _key(cfg), "pageNo": 1, "numOfRows": 100, "dataType": "JSON", "fromTmFc": _day(3), "toTmFc": _day(0)}
    url = cfg.get("url", "https://apis.data.go.kr/1360000/TyphoonInfoService/getTyphoonInfo") + "?" + urllib.parse.urlencode(q)
    return parse_typhoons(items_of(_http_json(url)), now_ms, float(cfg.get("active_hours", 36)))


# ── 지진 ──
def parse_quakes(items: list[dict]) -> list[dict]:
    out = []
    for i in items:
        at = parse_time(i.get("tmEqk"))
        if at is None:
            continue
        rem = str(i.get("rem") or "")
        foreign = str(i.get("fcTp")) == "2" or "국내영향없음" in rem.replace(" ", "") or "USGS" in rem
        out.append({"at": at, "lat": i.get("lat"), "lon": i.get("lon"), "loc": i.get("loc") or "", "mag": i.get("mt"),
                    "intensity": str(i.get("inT") or "").strip(), "depth": i.get("dep"), "foreign": foreign,
                    "rem": rem, "img": i.get("img") or "", "key": f"{i.get('tmEqk')}-{i.get('tmSeq')}"})
    return sorted(out, key=lambda q: -q["at"])


def fetch_quakes(cfg: dict, now_ms: float) -> list[dict]:
    days = min(int(cfg.get("lookback_days", 2)), 3)          # 이 서비스는 오늘 기준 3일 전까지만 조회된다
    q = {"serviceKey": _key(cfg), "pageNo": 1, "numOfRows": 100, "dataType": "JSON", "fromTmFc": _day(days), "toTmFc": _day(0)}
    url = cfg.get("url", "https://apis.data.go.kr/1360000/EqkInfoService/getEqkMsg") + "?" + urllib.parse.urlencode(q)
    return parse_quakes(items_of(_http_json(url)))


# ── 산사태 예보 ──
def parse_landslide(items: list[dict]) -> list[dict]:
    """기관(시군구)마다 가장 최근 발령일의 상태가 '발령'인 것만 (발령 → 해제 순서를 따른다)"""
    latest: dict = {}
    for i in items:
        org = str(i.get("ocrnFrcstIssuInsttNm") or "").strip()
        if not org:
            continue
        d = str(i.get("frstFrcstIssuDt") or "")
        if org not in latest or d >= latest[org][0]:
            latest[org] = (d, i)
    return sorted(({"org": org, "kind": str(i.get("frcstIssuKindNm") or ""), "date": d} for org, (d, i) in latest.items()
                   if str(i.get("frcstIssuStts") or "").strip() == "발령"), key=lambda x: x["org"])


def parse_landslide_safety(items: list[dict], now_ms: float, max_age_h: float = 72) -> list[dict]:
    """재난안전데이터 공유플랫폼 '산림청_산사태_예보정보'(DSSP-IF-00734): 기관(시군구)마다 가장 최근 기록이 '발령'인 것.
    '해제'·'자동해제'가 나오면 끝난 것. 오래전에 발령만 있고 해제 기록이 없는 자료가 많아(2024년 것 등) 발령 후 max_age_h 시간이 지나면 빼 둔다."""
    latest: dict = {}
    for i in items:
        org = str(i.get("OCRN_FRCST_APNT_INST_NM") or "").strip()
        d = str(i.get("FRCST_APNT_DT") or "")
        if org and (org not in latest or d >= latest[org][0]):
            latest[org] = (d, i)
    out = []
    for org, (d, i) in latest.items():
        if str(i.get("FRCST_APNT_STTS") or "").strip() != "발령":
            continue
        at = parse_time(d)
        if at is not None and now_ms - at > max_age_h * 3600000:
            continue
        out.append({"org": org, "kind": str(i.get("FRCST_APNT_KND_CD_NM") or ""), "date": d})
    return sorted(out, key=lambda x: x["org"])


def fetch_landslide_safety(cfg: dict, now_ms: float) -> list[dict]:
    key = _key(cfg)
    rows, page = [], 1
    while page <= 5:
        b = _http_json(cfg.get("url", "https://www.safetydata.go.kr/V2/api/DSSP-IF-00734") + "?" + urllib.parse.urlencode(
            {"serviceKey": key, "returnType": "json", "numOfRows": 500, "pageNo": page}))
        h = (b.get("header") or {}) if isinstance(b, dict) else {}
        if str(h.get("resultCode", "00")) not in ("0", "00"):
            raise RuntimeError(f"재난안전데이터 오류 {h.get('resultCode')}: {h.get('errorMsg') or h.get('resultMsg')}")
        got = b.get("body") or []
        rows += got
        if not got or len(rows) >= int(b.get("totalCount") or 0):
            break
        page += 1
    return parse_landslide_safety(rows, now_ms, float(cfg.get("max_age_hours", 72)))


def fetch_landslide(cfg: dict, now_ms: float) -> list[dict]:
    if cfg.get("provider") == "safetydata":
        return fetch_landslide_safety(cfg, now_ms)
    q = {"serviceKey": _key(cfg), "pageNo": 1, "numOfRows": 500, "_type": "json"}
    url = cfg.get("url", "https://apis.data.go.kr/1400000/forecastIssueService/forecastIssueList") + "?" + urllib.parse.urlencode(q)
    return parse_landslide(items_of(_http_json(url)))


# ── 적설 (기상청 API허브 kma_snow1.php, 키 KMA_HUB_KEY) ──
def _http_bytes(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; jebotalk-alert/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        try:
            msg = json.loads(body)["result"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = ""
        raise RuntimeError(f"HTTP {e.code} {msg}".strip()) from None


def parse_snow(raw) -> tuple[str | None, list[dict]]:
    """적설관측 응답(EUC-KR 텍스트, 쉼표로 나뉨: 시각, 지점번호, 지점명, 경도, 위도, 특성, 적설cm) → (관측시각, 지점들). 관측 없음은 None."""
    if isinstance(raw, bytes):
        for enc in ("utf-8", "euc-kr"):
            try:
                raw = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raw = raw.decode("euc-kr", "ignore")
    obs, rows = None, []
    for line in raw.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        p = [x.strip() for x in line.split(",")]
        if len(p) < 7 or not p[1].isdigit():
            continue
        try:
            lon, lat, sd = float(p[3]), float(p[4]), float(p[6])
        except ValueError:
            continue
        obs = obs or p[0]
        rows.append({"stn": int(p[1]), "name": p[2], "lat": lat, "lon": lon, "sd": None if sd < -5 else sd})
    return obs, rows


def fetch_snow(cfg: dict, now_ms: float) -> dict:
    """전국 적설(눈 쌓인 깊이)과 24시간 신적설(새로 내린 눈)을 받아, 눈이 있는 지점만 남긴다 (눈 없는 지점까지 보내면 화면에 계속 보낼 양이 커진다)"""
    key = os.environ.get(cfg.get("api_key_env", "KMA_HUB_KEY"), "")
    if not key:
        raise NotImplementedError("환경변수 KMA_HUB_KEY 가 없습니다 (기상청 API허브 인증키)")
    base = cfg.get("url", "https://apihub.kma.go.kr/api/typ01/url/kma_snow1.php")
    got, raw_tot = {}, b""
    for kind in ("tot", "24h", "3hr"):
        q = urllib.parse.urlencode({"sd": kind, "snow": 2, "help": 0, "authKey": key})
        try:
            raw = _http_bytes(base + "?" + q)
            if kind == "tot":
                raw_tot = raw
            got[kind] = parse_snow(raw)
        except Exception:
            if kind == "tot":
                raise
            got[kind] = (None, [])              # 3시간 신적설은 보조 자료: 못 받아도 나머지로 계속
    obs, tot = got["tot"]
    if not tot:
        from .weather import hub_empty_hint
        raise RuntimeError("적설 응답에서 관측값을 읽지 못함: " + hub_empty_hint(raw_tot.decode("euc-kr", "ignore")))
    new24 = {r["stn"]: r["sd"] for r in got["24h"][1]}
    new3 = {r["stn"]: r["sd"] for r in got["3hr"][1]}
    min_cm = float(cfg.get("min_cm", 0))
    big_cm = float(cfg.get("trust_cm", 1.0))    # 쌓인 눈이 이 값 이상이면 새 눈 기록이 없어도 믿는다 (며칠 전에 내려 쌓여 있는 눈)
    stations = []
    for r in tot:
        n24, n3 = new24.get(r["stn"]), new3.get(r["stn"])
        sd, fresh = r["sd"] or 0, max(n24 or 0, n3 or 0)
        # 0.1~0.9cm 처럼 아주 적게 쌓인 눈이 '새로 내린 눈' 기록 없이 혼자 잡히면 서리·습기 오작동으로 본다 (기상청 신적설 관측과 맞는 것만 인정)
        if max(sd, fresh) >= max(min_cm, 0.1) and (sd >= big_cm or fresh > 0):
            stations.append({"stn": r["stn"], "name": r["name"], "lat": r["lat"], "lon": r["lon"], "sd": r["sd"], "sd24": n24, "sd3": n3})
    return {"obs": obs, "total": len(tot), "max": max([r["sd"] or 0 for r in tot] + [0]), "stations": stations}


# ── 산불 감시: 재난문자(CBS)와 언론 ──
# 산불 상황 자체는 상황실의 전용 시스템이 보므로, 여기서는 '문자가 나갔는가 / 기사가 나왔는가'만 보여 준다.
# 예방 당부("소각을 삼가 주세요")는 발생이 아니므로 뺀다: 발생·연기·진화·확산·대피 같은 말이 있을 때만 센다.
FIRE_SMS_OCC = re.compile(r"(산불|화재).{0,10}(발생|연기|진화|확산|번지|번져|대피)|연기\s?발생|대피|불길|주불|잔불|위기경보")
FIRE_NEWS_OCC = re.compile(r"속보|대형\s?산불|초대형|대응\s?[123]단계|산불\s?[123]단계|(확산|번지|번져|번지고|진행|진화|불길|연소)\s?(중|되고|하고)|확산세|급속|걷잡|대피|헬기\s?\d*대?\s?투입|진화율|진화에 총력|사망|인명|주택\s?(피해|소실)|민가|재발화")   # 지금 크게 번지거나 진행 중인 큰 산불·속보만
FIRE_NEWS_NOT = re.compile(r"방지|통제|입산|복원|복구|대비|예방|점검|훈련|캠페인|지원|피해지|조성|기금|성금|재판|판결")   # 지난 산불의 뒷수습·예방 홍보 기사


# 해외 산불 기사: 이 상황판은 국내 상황을 보는 곳이라 칩에 올리지 않는다
FIRE_NEWS_FOREIGN = re.compile(
    r"미국|캘리포니아|로스앤젤레스|하와이|알래스카|캐나다|멕시코|브라질|아마존|칠레|아르헨티나|호주|오스트레일리아|뉴질랜드|"
    r"그리스|튀르키예|터키|스페인|포르투갈|이탈리아|프랑스|독일|영국|러시아|시베리아|유럽|북미|남미|아프리카|"
    r"일본|중국|몽골|인도네시아|인니|프라보워|말레이시아|싱가포르|동남아|이스라엘|레바논|이란|인도(?!네시아)|태국|베트남|필리핀|"
    r"트럼프|바이든|LA|CNN|AP통신|로이터")


def is_fire_sms(m: dict) -> bool:
    return ("산불" in m["kind"] or "산불" in m["text"]) and bool(FIRE_SMS_OCC.search(m["text"]))


def fetch_wildfire(cfg: dict, now_ms: float) -> dict:
    """전국 산불 재난문자(6시간 안)와 산불 기사(구글 뉴스, 3시간 안). 둘 중 하나만 실패해도 나머지는 보여 준다."""
    out = {"sms": [], "news": [], "sms_error": None, "news_error": None}
    since = datetime.fromtimestamp(now_ms / 1000 - 86400, KST)
    try:
        msgs = fetch_sms({**cfg.get("sms", {}), "max_pages": int(cfg.get("sms", {}).get("max_pages", 8))}, None, since)
        out["all_sms"] = msgs            # 전국 문자 전체: 화면에는 보내지 않고 통계 보고서용 기록에만 쓴다 (Hazards.refresh 가 떼어 낸다)
        out["sms"] = sorted(({"at": m["at"], "regions": m["regions"][:120], "step": m["step"], "kind": m["kind"], "text": m["text"][:300]}
                             for m in msgs if is_fire_sms(m) and now_ms - m["at"] <= 6 * 3600000), key=lambda x: -x["at"])[:12]
    except NotImplementedError as e:
        out["sms_error"] = str(e)
    except Exception as e:
        out["sms_error"] = f"{type(e).__name__}: {e}"
    try:
        items = fetch_news_google({"google_when": "6h", "display": 20}, "산불")
        seen, news = set(), []
        for i in sorted(items, key=lambda i: -i["at"]):
            if now_ms - i["at"] > 3 * 3600000 or "산불" not in i["title"] or not FIRE_NEWS_OCC.search(i["title"]) or FIRE_NEWS_NOT.search(i["title"]) or FIRE_NEWS_FOREIGN.search(i["title"]) or i["title"] in seen:
                continue
            seen.add(i["title"])
            news.append({"title": i["title"], "at": i["at"], "source": i.get("source", ""), "link": i.get("link", "")})
        out["news"] = news[:10]
    except Exception as e:
        out["news_error"] = f"{type(e).__name__}: {e}"
    if out["sms_error"] and out["news_error"]:
        raise RuntimeError(f"재난문자: {out['sms_error']} / 기사: {out['news_error']}")
    return out


SOURCES = {"typhoon": ("typhoons", fetch_typhoons, "태풍"), "quake": ("quakes", fetch_quakes, "지진"),
           "landslide": ("landslides", fetch_landslide, "산사태"), "snow": ("snow", fetch_snow, "적설"),
           "wildfire": ("wildfire", fetch_wildfire, "산불 감시")}
EMPTY = {"snow": {"obs": None, "total": 0, "max": 0, "stations": []},
         "wildfire": {"sms": [], "news": [], "sms_error": None, "news_error": None}}
DEFAULT_KEY_ENV = {"snow": "KMA_HUB_KEY", "wildfire": "SAFETYDATA_KEY"}   # 정보마다 쓰는 키가 다르다 (태풍·지진·산사태는 KMA_API_KEY)


class Hazards:
    def __init__(self, cfg: dict):
        self.cfg = cfg.get("hazards", {})
        self.enabled = bool(self.cfg.get("enabled", False))
        self.data = {v[0]: EMPTY.get(k, []) for k, v in SOURCES.items()}
        self.sms_seen: list[dict] = []             # 산불 감시가 받아 온 전국 재난문자 (기록한 뒤 서비스가 비운다)
        self.status = {k: {"enabled": self.enabled and bool(self.cfg.get(k, {}).get("enabled", True)), "ok": None,
                           "last_success": None, "last_error": None, "nokey": False, "checked_at": 0} for k in SOURCES}
        for k, st in self.status.items():          # 키 이름은 정보마다 다를 수 있다 (적설만 API허브 키)
            env = self.cfg.get(k, {}).get("api_key_env") or DEFAULT_KEY_ENV.get(k) or self.cfg.get("api_key_env", "KMA_API_KEY")
            if st["enabled"] and not os.environ.get(env):
                st["nokey"] = True

    @property
    def refresh_sec(self) -> int:
        return int(self.cfg.get("refresh_sec", 60))

    def refresh(self, now_ms: float | None = None) -> bool:
        """각 정보를 자기 주기(source.refresh_sec)마다 다시 받는다. 바뀐 것이 있으면 True."""
        now_ms = now_ms or time.time() * 1000
        changed = False
        for name, (field, fetch, label) in SOURCES.items():
            st, scfg = self.status[name], self.cfg.get(name, {})
            wait = float(scfg.get("refresh_sec", 300))
            if st["ok"] is False and not st["nokey"]:          # 실패했으면 다음 주기를 기다리지 않고 곧 다시 시도한다 (일시적인 연결 끊김이 20분씩 이어지지 않게)
                wait = min(wait, float(self.cfg.get("retry_sec", 120)))
            if not st["enabled"] or now_ms - st["checked_at"] < wait * 1000:
                continue
            st["checked_at"] = now_ms
            try:
                base = {} if name in DEFAULT_KEY_ENV else {k: v for k, v in self.cfg.items() if k == "api_key_env"}
                new = fetch({**base, **scfg}, now_ms)
            except NotImplementedError as e:
                st.update(ok=False, nokey=True, last_error=str(e))
                continue
            except Exception as e:                           # 네트워크·승인 대기·형식 오류: 이전 값을 지우지 않는다
                st.update(ok=False, nokey=False, last_error=f"{type(e).__name__}: {e}")
                log.warning("%s 정보 갱신 실패: %s", label, e)
                continue
            st.update(ok=True, nokey=False, last_success=now_ms, last_error=None)
            if isinstance(new, dict) and "all_sms" in new:
                self.sms_seen = new.pop("all_sms") or []
            if new != self.data[field]:
                self.data[field] = new
                changed = True
        return changed

    def summary(self) -> dict:
        return {**self.data, "status": self.status}
