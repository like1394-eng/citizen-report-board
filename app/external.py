"""사건 알림의 외부 확인.

제보 한 건만으로는 사실인지 알 수 없으므로, 공개된 외부 자료에 같은 일이 나와 있는지 사건 카드에 붙여 준다.
  1. 긴급재난문자 (행정안전부, 재난안전데이터 공유플랫폼 DSSP-IF-00247): 이미 공식 발송된 문자가 있으면 '공식 발령됨'
  2. 뉴스 검색 (네이버 검색 API): 같은 지역·같은 종류의 기사가 최근에 올라왔는지
이것은 담당자가 판단할 근거일 뿐 사실 여부를 자동으로 결정하지 않는다 (자료에 없다고 오보는 아님).
키가 없거나 호출이 실패해도 상황판은 그대로 돌고, 사건 카드에 '키 없음'·'조회 실패'만 표시한다.
"""
import html
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

log = logging.getLogger("external")
KST = timezone(timedelta(hours=9))

# 재난문자의 재해구분(DST_SE_NM) → 우리 사건 유형
SMS_KIND = {"화재": "화재", "산불": "화재", "폭발": "폭발", "붕괴": "붕괴", "교통": "교통사고", "교통사고": "교통사고",
            "교통통제": "교통사고", "정전": "정전단수통신", "수도": "정전단수통신", "통신": "정전단수통신",
            "에너지": "정전단수통신", "환경오염사고": "가스화학누출", "테러": "인명사고"}
# 문자 본문·기사 제목에서 이 유형임을 알려 주는 말 (첫 단어는 뉴스 검색어로도 쓴다)
WORDS = {"화재": ["화재", "불이", "산불", "불길", "연기"], "폭발": ["폭발"], "붕괴": ["붕괴", "무너", "싱크홀"],
         "교통사고": ["교통사고", "추돌", "충돌", "전복", "탈선", "사고"], "가스화학누출": ["가스", "누출", "유출", "화학"],
         "정전단수통신": ["정전", "단수", "통신", "먹통", "장애"], "인명사고": ["사망", "사고", "부상", "흉기"],
         "다중운집": ["압사", "인파", "운집"]}
# 시도 이름은 바뀐 적이 있어(예: 전남광주통합특별시) 줄임말로 맞춰 본다
_PROV = [("서울특별시", "서울"), ("부산광역시", "부산"), ("대구광역시", "대구"), ("인천광역시", "인천"), ("광주광역시", "광주"),
         ("대전광역시", "대전"), ("울산광역시", "울산"), ("세종특별자치시", "세종"), ("경기도", "경기"), ("강원특별자치도", "강원"),
         ("강원도", "강원"), ("충청북도", "충북"), ("충청남도", "충남"), ("전북특별자치도", "전북"), ("전라북도", "전북"),
         ("전남광주통합특별시", "전남"), ("전라남도", "전남"), ("경상북도", "경북"), ("경상남도", "경남"), ("제주특별자치도", "제주")]


def short_prov(text: str) -> str:
    for full, short in _PROV:
        text = text.replace(full, short)
    return text


def _http_json(url: str, headers: dict | None = None, timeout: int = 20):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _rows(obj, key: str) -> list[dict]:
    """응답 어디에 있든 key 를 가진 항목들을 찾는다 (응답 감싸는 방식이 달라도 읽히게)."""
    if isinstance(obj, list):
        out = []
        for x in obj:
            out += _rows(x, key)
        return out
    if isinstance(obj, dict):
        if key in obj:
            return [obj]
        out = []
        for v in obj.values():
            out += _rows(v, key)
        return out
    return []


def _find(obj, names: tuple):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in names and not isinstance(v, (dict, list)):
                return v
        for v in obj.values():
            r = _find(v, names)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, names)
            if r is not None:
                return r
    return None


def parse_time(s) -> float | None:
    """'2026/10/20 21:30:05', '2026-10-20 21:30:05.0', '20261020213005' 등 → epoch ms (한국 시각)"""
    d = re.sub(r"\D", "", str(s or ""))[:14]
    if len(d) < 8:
        return None
    d = d.ljust(14, "0")
    try:
        return datetime.strptime(d, "%Y%m%d%H%M%S").replace(tzinfo=KST).timestamp() * 1000
    except ValueError:
        return None


