"""같은 사람의 반복 제보를 1명으로 세는 기능 시험.
    python tests/test_authors.py
"""
import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.author import anonymize  # noqa: E402
from app.collector.mapping import to_report  # noqa: E402
from app.db import DB  # noqa: E402
from app.scoring import score_regions  # noqa: E402

SC = {"window_min": 90, "half_life_min": 30, "spike_window_min": 30, "thresholds": {"관심": 1.4, "주의": 2.4, "경계": 3.2, "심각": 4.0},
      "dismiss_rearm": 0.6}
NOW = 1_000_000_000_000.0


def rep(i, author, sev=4, ago=2, conf=0.9, dtype="침수", media_sev=0):
    return {"id": i, "region": "경기 고양시", "province": "경기도", "lat": 37.0, "lon": 127.0, "status": "done", "author": author,
            "posted_at": NOW - ago * 60000, "media": [{"kind": "image"}] if media_sev else [],
            "analysis": {"relevant": True, "disaster_type": dtype, "severity": sev, "confidence": conf,
                         "media_severity": media_sev, "flags": [], "summary": f"제보{i}"}}


def region(reps):
    return score_regions(reps, {}, SC, {}, NOW)[0]


def test_same_person_counts_once():
    # 같은 사람(A)이 급해서 3번 올림 → 1명
    s = region([rep(1, "A", sev=3), rep(2, "A", sev=4), rep(3, "A", sev=4, conf=0.5)])
    assert s["same"] == 1 and s["repeat_n"] == 2
    dup = {i["id"]: i["author_dup"] for i in s["items"]}
    assert dup == {1: True, 2: False, 3: True}                       # 가장 영향이 큰 2번만 정상 취급
    assert s["spike_n"] == 1


def test_gate_still_blocks_when_one_person_repeats():
    """경계 이상에는 '서로 다른 2명 이상'이 필요하다. 한 사람이 여러 번 올려도 통과하면 안 된다."""
    many = [rep(i, "A", sev=5, conf=0.95, ago=1) for i in range(1, 7)]
    s = region(many)
    assert s["same"] == 1
    assert s["level"] <= 2 and s["gate"] and "1명" in s["gate"]
    two_people = region([rep(1, "A", sev=5, conf=0.95, ago=1), rep(2, "B", sev=5, conf=0.95, ago=1), rep(3, "C", sev=5, conf=0.95, ago=1)])
    assert two_people["same"] == 3 and two_people["gate"] == ""


def test_different_people_still_count():
    s = region([rep(1, "A"), rep(2, "B"), rep(3, "C")])
    assert s["same"] == 3 and s["repeat_n"] == 0 and not any(i["author_dup"] for i in s["items"])
    assert s["spike_n"] == 3


def test_repeat_scores_lower_than_independent_confirmation():
    one = region([rep(1, "A"), rep(2, "A"), rep(3, "A")])
    three = region([rep(1, "A"), rep(2, "B"), rep(3, "C")])
    assert three["score"] > one["score"]


def test_no_author_value_means_each_report_is_separate():
    s = region([rep(1, None), rep(2, None), rep(3, None)])     # 수동 입력·작성자 값 없음
    assert s["same"] == 3 and s["repeat_n"] == 0


def test_escalation_by_same_person_uses_strongest_report():
    """처음 발목(3), 뒤에 허리(4)처럼 한 사람의 상황 악화: 가장 영향이 큰 제보가 점수의 기준."""
    s = region([rep(1, "A", sev=3, ago=20), rep(2, "A", sev=4, ago=1)])
    top = next(i for i in s["items"] if i["top"])
    assert top["id"] == 2 and s["same"] == 1


def test_same_photo_poster_counts_once_for_photo_bonus():
    s1 = region([rep(1, "A", media_sev=4), rep(2, "A", media_sev=4)])
    s2 = region([rep(1, "A", media_sev=4), rep(2, "B", media_sev=4)])
    v = lambda s: next(p["v"] for p in s["parts"] if p["k"].startswith("사진"))
    assert v(s2) > v(s1)


