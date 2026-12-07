"""통계 보고서(근무별·월별)를 위한 기록.

상황판은 특보·재난문자·관측값을 화면에 보여 주고 지나간다. 보고서에서 '제보가 몰린 날에 특보나 재난이 있었는가'를 보려면
그 자료가 남아 있어야 하므로, 서버가 이미 받아 온 자료를 DB 에 쌓는다. **기록을 위해 외부 호출을 더 하지 않는다.**
  - 특보: 특보코드조회 원본(발표·해제 한 줄씩) → warn_log
  - 재난문자: 사건 확인·산불 감시가 받아 온 전국 문자 → sms_log
  - 지진·태풍·산사태: 처음 본 때 → hazard_log
  - 관측: AWS 강수·바람·기온, 적설을 관측소별 하루 최댓값으로 → obs_daily
  - 가동: 서버가 켜져 있던 구간과 그동안 제보 수집이 되었는지 → uptime
기록이 실패해도 상황판은 그대로 돈다 (오류는 로그에만 남긴다).
"""
import hashlib
import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

log = logging.getLogger("records")
KST = timezone(timedelta(hours=9))

KMA_KIND = {1: "강풍", 2: "호우", 3: "한파", 4: "건조", 5: "폭풍해일", 6: "풍랑", 7: "태풍", 8: "대설", 9: "황사", 11: "지진해일", 12: "폭염"}
KMA_CMD = {"1": "발표", "2": "해제", "3": "연장", "6": "정정", "7": "변경발표", "8": "변경해제"}


def kma_ms(v) -> float | None:
    """기상청 시각 숫자(202611191800) → epoch ms (한국 시각)."""
    s = str(v or "").strip()[:12]
    if len(s) < 12 or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, "%Y%m%d%H%M").replace(tzinfo=KST).timestamp() * 1000
    except ValueError:
        return None


def warn_rows(items: list[dict], seen_at: float, src: str = "live") -> list[tuple]:
    """특보코드조회 항목 → warn_log 줄. 구역 이름·시군구 키를 붙여 둔다 (보고서가 지역별로 묶을 수 있게)."""
    from .official import zone_key
    out = []
    for e in items:
        try:
            var = int(e.get("warnVar"))
            tm_fc = int(str(e.get("tmFc") or "0")[:12] or 0)
        except (TypeError, ValueError):
            continue
        if not tm_fc:
            continue
        cmd = str(e.get("command") or "")
        area = str(e.get("areaCode") or "")
        level = "경보" if str(e.get("warnStress")) in ("1", "2") else "주의보"
        try:
            start = int(str(e.get("startTime") or "0")[:12] or 0)
        except ValueError:
            start = 0
        out.append((tm_fc, int(e.get("tmSeq") or 0), area, str(e.get("areaName") or ""), zone_key(area) or "", var,
                    KMA_KIND.get(var, f"기타({var})"), level, cmd, KMA_CMD.get(cmd, f"기타({cmd})"),
                    1 if str(e.get("cancel", "0")) == "1" else 0, start, kma_ms(start or tm_fc), seen_at, src))
    return out


def sms_rows(msgs: list[dict], seen_at: float, src: str = "live") -> list[tuple]:
    out = []
    for m in msgs:
        sn = str(m.get("sn") or "").strip()
        if not sn:                                      # 일련번호가 없으면 시각+본문으로 같은 문자를 가린다
            sn = "x%d-%s" % (int(m.get("at") or 0), hashlib.sha1(str(m.get("text", "")).encode("utf-8")).hexdigest()[:12])
        out.append((sn, m.get("at"), m.get("regions", ""), m.get("step", ""), m.get("kind", ""), m.get("text", ""), seen_at, src))
    return out


def hazard_rows(data: dict, seen_at: float) -> list[tuple]:
    """Hazards.data → hazard_log 줄. 지진은 발생마다, 태풍은 통보문마다, 산사태는 기관·발령일마다 한 줄."""
    out = []
    for q in data.get("quakes") or []:
        where = "국외" if q.get("foreign") else "국내"
        out.append(("지진", str(q.get("key")), q.get("at"), f"{where} {q.get('loc', '')} 규모 {q.get('mag')}".strip(),
                    json.dumps({k: q.get(k) for k in ("lat", "lon", "loc", "mag", "intensity", "depth", "foreign")}, ensure_ascii=False), seen_at))
    for t in data.get("typhoons") or []:
        out.append(("태풍", f"{t.get('no')}-{int(t.get('issued_at') or 0)}", t.get("issued_at"),
                    f"제{t.get('no')}호 {t.get('name', '')} {t.get('loc', '')}".strip(),
                    json.dumps({k: t.get(k) for k in ("no", "name", "lat", "lon", "loc", "pressure", "wind", "to_jeju_km")}, ensure_ascii=False), seen_at))
    for s in data.get("landslides") or []:
        from .external import parse_time
        out.append(("산사태", f"{s.get('org')}-{s.get('date')}", parse_time(s.get("date")), f"{s.get('org', '')} {s.get('kind', '')}".strip(),
                    json.dumps(s, ensure_ascii=False), seen_at))
    return out