# ── 긴급재난문자 ──
def parse_sms(body) -> list[dict]:
    out = []
    for r in _rows(body, "MSG_CN"):
        at = parse_time(r.get("CRT_DT") or r.get("REG_YMD"))
        if at is None:
            continue
        out.append({"sn": str(r.get("SN", "")), "at": at, "text": str(r.get("MSG_CN") or ""),
                    "regions": str(r.get("RCPTN_RGN_NM") or ""), "step": str(r.get("EMRG_STEP_NM") or ""),
                    "kind": str(r.get("DST_SE_NM") or "")})
    return out


def fetch_sms(cfg: dict, province: str | None, since: datetime) -> list[dict]:
    """긴급재난문자. province 가 없으면 전국. 서버는 문자를 **오래된 것부터** 돌려주므로, 건수가 많으면 마지막 쪽들(가장 새 문자)을 읽는다."""
    key = os.environ.get(cfg.get("api_key_env", "SAFETYDATA_KEY"), "")
    if not key:
        raise NotImplementedError("긴급재난문자: 환경변수 SAFETYDATA_KEY 가 없습니다 (재난안전데이터 공유플랫폼 서비스키)")
    key = urllib.parse.unquote(key)
    per, max_pages = 100, int(cfg.get("max_pages", 5))
    url = cfg.get("url", "https://www.safetydata.go.kr/V2/api/DSSP-IF-00247")

    def page(n: int):
        q = {"serviceKey": key, "returnType": "json", "numOfRows": per, "pageNo": n, "crtDt": since.strftime("%Y%m%d")}
        if province:
            q["rgnNm"] = province
        return _http_json(url + "?" + urllib.parse.urlencode(q))

    first = page(1)
    rows = parse_sms(first)
    if not rows:
        code = _find(first, ("resultCode", "RESULT_CODE", "errorCode", "code"))
        msg = _find(first, ("resultMsg", "RESULT_MSG", "errorMessage", "message", "msg"))
        if code not in (None, "00", "0", 0, 200, "200", "INFO-000", "NORMAL_CODE") and "NORMAL" not in str(msg).upper():
            raise RuntimeError(f"재난안전데이터 오류 {code}: {msg}")
        return []
    try:
        total = int(_find(first, ("totalCount", "TOTAL_COUNT")) or 0)
    except (TypeError, ValueError):
        total = 0
    if total > per:
        last = -(-total // per)
        for n in range(max(2, last - max_pages + 1), last + 1):          # 가장 새 문자가 있는 마지막 쪽들
            rows += parse_sms(page(n))
        if last - max_pages + 1 > 1:                                      # 앞쪽(오래된 것)은 건너뛰었으므로 첫 쪽은 버린다
            rows = rows[len(parse_sms(first)):]
    elif len(rows) == per:                                                # 전체 건수를 모르면 앞에서부터 읽는다
        for n in range(2, max_pages + 1):
            got = parse_sms(page(n))
            rows += got
            if len(got) < per:
                break
    return rows


def region_level(inc: dict, rcptn: str) -> str | None:
    """문자 수신 지역이 이 사건의 지역을 포함하는가. '시군구'(그 시·군·구가 명시) / '시도'(시도 전체) / None"""
    sp = short_prov(inc.get("province") or "")
    parts = inc["region"].split(" ", 1)
    city = parts[1] if len(parts) > 1 else ""
    for seg in re.split(r"[,;/\n]", rcptn):
        s = short_prov(seg).strip()
        if sp and sp in s:
            rest = s.replace(sp, "").strip()
            if city and city in rest:
                return "시군구"
            if not rest or rest in ("전체", "전 지역", "전지역", "일원"):
                return "시도"
    return None


def sms_matches(inc: dict, msgs: list[dict], lead_min: float = 60) -> list[dict]:
    """사건과 같은 지역·같은 종류로 보이는 공식 문자. 사건의 첫 제보 lead_min 분 전부터의 문자만 본다."""
    out = []
    for m in msgs:
        if m["at"] < inc["first_at"] - lead_min * 60000:
            continue
        lvl = region_level(inc, m["regions"])
        if not lvl:
            continue
        kind = SMS_KIND.get(m["kind"])
        words = WORDS.get(inc["type"], [])
        if kind != inc["type"] and not (kind is None and any(w in m["text"] for w in words)):
            continue
        out.append({"at": m["at"], "step": m["step"], "kind": m["kind"], "level": lvl, "text": m["text"][:160]})
    return sorted(out, key=lambda x: -x["at"])[:3]


# ── 뉴스 검색 ──
def parse_news(body) -> list[dict]:
    out = []
    for r in _rows(body, "title"):
        try:
            at = parsedate_to_datetime(r.get("pubDate", "")).timestamp() * 1000
        except (TypeError, ValueError):
            continue
        clean = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(str(s or "")))).strip()
        out.append({"title": clean(r.get("title")), "desc": clean(r.get("description")),
                    "link": r.get("originallink") or r.get("link") or "", "at": at})
    return out