def test_anonymize_is_stable_private_and_optional():
    d = tempfile.mkdtemp()
    db = str(Path(d) / "x.db")
    a1, a2, b = anonymize("user01", db), anonymize("user01", db), anonymize("user02", db)
    assert a1 == a2 and a1 != b and len(a1) == 16
    assert "user01" not in a1                                       # 원본 코드가 그대로 들어가 있지 않음
    assert anonymize(None, db) is None and anonymize("", db) is None and anonymize("None", db) is None
    other = tempfile.mkdtemp()
    assert anonymize("user01", str(Path(other) / "x.db")) != a1       # 다른 설치(다른 salt)에서는 같은 값이 나오지 않음


def test_mapping_extracts_author_only_when_configured():
    item = {"commentNo": "1", "contents": "글", "regTime": "2026-10-20T10:00:00+0900", "userIdNo": "user01",
            "metaInfo": {"description": "경기도 고양시"}}
    f = {"id": "commentNo", "text": "contents", "posted_at": "regTime", "region": "metaInfo.description", "author": "userIdNo"}
    assert to_report(item, f)["author_raw"] == "user01"
    f2 = {k: v for k, v in f.items() if k != "author"}
    assert "author_raw" not in to_report(item, f2)


def test_db_migrates_old_database_and_stores_author():
    d = tempfile.mkdtemp()
    path = str(Path(d) / "old.db")
    con = sqlite3.connect(path)                                      # 작성자 열이 없는 예전 DB
    con.executescript("""CREATE TABLE reports (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT UNIQUE, region_raw TEXT,
        region TEXT, province TEXT, lat REAL, lon REAL, text TEXT, posted_at REAL, collected_at REAL, media TEXT DEFAULT '[]',
        status TEXT DEFAULT 'pending', analysis TEXT, analyzer TEXT, note TEXT, origin TEXT);
        INSERT INTO reports(source_id, region, text, posted_at) VALUES ('old1', '경기 고양시', '예전 제보', 1);""")
    con.commit(); con.close()
    db = DB(path)                                                    # 열었을 때 자동으로 열 추가
    assert db.get_report(1)["author"] is None                        # 기존 제보는 비어 있음
    rid = db.insert_report({"source_id": "new1", "region": "경기 고양시", "posted_at": 2, "author": "abc123"})
    assert db.get_report(rid)["author"] == "abc123"
    DB(path)                                                         # 다시 열어도 오류 없음


def test_service_stores_hash_not_raw_code():
    from app.service import Service
    d = tempfile.mkdtemp()
    cfg = {"database": str(Path(d) / "s.db"), "media_dir": str(Path(d) / "media"),
           "analyzer": {"mode": "rules", "external": {"base_url": "", "model": "x"}, "local": {"base_url": "", "model": ""}},
           "collector": {"mode": "off"}, "official": {"source": "static", "static": []}, "scoring": SC}
    svc = Service(cfg)

    async def go():
        a = await svc.on_report({"source_id": "s1", "region_raw": "경기도 고양시", "text": "t", "posted_at": NOW, "media": [], "author_raw": "user01"})
        b = await svc.on_report({"source_id": "s2", "region_raw": "경기도 고양시", "text": "t2", "posted_at": NOW, "media": [], "author_raw": "user01"})
        c = await svc.on_report({"source_id": "s3", "region_raw": "경기도 고양시", "text": "t3", "posted_at": NOW, "media": []})
        return a, b, c
    a, b, c = asyncio.run(go())
    ra, rb, rc = (svc.db.get_report(x) for x in (a, b, c))
    assert ra["author"] == rb["author"] and ra["author"] and "user01" not in ra["author"]
    assert rc["author"] is None
    raw_in_db = sqlite3.connect(cfg["database"]).execute("select count(*) from reports where author='user01'").fetchone()[0]
    assert raw_in_db == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
