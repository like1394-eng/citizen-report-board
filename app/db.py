"""SQLite 저장소. 운영 전환 시 같은 함수 이름으로 PostgreSQL 구현을 만들면 된다."""
import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id   TEXT UNIQUE,          -- 제보톡 제보 ID (중복 수집 방지)
  region_raw  TEXT,
  region      TEXT,
  province    TEXT,
  lat REAL, lon REAL,
  text        TEXT,
  posted_at   REAL,                 -- epoch ms
  collected_at REAL,
  media       TEXT DEFAULT '[]',    -- [{"path","kind","sha256","ahash","url"}]
  status      TEXT DEFAULT 'pending',  -- pending | done
  analysis    TEXT,
  analyzer    TEXT,                 -- external | local | rules
  note        TEXT,
  origin      TEXT                  -- collector | manual | mock
);
CREATE INDEX IF NOT EXISTS idx_reports_posted ON reports(posted_at);
CREATE INDEX IF NOT EXISTS idx_reports_region ON reports(region);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  region TEXT, decision TEXT, score REAL, level INTEGER, at REAL, by_user TEXT, evidence TEXT
);
CREATE TABLE IF NOT EXISTS media_hashes (
  ahash TEXT, report_id INTEGER, region TEXT, seen_at REAL
);
CREATE INDEX IF NOT EXISTS idx_hash ON media_hashes(ahash);
CREATE TABLE IF NOT EXISTS incident_marks (   -- 사회재난 사건에 담당자가 남긴 표시 (확인중|사실|오보|종료|삭제)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key INTEGER, status TEXT, memo TEXT, at REAL, by_user TEXT
);
CREATE TABLE IF NOT EXISTS level_shadow (   -- 새 단계 기준 시험 운영: 기존 단계와 새 단계가 바뀔 때마다 한 줄 (비교용)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL, region TEXT, old_level INTEGER, new_level INTEGER, family TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS report_feedback (   -- 담당자가 '판독이 틀렸다'고 표시한 제보 (정확도 시험 자료로 쓴다)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  report_id INTEGER, label TEXT, note TEXT, at REAL, by_user TEXT
);
-- ── 통계 보고서용 기록 (app/records.py). 화면에 보여 주고 지나가던 공식 자료를 근무별·월별 보고서에 쓰려고 쌓는다 ──
CREATE TABLE IF NOT EXISTS warn_log (   -- 기상청 특보 발표·해제 원본 한 줄씩 (특보코드조회)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tm_fc INTEGER, tm_seq INTEGER, area_code TEXT, area_name TEXT, key TEXT, warn_var INTEGER, kind TEXT, level TEXT,
  command TEXT, cmd_name TEXT, cancel INTEGER, start_time INTEGER, at REAL, seen_at REAL, src TEXT,
  UNIQUE(tm_fc, tm_seq, area_code, warn_var, command, level)
);
CREATE INDEX IF NOT EXISTS idx_warn_at ON warn_log(at);
CREATE TABLE IF NOT EXISTS sms_log (    -- 긴급재난문자 (재난안전데이터 공유플랫폼)
  sn TEXT PRIMARY KEY, at REAL, regions TEXT, step TEXT, kind TEXT, text TEXT, seen_at REAL, src TEXT
);
CREATE INDEX IF NOT EXISTS idx_sms_at ON sms_log(at);
CREATE TABLE IF NOT EXISTS hazard_log ( -- 지진·태풍·산사태 예보: 처음 본 때 한 줄
  kind TEXT, key TEXT, at REAL, summary TEXT, data TEXT, seen_at REAL,
  PRIMARY KEY(kind, key)
);
CREATE TABLE IF NOT EXISTS obs_daily (  -- 관측소별 하루 최댓값 (AWS 강수·바람·기온, 적설)
  day TEXT, src TEXT, stn INTEGER, name TEXT, lat REAL, lon REAL,
  rain_day REAL, rain_1h REAL, wind REAL, gust REAL, ta_min REAL, ta_max REAL, snow REAL, snow24 REAL, updated_at REAL,
  PRIMARY KEY(day, src, stn)
);
CREATE TABLE IF NOT EXISTS uptime (     -- 서버 가동 구간: 1분마다 끝 시각을 늘리고, 수집 상태가 바뀌거나 다시 켜면 새 줄
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run TEXT, start_at REAL, end_at REAL, collect_ok INTEGER
);
CREATE INDEX IF NOT EXISTS idx_uptime_end ON uptime(end_at);
"""


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            # 기존 DB 에 작성자 열 추가 (이미 쌓인 제보는 비어 있고, 건마다 별개로 센다)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(reports)")}
            if "author" not in cols:
                self.conn.execute("ALTER TABLE reports ADD COLUMN author TEXT")
            # 제보를 올린 곳 (제보톡 위치). 글로 보아 사건이 다른 시군구에서 일어났으면 region 은 사건 지역으로 바꾸고 여기에 올린 곳을 남긴다
            if "reported_region" not in cols:
                self.conn.execute("ALTER TABLE reports ADD COLUMN reported_region TEXT")
            self.conn.commit()

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    # ── 제보 ──
    def insert_report(self, r: dict) -> int | None:
        try:
            cur = self._exec(
                """INSERT INTO reports(source_id, region_raw, region, province, lat, lon, text, posted_at,
                   collected_at, media, status, origin, author) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (r.get("source_id"), r.get("region_raw"), r["region"], r.get("province"), r.get("lat"), r.get("lon"),
                 r.get("text", ""), r["posted_at"], time.time() * 1000, json.dumps(r.get("media", []), ensure_ascii=False),
                 "pending", r.get("origin", "collector"), r.get("author")),
            )
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None  # 이미 수집한 제보

    def set_media(self, rid: int, media: list):
        self._exec("UPDATE reports SET media=? WHERE id=?", (json.dumps(media, ensure_ascii=False), rid))

    def set_analysis(self, rid: int, analysis: dict, analyzer: str, note: str | None):
        self._exec("UPDATE reports SET analysis=?, analyzer=?, note=?, status='done' WHERE id=?",
                   (json.dumps(analysis, ensure_ascii=False), analyzer, note, rid))

    def move_to_event_region(self, rid: int, region: str, province: str, lat: float, lon: float, reported: str):
        """사건 지역으로 옮긴다 (점수·지도 원·사건 카드·통계가 모두 이 지역을 따른다). 처음 올린 곳은 reported_region 에 한 번만 남긴다."""
        self._exec("UPDATE reports SET region=?, province=?, lat=?, lon=?, reported_region=COALESCE(reported_region, ?) WHERE id=?",
                   (region, province, lat, lon, reported, rid))

    def return_to_reported(self, rid: int, region: str, province: str, lat: float, lon: float):
        """사건 지역으로 옮겼던 제보를 올린 곳으로 되돌린다 (규칙을 고쳐 다시 보니 올린 곳 이야기였을 때)."""
        self._exec("UPDATE reports SET region=?, province=?, lat=?, lon=?, reported_region=NULL WHERE id=?",
                   (region, province, lat, lon, rid))

    def update_analysis(self, rid: int, analysis: dict):
        """판독 결과만 고쳐 적는다 (판독 엔진·상태는 그대로)."""
        self._exec("UPDATE reports SET analysis=? WHERE id=?", (json.dumps(analysis, ensure_ascii=False), rid))

    def get_report(self, rid: int) -> dict | None:
        rows = self._all("SELECT * FROM reports WHERE id=?", (rid,))
        return _decode(rows[0]) if rows else None

    def pending_reports(self) -> list[dict]:
        return [_decode(r) for r in self._all("SELECT * FROM reports WHERE status='pending' ORDER BY id")]

    def recent_reports(self, since_ms: float, limit: int = 2000) -> list[dict]:
        return [_decode(r) for r in self._all(
            "SELECT * FROM reports WHERE posted_at>=? ORDER BY posted_at DESC LIMIT ?", (since_ms, limit))]

    # ── 사진 해시 (재업로드 탐지) ──
    def hash_seen(self, ahash: str, before_ms: float) -> list[dict]:
        return self._all("SELECT * FROM media_hashes WHERE ahash=? AND seen_at<?", (ahash, before_ms))

    def add_hash(self, ahash: str, rid: int, region: str):
        self._exec("INSERT INTO media_hashes VALUES (?,?,?,?)", (ahash, rid, region, time.time() * 1000))

    # ── 관리자 판정 ──
    def add_decision(self, d: dict):
        self._exec("INSERT INTO decisions(region, decision, score, level, at, by_user, evidence) VALUES (?,?,?,?,?,?,?)",
                   (d["region"], d["decision"], d.get("score"), d.get("level"), time.time() * 1000,
                    d.get("by_user", ""), json.dumps(d.get("evidence", []), ensure_ascii=False)))

    def latest_decisions(self) -> dict[str, dict]:
        rows = self._all("SELECT * FROM decisions ORDER BY id")
        out: dict[str, dict] = {}
        for r in rows:
            if r["decision"] == "reset":
                out.pop(r["region"], None)
            else:
                out[r["region"]] = r
        return out

    # ── 사회재난 사건 표시 ──
    def add_incident_mark(self, key: int, status: str, memo: str = "", by_user: str = ""):
        self._exec("INSERT INTO incident_marks(key, status, memo, at, by_user) VALUES (?,?,?,?,?)",
                   (key, status, memo, time.time() * 1000, by_user))

    def add_level_shadow(self, region: str, old_level: int, new_level: int, family: str, reason: str, at: float | None = None):
        self._exec("INSERT INTO level_shadow(at, region, old_level, new_level, family, reason) VALUES (?,?,?,?,?,?)",
                   (at or time.time() * 1000, region, old_level, new_level, family, reason))

    def level_shadow_since(self, since_ms: float) -> list[dict]:
        return self._all("SELECT * FROM level_shadow WHERE at >= ? ORDER BY id", (since_ms,))

    def count_decisions_since(self, since_ms: float) -> int:
        return int(self._all("SELECT COUNT(*) AS n FROM decisions WHERE at >= ? AND decision != 'reset'", (since_ms,))[0]["n"])

    def add_feedback(self, report_id: int, label: str, note: str = "", by_user: str = ""):
        self._exec("INSERT INTO report_feedback(report_id, label, note, at, by_user) VALUES (?,?,?,?,?)",
                   (report_id, label, note, time.time() * 1000, by_user))

    def latest_feedback(self) -> dict[int, dict]:
        """제보 번호 → 가장 최근 표시. reset 이면 표시가 없는 것으로 본다."""
        out: dict[int, dict] = {}
        for r in self._all("SELECT * FROM report_feedback ORDER BY id"):
            if r["label"] == "reset":
                out.pop(r["report_id"], None)
            else:
                out[r["report_id"]] = r
        return out

    # ── 통계 보고서용 기록 (중복은 무시하므로 같은 자료를 여러 번 넣어도 된다) ──
    def _many(self, sql: str, rows: list[tuple]) -> int:
        if not rows:
            return 0
        with self.lock:
            before = self.conn.total_changes
            self.conn.executemany(sql, rows)
            self.conn.commit()
            return self.conn.total_changes - before

    def log_warnings(self, rows: list[tuple]) -> int:
        return self._many("""INSERT OR IGNORE INTO warn_log(tm_fc, tm_seq, area_code, area_name, key, warn_var, kind, level, command,
                             cmd_name, cancel, start_time, at, seen_at, src) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)

    def log_sms(self, rows: list[tuple]) -> int:
        return self._many("INSERT OR IGNORE INTO sms_log(sn, at, regions, step, kind, text, seen_at, src) VALUES (?,?,?,?,?,?,?,?)", rows)

    def log_hazards(self, rows: list[tuple]) -> int:
        return self._many("INSERT OR IGNORE INTO hazard_log(kind, key, at, summary, data, seen_at) VALUES (?,?,?,?,?,?)", rows)

    def log_obs(self, rows: list[tuple]) -> int:
        """관측소별 하루 최댓값을 늘려 간다 (기온은 최저도). 값이 없는(None) 쪽은 있는 쪽을 따른다."""
        big = lambda c: f"{c}=max(coalesce({c}, excluded.{c}), coalesce(excluded.{c}, {c}))"
        small = lambda c: f"{c}=min(coalesce({c}, excluded.{c}), coalesce(excluded.{c}, {c}))"
        sets = ", ".join([big(c) for c in ("rain_day", "rain_1h", "wind", "gust", "ta_max", "snow", "snow24")] + [small("ta_min")])
        return self._many(f"""INSERT INTO obs_daily(day, src, stn, name, lat, lon, rain_day, rain_1h, wind, gust, ta_min, ta_max, snow, snow24, updated_at)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                              ON CONFLICT(day, src, stn) DO UPDATE SET {sets}, updated_at=excluded.updated_at""", rows)

    def day_temps(self, day: str, day_start_ms: float) -> dict:
        """그날 AWS 관측소별 최고·최저 기온 (obs_daily) 과, 그날 서버가 처음 켜져 있던 시각 (그 전 기온은 기록이 없음)."""
        rows = self._all("SELECT stn, name, lat, lon, ta_max, ta_min FROM obs_daily WHERE day=? AND src='aws' AND lat IS NOT NULL "
                         "AND (ta_max IS NOT NULL OR ta_min IS NOT NULL)", (day,))
        since = self._all("SELECT MIN(start_at) AS s FROM uptime WHERE end_at >= ?", (day_start_ms,))
        s = since[0]["s"] if since and since[0]["s"] is not None else None
        return {"rows": rows, "since": max(s, day_start_ms) if s else None}

    def uptime_beat(self, seg_id: int | None, run: str, now: float, ok: bool) -> int:
        """가동 구간을 이어 붙인다. seg_id 가 있으면 그 줄의 끝 시각만 늘리고, 없으면 새 줄을 만들어 번호를 돌려준다."""
        if seg_id:
            self._exec("UPDATE uptime SET end_at=? WHERE id=?", (now, seg_id))
            return seg_id
        return self._exec("INSERT INTO uptime(run, start_at, end_at, collect_ok) VALUES (?,?,?,?)", (run, now, now, int(ok))).lastrowid

    def record_counts(self) -> dict:
        out = {}
        for t, col in (("warn_log", "at"), ("sms_log", "at"), ("hazard_log", "at"), ("obs_daily", "updated_at"), ("uptime", "end_at")):
            r = self._all(f"SELECT COUNT(*) AS n, MIN({col}) AS first, MAX({col}) AS last FROM {t}")[0]
            out[t] = r
        return out

    def latest_incident_marks(self) -> dict[int, dict]:
        out: dict[int, dict] = {}
        for r in self._all("SELECT * FROM incident_marks ORDER BY id"):
            if r["status"] == "reset":
                out.pop(r["key"], None)
            else:
                out[r["key"]] = r
        return out


def _decode(r: dict) -> dict:
    r["media"] = json.loads(r.get("media") or "[]")
    r["analysis"] = json.loads(r["analysis"]) if r.get("analysis") else None
    return r