def news_query(inc: dict) -> str:
    parts = inc["region"].split(" ", 1)
    word = "산불" if inc.get("wildfire") else WORDS.get(inc["type"], [inc["type"]])[0]     # 산불로 보이는 화재는 '산불'로 검색
    return f"{parts[0]} {parts[1] if len(parts) > 1 else ''} {word}".replace("  ", " ")


def _naver_keys(cfg: dict) -> tuple[str, str]:
    return (os.environ.get(cfg.get("client_id_env", "NAVER_CLIENT_ID"), ""),
            os.environ.get(cfg.get("client_secret_env", "NAVER_CLIENT_SECRET"), ""))


def news_provider(cfg: dict) -> str:
    """뉴스 검색 방식. auto: 네이버 키가 있으면 네이버, 없으면 구글 뉴스(키 필요 없음)"""
    p = cfg.get("provider", "auto")
    if p == "auto":
        return "naver" if all(_naver_keys(cfg)) else "google"
    return p if p in ("naver", "google") else "google"


def _http_text(url: str, headers: dict | None = None, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0 (compatible; jebotalk-alert/1.0)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_google_news(xml_bytes: bytes) -> list[dict]:
    """구글 뉴스 RSS → 기사 목록. 제목 끝의 ' - 언론사'는 따로 뗀다."""
    out = []
    root = ET.fromstring(xml_bytes)
    for it in root.findall("./channel/item"):
        try:
            at = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp() * 1000
        except (TypeError, ValueError):
            continue
        title = re.sub(r"\s+", " ", html.unescape(it.findtext("title") or "")).strip()
        src = (it.findtext("source") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        out.append({"title": title, "desc": "", "link": it.findtext("link") or "", "at": at, "source": src})
    return out


def fetch_news_google(cfg: dict, query: str) -> list[dict]:
    q = urllib.parse.urlencode({"q": query + " when:" + str(cfg.get("google_when", "1d")), "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
    url = "https://news.google.com/rss/search?" + q
    try:
        text = _http_text(url)
    except OSError:                                    # 구글이 가끔 일시적으로 404·접속 오류를 내므로 한 번 더 시도
        time.sleep(1.5)
        text = _http_text(url)
    return parse_google_news(text)[: int(cfg.get("display", 20)) * 2]


def fetch_news(cfg: dict, query: str) -> list[dict]:
    if news_provider(cfg) == "google":
        return fetch_news_google(cfg, query)
    cid, sec = _naver_keys(cfg)
    if not cid or not sec:
        raise NotImplementedError("뉴스 검색: 환경변수 NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 이 없습니다 (네이버 개발자센터)")
    q = urllib.parse.urlencode({"query": query, "display": int(cfg.get("display", 20)), "sort": "date"})
    body = _http_json(cfg.get("url", "https://openapi.naver.com/v1/search/news.json") + "?" + q,
                      {"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": sec})
    if isinstance(body, dict) and body.get("errorCode"):
        raise RuntimeError(f"네이버 오류 {body.get('errorCode')}: {body.get('errorMessage', '')}")
    return parse_news(body)


# 이 상황판은 '방금·최근 발생한 일'을 알아차리게 하는 용도다. 뒷수습·행정 처리·예방 홍보·일상 기사는 확인 근거에서 뺀다
NEWS_AFTERMATH = re.compile(r"복구|복원|지원금|지원\s?(나선|한다|해|키로|사업)|성금|기부|모금|후원|봉사|위로|전달|이재민|재판|판결|예방|점검|훈련|캠페인|대비|교육|홍보|자율방재|안전\s?문화|"
                            r"협약|간담회|회의|방문|추진|조례|예산|개최|선정|공모|사업|감사|표창|인터뷰|르포|기획")
# 지금 일어난 일을 알리는 말 (제목에 이런 말이 하나도 없으면 사건 보도로 보지 않는다)
NEWS_OCCURRENCE = re.compile(r"발생|속보|긴급|사망|숨져|숨진|부상|다쳐|다친|대피|진화|불길|연기|출동|폭발|붕괴|추돌|전복|누출|유출|정전|단수|고립|실종|구조|통제|"
                             r"화재로|사고로|불이|난 불|충돌|덮쳐|무너|매몰|침수|넘쳐|흔들|대형|중상|경상|사상자|인명")


def news_matches(inc: dict, items: list[dict], lead_min: float = 60, now_ms: float | None = None, max_age_min: float = 180) -> list[dict]:
    """사건 첫 제보 lead_min 분 전 이후, 그리고 now_ms 기준 max_age_min 분 안에 나온 기사 중,
    제목이나 요약에 같은 종류를 가리키는 말이 있고 '지금 일어난 일'을 알리는 말이 있으며 뒷수습·홍보 기사가 아닌 것"""
    words = WORDS.get(inc["type"], [inc["type"]])
    out = [i for i in items if i["at"] >= inc["first_at"] - lead_min * 60000 and (now_ms is None or now_ms - i["at"] <= max_age_min * 60000)
           and any(w in i["title"] + " " + i["desc"] for w in words)
           and not NEWS_AFTERMATH.search(i["title"]) and NEWS_OCCURRENCE.search(i["title"])]
    return sorted(out, key=lambda x: -x["at"])


# ── 도로 돌발상황 (국토교통부 돌발상황정보 → 재난안전데이터 공유플랫폼 DSSP-IF-20620, 갱신 1시간) ──
# 사건 유형별로 돌발상황 안에서 찾을 말
TRAFFIC_WORDS = {"교통사고": ["사고", "추돌", "전복", "역주행", "낙하물", "차량화재"], "화재": ["화재"], "폭발": ["폭발", "화재"],
                 "붕괴": ["붕괴", "낙석", "산사태", "침하", "재해"], "가스화학누출": ["누출", "유출", "화학"], "인명사고": ["사고"]}


# 사건 확인에 쓰지 않는 돌발상황 종류: 공사(전체 457건 중 401건)와 이벤트·홍보 안내
TRAFFIC_SKIP_TYPES = {"공사"}
TRAFFIC_SKIP_SUBS = {"이벤트/홍보", "작업", "시설물보수작업", "도로포장"}


def _km(lat1, lon1, lat2, lon2) -> float:
    import math
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def parse_traffic(body) -> list[dict]:
    out = []
    for r in _rows(body, "EVNT_TYPE"):
        try:
            lat, lon = float(r.get("LAT_CRTS")), float(r.get("LOT_CRTS"))
        except (TypeError, ValueError):
            continue
        out.append({"type": str(r.get("EVNT_TYPE") or ""), "sub": str(r.get("EVNT_SPCS_TYPE") or ""), "road": str(r.get("ROAD_NM") or ""),
                    "no": str(r.get("ROAD_NO") or ""), "dir": str(r.get("ROAD_DRTN_TYPE") or ""), "ctrl": str(r.get("SHTOT_CNTRL_TYPE") or ""),
                    "lane": str(r.get("SHTOT_LANE") or ""), "text": str(r.get("UNEXPACCID_CN") or ""),
                    "at": parse_time(r.get("OCRN_DT")), "end": parse_time(r.get("END_DT")), "lat": lat, "lon": lon})
    return out


def fetch_traffic(cfg: dict) -> list[dict]:
    key = os.environ.get(cfg.get("api_key_env", "SAFETYDATA_KEY"), "")
    if not key:
        raise NotImplementedError("도로 돌발상황: 환경변수 SAFETYDATA_KEY 가 없습니다 (재난안전데이터 공유플랫폼 서비스키)")
    key = urllib.parse.unquote(key)
    rows, per = [], int(cfg.get("num_of_rows", 500))
    for page in range(1, int(cfg.get("max_pages", 6)) + 1):
        q = {"serviceKey": key, "returnType": "json", "numOfRows": per, "pageNo": page}
        body = _http_json(cfg.get("url", "https://www.safetydata.go.kr/V2/api/DSSP-IF-20620") + "?" + urllib.parse.urlencode(q))
        got = parse_traffic(body)
        if not got:
            if page == 1:
                h = body.get("header") if isinstance(body, dict) else None
                if h and str(h.get("resultCode")) not in ("00", "0", "None"):
                    raise RuntimeError(f"서비스 접근거부 또는 오류 {h.get('resultCode')}: {h.get('errorMsg') or h.get('resultMsg')} (서비스키가 맞지 않거나 이용 승인 전일 수 있음)")
            break
        rows += got
        if len(got) < per:
            break
    return rows


def traffic_matches(inc: dict, events: list[dict], now_ms: float, radius_km: float = 20, lead_min: float = 180) -> list[dict]:
    """사건 근처(radius_km)에서 아직 끝나지 않은, 같은 종류의 도로 돌발상황. 가까운 순."""
    words = TRAFFIC_WORDS.get(inc["type"])
    if not words or inc.get("lat") is None or inc.get("lon") is None:
        return []
    out = []
    for e in events:
        if e["type"] in TRAFFIC_SKIP_TYPES or e["sub"] in TRAFFIC_SKIP_SUBS:     # 도로 공사·행사 안내에 '사고' 같은 말이 우연히 들어 있어도 사건 확인 근거가 아니다
            continue
        if e["end"] is not None and e["end"] < now_ms:
            continue
        if e["at"] is not None and e["at"] < inc["first_at"] - lead_min * 60000:
            continue
        if not any(w in e["type"] + e["sub"] + e["text"] for w in words):
            continue
        d = _km(inc["lat"], inc["lon"], e["lat"], e["lon"])
        if d <= radius_km:
            out.append({"road": (e["road"] + (" " + e["dir"] if e["dir"] else "")).strip(), "type": e["type"], "sub": e["sub"], "ctrl": e["ctrl"],
                        "text": e["text"][:120], "at": e["at"], "km": round(d, 1)})
    return sorted(out, key=lambda x: x["km"])[:3]


class External:
    def __init__(self, cfg: dict):
        self.cfg = cfg.get("external_check", {})
        self.sms_cfg = self.cfg.get("sms", {})
        self.news_cfg = self.cfg.get("news", {})
        self.enabled = bool(self.cfg.get("enabled", False))
        self.sms_on = self.enabled and bool(self.sms_cfg.get("enabled", True))
        self.news_on = self.enabled and bool(self.news_cfg.get("enabled", True))
        self.sms_all: list[dict] = []              # 전국 최근 문자 (시도마다 따로 부르면 하루 호출 한도를 넘기므로 전국을 한 번에 받아 모든 사건이 같이 쓴다)
        self._sms_at = 0.0
        self.news: dict[int, dict] = {}           # 사건 번호 → {checked_at, items, query}
        self.traffic_cfg = self.cfg.get("traffic", {})
        self.traffic_on = self.enabled and bool(self.traffic_cfg.get("enabled", True))
        self.traffic: list[dict] = []
        self._traffic_at = 0.0
        self.status = {"sms": self._st(self.sms_on), "news": self._st(self.news_on), "traffic": self._st(self.traffic_on)}
        if self.traffic_on and not os.environ.get(self.traffic_cfg.get("api_key_env", "SAFETYDATA_KEY")):
            self.status["traffic"]["nokey"] = True
        # 키가 없는지는 사건이 생기기 전에도 알 수 있으니 시작할 때 미리 표시한다
        if self.sms_on and not os.environ.get(self.sms_cfg.get("api_key_env", "SAFETYDATA_KEY")):
            self.status["sms"]["nokey"] = True
        if self.news_on and news_provider(self.news_cfg) == "naver" and not all(_naver_keys(self.news_cfg)):
            self.status["news"]["nokey"] = True

    @staticmethod
    def _st(on):
        return {"enabled": on, "ok": None, "last_success": None, "last_error": None, "nokey": False}

    @property
    def refresh_sec(self) -> int:
        return int(self.sms_cfg.get("refresh_sec", 60))

    def _fail(self, which: str, e: Exception):
        st = self.status[which]
        st.update(ok=False, last_error=f"{type(e).__name__}: {e}", nokey=isinstance(e, NotImplementedError))
        if not isinstance(e, NotImplementedError):
            log.warning("%s 확인 실패: %s", which, e)

    def refresh(self, incidents: list[dict], now_ms: float | None = None) -> bool:
        """열려 있는 사건들의 외부 자료를 새로 받는다. 바뀐 것이 있으면 True."""
        now_ms = now_ms or time.time() * 1000
        live = [i for i in incidents if not (i["status"] == "오보" and not i["resurfaced"])]
        changed = False
        if self.sms_on and live:
            since = datetime.fromtimestamp(now_ms / 1000 - float(self.sms_cfg.get("lookback_hours", 24)) * 3600, KST)
            if now_ms - self._sms_at >= float(self.sms_cfg.get("fetch_sec", 300)) * 1000:
                self._sms_at = now_ms
                try:
                    msgs = fetch_sms(self.sms_cfg, None, since)
                except Exception as e:
                    self._fail("sms", e)
                else:
                    self.status["sms"].update(ok=True, last_success=now_ms, last_error=None, nokey=False)
                    if msgs != self.sms_all:
                        self.sms_all = msgs
                        changed = True
        if self.traffic_on and any(i["type"] in TRAFFIC_WORDS for i in live) \
                and now_ms - self._traffic_at >= float(self.traffic_cfg.get("refresh_sec", 600)) * 1000:
            self._traffic_at = now_ms
            try:
                ev = fetch_traffic(self.traffic_cfg)
                self.status["traffic"].update(ok=True, last_success=now_ms, last_error=None, nokey=False)
                if ev != self.traffic:
                    self.traffic = ev
                    changed = True
            except Exception as e:
                self._fail("traffic", e)
        if self.news_on:
            ttl = float(self.news_cfg.get("refresh_sec", 300)) * 1000
            for inc in sorted(live, key=lambda i: -i["severity"])[:int(self.news_cfg.get("max_incidents", 10))]:
                c = self.news.get(inc["key"])
                if c and now_ms - c["checked_at"] < ttl:
                    continue
                q = news_query(inc)
                try:
                    items = fetch_news(self.news_cfg, q)
                except Exception as e:
                    self._fail("news", e)
                    break                                   # 키·한도 문제면 사건마다 되풀이하지 않는다
                self.status["news"].update(ok=True, last_success=now_ms, last_error=None, nokey=False)
                self.news[inc["key"]] = {"checked_at": now_ms, "items": items, "query": q, "provider": news_provider(self.news_cfg)}
                changed = True
        return changed

    def for_incident(self, inc: dict) -> dict:
        """사건 카드에 붙일 외부 확인 결과 (네트워크 없이 저장해 둔 값으로 계산)"""
        sms_st, news_st = self.status["sms"], self.status["news"]
        sms = {"state": "off" if not self.sms_on else "nokey" if sms_st["nokey"] else "error" if sms_st["ok"] is False
               else "wait" if sms_st["ok"] is None else "ok", "matches": []}
        if sms["state"] in ("ok", "error"):
            sms["matches"] = sms_matches(inc, self.sms_all)
        cache = self.news.get(inc["key"])
        news = {"state": "off" if not self.news_on else "nokey" if news_st["nokey"] else "error" if (news_st["ok"] is False and not cache)
                else "wait" if not cache else "ok", "count": 0, "items": [], "query": "", "checked_at": None}
        if cache:
            hits = news_matches(inc, cache["items"], now_ms=time.time() * 1000, max_age_min=float(self.news_cfg.get("max_age_min", 180)))
            news.update(count=len(hits), query=cache["query"], checked_at=cache["checked_at"],
                        provider="구글 뉴스" if cache.get("provider") == "google" else "네이버 뉴스",
                        items=[{"title": h["title"], "link": h["link"], "at": h["at"], "source": h.get("source", "")} for h in hits[:3]])
        tr_st = self.status["traffic"]
        traffic = {"state": "na", "matches": [], "denied": False}
        if self.traffic_on and inc["type"] in TRAFFIC_WORDS:
            traffic["state"] = "nokey" if tr_st["nokey"] else "error" if tr_st["ok"] is False else "wait" if tr_st["ok"] is None else "ok"
            traffic["denied"] = "접근거부" in (tr_st["last_error"] or "")
            if traffic["state"] == "ok":
                traffic["matches"] = traffic_matches(inc, self.traffic, time.time() * 1000, float(self.traffic_cfg.get("radius_km", 20)))
        return {"sms": sms, "news": news, "traffic": traffic, "official": bool(sms["matches"])}
