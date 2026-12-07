"""수집 → 판독 → 집계 파이프라인. 한 프로세스 안에서 asyncio 작업으로 돈다.
(운영 규모가 커지면 큐를 Redis Streams/Kafka 로 바꾸고 판독 워커를 별도 프로세스로 띄운다.)
"""
import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone

from . import places, regions, relay
from .analyzer import Analyzer
from .analyzer.media import prepare
from .cctv import Cctv
from .vworld import VWorld
from .author import anonymize
from .building import Building
from .collector import make_collector
from .db import DB
from .external import External
from .hazards import Hazards
from .incidents import build_incidents
from .levels import apply_step_down, evaluate_regions, trial_status
from .notify import Notifier
from .official import Official
from .records import Recorder
from .station_meta import MOUNTAIN_EXTRA, address_of, is_mountain, short_area, station_addr  # noqa: F401  (short_area 는 시험에서 씀)
from .scoring import apply_hold, score_regions
from .weather import Weather

log = logging.getLogger("service")
KST = timezone(timedelta(hours=9))




class Service:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.db = DB(cfg["database"])
        self.records = Recorder(self.db, cfg)          # 통계 보고서용 기록 (특보·재난문자·관측·가동)
        self._report_try: dict[str, float] = {}       # 보고서별 마지막 생성 시도 시각 (실패하면 30분 뒤 다시)
        self.report_status: dict = {}                  # 마지막으로 만든 보고서
        self.upload_status: dict = {}                  # 마지막 보고서 사이트 올리기 결과
        self._upload_next = 0.0                        # 이 시각 전에는 올리기를 다시 시도하지 않는다 (실패 후 10분)
        self.analyzer = Analyzer(cfg)
        self.official = Official(cfg, refresh_now=False)   # 기상청 특보는 서버가 켜진 뒤 official_loop 가 바로 받는다
        self.weather = Weather(cfg)
        self.external = External(cfg)
        self.hazards = Hazards(cfg)
        self.vworld = VWorld(cfg)                     # 제보 장소 좌표 찾기 (브이월드 검색)
        self.cctv = Cctv(cfg)                         # 도로 CCTV 실시간 영상 (ITS)
        self.building = Building(cfg)                 # 사건 장소의 건물 정보 (건축물대장, 건축HUB)
        self.notifier = Notifier(cfg)
        self._trial: tuple[float, dict] = (0.0, {})          # (계산 시각, 시험 운영 진행 상황)
        self._temps: tuple[float, dict] = (0.0, {})          # (계산 시각, 오늘 최고·최저 기온) — 1분마다 다시 셈
        self._shadow_prev: dict[str, tuple[int, int]] = {}   # 지역 → (기존 단계, 새 단계) 마지막 기록
        self._pts: dict | None = None            # 지역 이름 → (위도, 경도)
        self._level_peaks: dict = {}            # 지역별 유지 중인 단계 (apply_hold)
        self._new_peaks: dict = {}              # 새 기준 3·4단계를 한 단계씩 내리기 위한 기록 (apply_step_down)
        self.last_incidents: list[dict] = []
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self.collector_status: dict = {"mode": cfg["collector"].get("mode"), "running": False}
        self.subscribers: set[asyncio.Queue] = set()
        self._dirty = asyncio.Event()
        self.tasks: list[asyncio.Task] = []

    # ── 수집 콜백 ──
    async def on_report(self, rep: dict, origin: str = "collector") -> int | None:
        loc = regions.resolve(rep.get("region_raw", ""))
        rep = dict(rep)
        # 작성자 코드는 원본을 저장하지 않고, 같은 사람인지만 알 수 있는 값으로 바꿔서 저장한다
        rep["author"] = anonymize(rep.pop("author_raw", None), self.cfg["database"])
        rid = self.db.insert_report({**rep, "region": loc["name"], "province": loc["province"],
                                     "lat": loc["lat"], "lon": loc["lon"], "origin": origin})
        if rid:
            await self.queue.put(rid)
            self._dirty.set()
        return rid

    # ── 판독 워커 ──
    async def worker(self, idx: int):
        while True:
            rid = await self.queue.get()
            try:
                await self.process(rid)
            except Exception:
                log.exception("제보 %s 처리 실패", rid)
            finally:
                self.queue.task_done()
                self._dirty.set()

    async def process(self, rid: int):
        r = self.db.get_report(rid)
        if not r or r["status"] == "done":
            return
        stored, images, desc = await prepare(r["media"], self.cfg["media_dir"], self.cfg["analyzer"].get("max_images", 4), self.cfg["collector"].get("video", {}))
        if r["media"]:
            self.db.set_media(rid, stored)
            r["media"] = stored
        analysis, engine, note = await self.analyzer.analyze(r, images, desc)
        # 재업로드 탐지: 하루 이상 전, 또는 다른 지역 제보에 같은 사진이 있었으면 플래그
        day_ago = time.time() * 1000 - 86400000
        for m in stored:
            h = m.get("ahash")
            if not h:
                continue
            prev = self.db.hash_seen(h, time.time() * 1000)
            if any(p["seen_at"] < day_ago or p["region"] != r["region"] for p in prev):
                if "과거사진의심" not in analysis["flags"]:
                    analysis["flags"].append("과거사진의심")
            self.db.add_hash(h, rid, r["region"])
        relay.mark(analysis, r.get("text") or "")          # 재난문자·안내문·뉴스를 옮겨 적은 글: 단계의 '서로 다른 제보자 수'에서 뺀다
        self.db.set_analysis(rid, analysis, engine, note)
        self._apply_event_region(r, analysis)

    # ── 상태 계산·배포 ──
    def state(self) -> dict:
        now = time.time() * 1000
        inc = self.cfg.get("incidents", {})
        win = self.cfg["scoring"]["window_min"] * 60000
        # 사건 알림은 더 긴 시간(기본 24시간)을 보므로 한 번에 읽어서, 지역 점수에는 최근 구간만 쓴다
        allr = self.db.recent_reports(now - max(win, inc.get("window_hours", 24) * 3600000), 5000)
        reps = [r for r in allr if r["posted_at"] >= now - win]
        incidents = build_incidents(allr, self.db.latest_incident_marks(), now, inc.get("window_hours", 24),
                                    inc.get("gap_min", 180), inc.get("min_severity", 2))
        self.last_incidents = incidents
        for i in incidents:                                # 저장해 둔 외부 자료로 계산 (여기서는 네트워크를 쓰지 않는다)
            i["external"] = self.external.for_incident(i)
        if self._pts is None:
            self._pts = {n: (la, lo) for n, la, lo in regions.points()}
        # 지도에 특보 발효 시군구를 찍을 수 있게 위치를 붙여서 보낸다 (시도 전체 특보는 위치 없이, 지도에서는 시도 면을 칠한다)
        official = {k: ({**v, "lat": self._pts[k][0], "lon": self._pts[k][1]} if k in self._pts else v) for k, v in self.official.current.items()}
        scores = score_regions(reps, self.official.current, self.cfg["scoring"], self.db.latest_decisions(), now)
        apply_hold(scores, self._level_peaks, now, self.cfg["scoring"].get("hold_min", 10))   # 관심·주의는 오른 뒤 hold_min 분 유지 (단계 깜빡임 방지)
        # 단계 판정: levels.primary 가 new(기본)면 새 기준(제보 1~4단계)이 단계·경보음을 정하고, 기존 점수는 '제보 활동 지수'로 보인다.
        # old 로 바꾸면 예전처럼 기존 점수 단계로 돌아간다 (되돌리기 스위치). 두 기준의 판정은 어느 쪽이든 계속 나란히 기록한다.
        lv_cfg = self.cfg.get("levels", {})
        span = max(float(lv_cfg.get("high_window_min", 90)), float(lv_cfg.get("low_window_min", 30))) * 60000
        new = evaluate_regions([r for r in allr if r["posted_at"] >= now - span], self.official.current, now, lv_cfg, self.external.sms_all)
        apply_step_down(new, self._new_peaks, now, lv_cfg.get("step_down_min", 30))   # 3·4단계는 한꺼번에 사라지지 않게 한 단계씩
        have = {s["name"] for s in scores}
        for name, n in new.items():                    # 제보가 다 지나갔어도 한 단계씩 내리는 중인 지역은 목록·지도에 남긴다
            if name not in have and n.get("held"):
                loc = regions.resolve(name)
                lat, lon = self._pts.get(name, (loc["lat"], loc["lon"]))
                scores.append({"name": name, "province": loc["province"], "lat": lat, "lon": lon, "count": 0, "score": 0.0, "level": 0,
                               "raw_level": 0, "type": "-", "same": 0, "repeat_n": 0, "gate": "", "parts": [], "items": [], "spike_n": 0,
                               "off_name": "", "summary": "", "report_ids": [], "decision": None, "level_now": 0, "held": False, "held_until": None})
        for s in scores:
            s["new"] = new.get(s["name"])
        self._log_shadow(scores, new, now)
        if now - self._trial[0] > 600000:                     # 10분마다만 다시 센다 (상태는 자주 만들어지므로)
            self._trial = (now, self._trial_status(lv_cfg, now))
        fb = self.db.latest_feedback()
        def slim(r):
            return {k: r[k] for k in ("id", "region", "province", "lat", "lon", "text", "posted_at", "status",
                                      "analysis", "analyzer", "note", "origin")} | {"reported_region": r.get("reported_region")} | {
                "media": [{"kind": m.get("kind"), "file": m.get("file"), "frames": m.get("frames", [])} for m in r["media"]],
                "fb": (fb.get(r["id"]) or {}).get("label")}
        return {"now": now, "scores": scores, "incidents": incidents, "external_status": self.external.status, "notify_status": self.notifier.status, "levels_trial": self._trial[1], "hazards": self._hazards_view(), "temps": self._temp_view(), "vworld": self.vworld.summary(), "cctv": self.cctv.summary(), "reports": [slim(r) for r in reps[:300]],
                "collector": self.collector_status, "analyzer": self.analyzer.describe(),
                "queue": self.queue.qsize(), "official": official, "official_detail": self.official.details, "official_prelim": self.official.prelim, "official_status": self.official.status,
                "thresholds": self.cfg["scoring"]["thresholds"], "levels_primary": str(lv_cfg.get("primary", "new")), "levels_burst": int(lv_cfg.get("burst_people", 5)),
                # 맨 위 '최근 90분 제보' 숫자: 화면에 보내는 제보 목록은 300건에서 자르므로 전체 건수를 따로 센다
                "recent_n": len(reps),
                # 판정에 쓰는 시간(분): 심각도 1~2 / 3 이상 (제보 목록의 '앞으로 N분' 계산용)
                "levels_win": [float(lv_cfg.get("low_window_min", 30)), float(lv_cfg.get("high_window_min", 90))]}

    def _trial_status(self, lv_cfg: dict, now: float) -> dict:
        started = lv_cfg.get("trial_started")
        try:
            st_ms = datetime.fromisoformat(str(started)).replace(tzinfo=timezone(timedelta(hours=9))).timestamp() * 1000 if started else None
        except ValueError:
            st_ms = None
        try:
            rows = self.db.level_shadow_since(st_ms or now)
            dec = self.db.count_decisions_since(st_ms or now)
        except Exception:
            log.exception("시험 운영 진행 상황 계산 실패")
            rows, dec = [], 0
        # 2026-11-05 판정을 새 기준으로 바꾼 뒤 primary: old 로 되돌렸다면, 다시 '전환 검토'를 권하지 않는다
        return trial_status(rows, dec, st_ms, now, lv_cfg.get("trial"), reverted=str(lv_cfg.get("primary", "new")) == "old")

    def _log_shadow(self, scores: list[dict], new: dict, now: float) -> None:
        """기존 단계와 새 단계 중 하나라도 바뀐 지역만 기록한다 (나중에 두 기준을 비교하는 자료)."""
        # 비교 기록에는 '보여 주는 단계'가 아니라 '지금 계산된 단계'를 남긴다 (한 단계씩 내리는 중인 값은 기록하지 않음)
        lvl = lambda n: int((n or {}).get("level_now", (n or {}).get("level", 0)))
        cur = {s["name"]: (int(s["level"]), lvl(s.get("new"))) for s in scores}
        for name, v in new.items():
            cur.setdefault(name, (0, lvl(v)))
        for name in set(cur) | set(self._shadow_prev):
            pair = cur.get(name, (0, 0))
            if pair != self._shadow_prev.get(name, (0, 0)):
                n = new.get(name) or {}
                try:
                    self.db.add_level_shadow(name, pair[0], pair[1], n.get("family", ""), n.get("reason", ""), now)
                except Exception:
                    log.exception("새 단계 기록 실패")
        self._shadow_prev = {k: v for k, v in cur.items() if v != (0, 0)}

    async def broadcaster(self):
        while True:
            try:
                await asyncio.wait_for(self._dirty.wait(), timeout=30)  # 변경 시 즉시, 아니면 30초마다(시간 감쇠 반영)
            except asyncio.TimeoutError:
                pass
            self._dirty.clear()
            await asyncio.sleep(0.5)  # 몰려 오는 변경을 한 번에 묶는다
            if not self.subscribers:
                continue
            payload = json.dumps(self.state(), ensure_ascii=False)
            for q in list(self.subscribers):
                if q.qsize() < 5:
                    q.put_nowait(payload)

    async def official_loop(self):
        """공식 특보를 주기적으로 다시 읽는다. 바뀌면 상황판에 바로 알린다.
        첫 갱신은 서버가 켜진 직후 기다리지 않고 한다 (켜는 동안 기상청을 기다리면 상황판이 늦게 뜸)."""
        first = True
        while True:
            if not first:
                await asyncio.sleep(self.official.refresh_sec)
            first = False
            if await asyncio.to_thread(self.official.refresh):
                self._dirty.set()
            self.records.warnings(self.official.items)

    async def weather_loop(self):
        """레이더·강우 관측을 주기적으로 받는다. 처음 한 번은 바로, 이후 refresh_sec 마다. 실패해도 이전 값을 유지한다."""
        while True:
            try:
                await asyncio.to_thread(self.weather.refresh)
                self.records.aws(self.weather.aws, self.weather.stations, self.weather.status["aws"].get("obs"))
            except Exception:
                log.exception("강수·레이더 갱신 중 예기치 못한 오류")
            await asyncio.sleep(self.weather.refresh_sec)

    async def hazards_loop(self):
        """태풍·지진·산사태 예보를 주기적으로 받는다 (정보마다 자기 주기를 따로 가진다). 실패해도 멈추지 않는다."""
        while True:
            try:
                if await asyncio.to_thread(self.hazards.refresh):
                    self._dirty.set()
                if self.hazards.sms_seen:
                    self.records.sms(self.hazards.sms_seen)
                    self.hazards.sms_seen = []
                self.records.hazards(self.hazards.data)
                self.records.snow(self.hazards.data.get("snow") or {})
            except Exception:
                log.exception("자연재난 정보 갱신 중 예기치 못한 오류")
            await asyncio.sleep(self.hazards.refresh_sec)

    async def external_loop(self):
        """열린 사건마다 긴급재난문자·뉴스를 확인한다. 실패해도 멈추지 않고 다음 주기에 다시 시도한다."""
        while True:
            await asyncio.sleep(self.external.refresh_sec)
            try:
                self.state()                              # 사건 목록을 최신으로 (화면을 열어 두지 않았어도 확인이 돌게)
                if await asyncio.to_thread(self.external.refresh, list(self.last_incidents)):
                    self._dirty.set()
                self.records.sms(self.external.sms_all, tag="external")
            except Exception:
                log.exception("외부 확인 중 예기치 못한 오류")

    async def report_loop(self):
        """근무가 끝나면(08시·17시) 근무별 보고서를, 매월 1일 08시에 지난달 월보를 한글·PDF 로 만든다 (app/reports.py).
        한 번에 하나씩 만들고, 실패한 보고서는 30분 뒤에 다시 시도한다."""
        from . import report_upload, reports
        await asyncio.sleep(30)                        # 서버가 막 켜졌을 때는 수집·판독부터
        while True:
            try:
                now = time.time() * 1000
                for item in reports.due(self.cfg, now):
                    key = "_".join(item[1:])
                    if now - self._report_try.get(key, 0) < 30 * 60000:
                        continue
                    self._report_try[key] = now
                    if item[0] == "shift":
                        res = await asyncio.to_thread(reports.generate_shift, self.db, self.cfg, item[1], item[2])
                    else:
                        res = await asyncio.to_thread(reports.generate_month, self.db, self.cfg, item[1])
                    self.report_status = {"at": time.time() * 1000, "stem": res.get("stem"), "hwpx": res.get("hwpx"),
                                          "pdf": res.get("pdf"), "error": res.get("error")}
                    (log.warning if res.get("error") else log.info)("보고서 %s: 한글 %s, PDF %s %s", res.get("stem"),
                                                                    bool(res.get("hwpx")), bool(res.get("pdf")), res.get("error") or "")
                    break                                   # 한 번에 하나만 (다음 것은 1분 뒤)
            except Exception:
                log.exception("보고서 자동 생성 중 예기치 못한 오류")
            try:                                            # 만든 보고서를 보고서 사이트에 올린다 (꺼져 있으면 아무 일도 안 함, 실패하면 10분 뒤 다시)
                if time.time() >= self._upload_next and report_upload.enabled(self.cfg)[0] and report_upload.pending(self.cfg):
                    up = await asyncio.to_thread(report_upload.sync, self.cfg)
                    self.upload_status = {"at": time.time() * 1000, **up}
                    self._upload_next = time.time() + (600 if up.get("failed") else 0)
            except Exception:
                log.exception("보고서 사이트 올리기 중 예기치 못한 오류")
                self._upload_next = time.time() + 600
            await asyncio.sleep(60)

    async def uptime_loop(self):
        """1분마다 서버 가동·제보 수집 상태를 기록한다 (보고서에 '집계 없는 시간'을 표시하는 근거)."""
        while True:
            self.records.beat(self.collector_status)
            await asyncio.sleep(60)

    def _apply_event_region(self, r: dict, analysis: dict) -> bool:
        """제보를 올린 곳 ≠ 사건 지역이면 제보의 지역을 사건 지역으로 옮긴다 (app/places.event_region). 바뀐 것이 있으면 True.
        이미 옮긴 제보도 올린 곳 기준으로 다시 본다: 올린 곳 이야기였으면 되돌리고, AI 가 동 이름 앞에 잘못 붙인 시군구는
        사건 지역으로 고친다 (2026-11-26 남동공단 화재: '고잔동' 글이 안산·연수구로 갈려 카드 3장)."""
        a = analysis or {}
        if not a.get("relevant"):
            return False
        posted = r.get("reported_region") or r.get("region") or ""
        ev = places.event_region(posted, a, r.get("text") or "")
        final, changed = r.get("region") or "", False
        if ev and ev["name"] != final:
            self.db.move_to_event_region(r["id"], ev["name"], ev["province"], ev["lat"], ev["lon"], posted)
            log.info("제보 %s: 올린 곳 %s → 사건 지역 %s (%s)", r["id"], posted, ev["name"], ev["why"])
            final, changed = ev["name"], True
        elif not ev and r.get("reported_region") and r["reported_region"] != final:
            loc = regions.resolve(posted)
            if loc.get("lat") is not None:
                self.db.return_to_reported(r["id"], loc["name"], loc["province"], loc["lat"], loc["lon"])
                log.info("제보 %s: %s 로 옮겼던 것을 올린 곳 %s 로 되돌림", r["id"], final, posted)
                final, changed = loc["name"], True
        if places.fix_region_words(a, final):
            self.db.update_analysis(r["id"], a)
            changed = True
        return changed

    def _backfill_event_regions(self, days: float = 2) -> int:
        """이미 판독한 최근 제보에도 같은 규칙을 한 번 적용한다 (이 기능이 생기기 전에 들어온 제보, 서버를 켤 때)."""
        n = 0
        for r in self.db.recent_reports(time.time() * 1000 - days * 86400000, limit=20000):
            if r.get("status") != "done" or not r.get("analysis"):
                continue
            a = r["analysis"]
            if "relayed" not in a and relay.mark(a, r.get("text") or ""):      # 이 기능 전에 판독한 옮겨 적은 글
                self.db.set_analysis(r["id"], a, r.get("analyzer") or "", r.get("note"))
            if self._apply_event_region(r, a):
                n += 1
        if n:
            log.info("사건 지역으로 옮긴 지난 제보 %d건", n)
        return n

    def _hazards_view(self) -> dict:
        """자연재난 요약 + 적설 관측소마다 지역('제주시 오라이동')과 산지 관측소 여부.
        지점 주소는 AWS 지점 목록(data/aws_stations.csv 의 address, 산지는 '(산지)'로 시작)에서, 없으면 가장 가까운 시군구."""
        hz = self.hazards.summary()
        snow = hz.get("snow") or {}
        sts = snow.get("stations") or []
        if not sts:
            return hz
        out = []
        for st in sts:
            loc = self.weather.stations.get(st.get("stn")) or {}
            addr = address_of(st.get("stn"), loc.get("address") or "")
            out.append({**st, "mtn": is_mountain(st.get("name"), addr), "area": short_area(addr) or self._near_region(st.get("lat"), st.get("lon"))})
        return {**hz, "snow": {**snow, "stations": out}}

    def _temp_view(self) -> dict:
        """오늘(0시부터) 관측소별 최고·최저 기온 상위 5곳과 생활권(산지 아닌) 최고·최저. 1분마다 쌓는 AWS 기록(obs_daily)에서 센다.
        서버가 꺼져 있던 동안의 기온은 기록이 없으므로 'since'(오늘 서버가 처음 켜져 있던 시각)를 함께 준다."""
        now = time.time()
        if self._temps[1] and now - self._temps[0] < 60:
            return self._temps[1]
        today = datetime.fromtimestamp(now, KST)
        start = today.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            d = self.db.day_temps(today.strftime("%Y-%m-%d"), start.timestamp() * 1000)
        except Exception:  # noqa: BLE001 — 기온 표시는 부가 기능이라 실패해도 상황판은 그대로
            log.exception("오늘 기온 집계 실패")
            return self._temps[1] or {}
        def item(r, key):
            loc = self.weather.stations.get(r["stn"]) or {}
            addr = address_of(r["stn"], loc.get("address") or "")
            return {"stn": r["stn"], "name": r["name"] or loc.get("name", ""), "lat": r["lat"], "lon": r["lon"], "t": round(r[key], 1),
                    "area": short_area(addr) or self._near_region(r["lat"], r["lon"]), "mtn": is_mountain(r["name"], addr)}
        hot = [item(r, "ta_max") for r in sorted((r for r in d["rows"] if r["ta_max"] is not None), key=lambda r: -r["ta_max"])]
        cold = [item(r, "ta_min") for r in sorted((r for r in d["rows"] if r["ta_min"] is not None), key=lambda r: r["ta_min"])]
        out = {"day": today.strftime("%Y-%m-%d"), "since": d["since"], "n": len(d["rows"]),
               "hot": hot[:5], "cold": cold[:5],
               "hot_live": next((x for x in hot if not x["mtn"]), None), "cold_live": next((x for x in cold if not x["mtn"]), None)}
        self._temps = (now, out)
        return out

    def _near_region(self, lat, lon) -> str:
        if lat is None or lon is None:
            return ""
        key = (round(lat, 3), round(lon, 3))
        cache = self.__dict__.setdefault("_near_cache", {})
        if key not in cache:
            name, la, lo = min(regions.points(), key=lambda r: (r[1] - lat) ** 2 + ((r[2] - lon) * 0.82) ** 2)
            cache[key] = f"{name} 부근"
        return cache[key]

    async def cctv_loop(self):
        """도로 CCTV 전국 목록을 refresh_hours(기본 12시간)마다 받는다 (호출 2번). 영상 주소는 누를 때 따로 받는다."""
        while True:
            try:
                if self.cctv.stale() and await asyncio.to_thread(self.cctv.refresh):
                    self._dirty.set()
            except Exception:
                log.exception("CCTV 목록 갱신 중 예기치 못한 오류")
            await asyncio.sleep(1800 if self.cctv.cams else 300)   # 목록을 아직 못 받았으면 5분마다 다시

    async def notify_loop(self):
        """새 경보·사건·지진·산불·수집 중단을 휴대폰으로 보낸다. 화면을 열어 두지 않았어도 서버가 직접 확인한다."""
        n = self.notifier
        while True:
            await asyncio.sleep(15)
            try:
                st = self.state()
                msgs = n.pack(n.scan(st, st["now"]))
                for m in msgs:
                    await asyncio.to_thread(n.send, m)
                if msgs:
                    self._dirty.set()
            except NotImplementedError:
                pass
            except Exception as e:
                log.warning("휴대폰 알림 실패: %s", e)
                self._dirty.set()

    def notify(self):
        self._dirty.set()

    # ── 시작/종료 ──
    async def start(self):
        try:
            await asyncio.to_thread(self._backfill_event_regions)
        except Exception:
            log.exception("지난 제보의 사건 지역 정리 실패")
        for rid in [r["id"] for r in self.db.pending_reports()]:  # 재시작 시 미판독 제보 이어서 처리
            await self.queue.put(rid)
        for i in range(self.cfg["analyzer"].get("workers", 4)):
            self.tasks.append(asyncio.create_task(self.worker(i)))
        self.tasks.append(asyncio.create_task(self.broadcaster()))
        self.tasks.append(asyncio.create_task(self.uptime_loop()))
        if (self.cfg.get("reports") or {}).get("enabled", True):
            self.tasks.append(asyncio.create_task(self.report_loop()))
        if self.official.cfg.get("source", "static") != "static":
            self.tasks.append(asyncio.create_task(self.official_loop()))
        if self.weather.enabled:
            self.tasks.append(asyncio.create_task(self.weather_loop()))
        if self.hazards.enabled:
            self.tasks.append(asyncio.create_task(self.hazards_loop()))
        if self.notifier.enabled:
            self.tasks.append(asyncio.create_task(self.notify_loop()))
        if self.cctv.enabled and self.cctv.key():
            self.tasks.append(asyncio.create_task(self.cctv_loop()))
        elif self.cctv.enabled:
            log.warning("도로 CCTV: 인증키(%s)가 없어 꺼진 채로 시작합니다. ops\\start_server_with_keys.ps1 로 켜야 키를 읽습니다.", self.cctv.key_env)
        if self.external.sms_on or self.external.news_on:
            self.tasks.append(asyncio.create_task(self.external_loop()))
        try:
            col = make_collector(self.cfg, self.on_report, self.collector_status, self.official.fast_mode)
        except ValueError as e:
            log.error("수집기 설정 오류: %s", e)
            self.collector_status.update(running=False, last_error=str(e))
            col = None
        if col:
            self.tasks.append(asyncio.create_task(col.run()))

    async def stop(self):
        for t in self.tasks:
            t.cancel()