def obs_day(obs: str | None, now_ms: float) -> str:
    """관측 시각(YYYYMMDDHHMM) → 날짜. 0시 정각 값은 전날 마지막 값(24시)으로 본다 (일 누적 강수가 0시에 초기화되므로)."""
    if obs and len(obs) >= 12 and obs[:12].isdigit():
        t = datetime.strptime(obs[:12], "%Y%m%d%H%M")
        if t.hour == 0 and t.minute == 0:
            t -= timedelta(minutes=1)
        return t.strftime("%Y-%m-%d")
    return datetime.fromtimestamp(now_ms / 1000, KST).strftime("%Y-%m-%d")


def aws_rows(aws: dict, stations: dict, obs: str | None, now_ms: float) -> list[tuple]:
    """AWS 관측 → obs_daily 줄 (값이 하나라도 있는 관측소만). 위치를 모르는 관측소도 번호로 남긴다."""
    day = obs_day(obs, now_ms)
    out = []
    for stn, r in aws.items():
        vals = (r.get("rnday"), r.get("rn60"), r.get("ws10"), r.get("wss"), r.get("ta"))
        if all(v is None for v in vals):
            continue
        loc = stations.get(stn) or {}
        out.append((day, "aws", int(stn), loc.get("name", ""), loc.get("lat"), loc.get("lon"),
                    r.get("rnday"), r.get("rn60"), r.get("ws10"), r.get("wss"), r.get("ta"), r.get("ta"), None, None, now_ms))
    return out


def snow_rows(snow: dict, now_ms: float) -> list[tuple]:
    day = obs_day(snow.get("obs"), now_ms)
    return [(day, "snow", int(s["stn"]), s.get("name", ""), s.get("lat"), s.get("lon"),
             None, None, None, None, None, None, s.get("sd"), s.get("sd24"), now_ms) for s in snow.get("stations") or [] if s.get("stn") is not None]


class Recorder:
    """서비스가 자료를 받을 때마다 불러 기록한다. 같은 자료를 다시 넣어도 중복은 DB 가 걸러 낸다."""

    def __init__(self, db, cfg: dict | None = None):
        self.db = db
        self.cfg = (cfg or {}).get("records", {}) or {}
        self.enabled = bool(self.cfg.get("enabled", True))
        self.run = uuid.uuid4().hex[:8]                 # 이번 서버 실행 (다시 켜면 새 번호)
        self._seg: int | None = None                    # 지금 늘리고 있는 가동 구간 번호
        self._seg_ok: bool | None = None
        self._last: dict = {}                           # 같은 자료를 매번 다시 쓰지 않도록 마지막으로 기록한 표시

    def _safe(self, what: str, fn, *a):
        if not self.enabled:
            return 0
        try:
            return fn(*a)
        except Exception:
            log.exception("%s 기록 실패", what)
            return 0

    def warnings(self, items: list[dict]) -> int:
        if not items or self._last.get("warn") is items:
            return 0
        self._last["warn"] = items
        return self._safe("특보", lambda: self.db.log_warnings(warn_rows(items, time.time() * 1000)))

    def sms(self, msgs: list[dict], src: str = "live", tag: str = "") -> int:
        if not msgs or (tag and self._last.get("sms:" + tag) is msgs):
            return 0
        if tag:
            self._last["sms:" + tag] = msgs
        return self._safe("재난문자", lambda: self.db.log_sms(sms_rows(msgs, time.time() * 1000, src)))

    def hazards(self, data: dict) -> int:
        return self._safe("지진·태풍·산사태", lambda: self.db.log_hazards(hazard_rows(data, time.time() * 1000)))

    def aws(self, aws: dict, stations: dict, obs: str | None) -> int:
        if not aws or not obs or self._last.get("aws") == obs:
            return 0
        self._last["aws"] = obs
        now = time.time() * 1000
        return self._safe("AWS 관측", lambda: self.db.log_obs(aws_rows(aws, stations, obs, now)))

    def snow(self, snow: dict) -> int:
        key = (snow or {}).get("obs") or None
        if not snow or not snow.get("stations") or (key and self._last.get("snow") == key):
            return 0
        self._last["snow"] = key
        now = time.time() * 1000
        return self._safe("적설", lambda: self.db.log_obs(snow_rows(snow, now)))

    def beat(self, collector_status: dict, now: float | None = None, stale_min: float = 5) -> None:
        """1분마다 부른다. 제보 수집이 stale_min 분 안에 성공했으면 '수집 정상' 구간으로 이어 붙인다."""
        if not self.enabled:
            return
        now = now or time.time() * 1000
        last = collector_status.get("last_success") or 0
        ok = bool(collector_status.get("running")) and now - last <= stale_min * 60000
        if ok != self._seg_ok:
            self._seg = None                            # 수집 상태가 바뀌면 새 구간
        try:
            self._seg = self.db.uptime_beat(self._seg, self.run, now, ok)
            self._seg_ok = ok
        except Exception:
            log.exception("가동 기록 실패")
