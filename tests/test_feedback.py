"""'판독 틀림' 표시: 저장·취소, 내보내기."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db import DB  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import export_feedback  # noqa: E402


def mk(tmp):
    db = DB(str(Path(tmp) / "t.db"))
    rid = db.insert_report({"source_id": "s1", "region_raw": "서울 중구", "region": "서울 중구", "province": "서울특별시", "lat": 37.5, "lon": 127.0,
                            "text": "물이 차올라요", "posted_at": 1_800_000_000_000, "media": [{"kind": "image", "file": "a.jpg"}], "origin": "collector", "author": "u1"})
    db.set_analysis(rid, {"relevant": False, "disaster_type": "없음", "severity": 0, "media_severity": 0, "confidence": 0.5, "summary": "x", "flags": []}, "rules", "")
    return db, rid


def test_feedback_latest_and_reset():
    with tempfile.TemporaryDirectory() as tmp:
        db, rid = mk(tmp)
        assert db.latest_feedback() == {}
        db.add_feedback(rid, "놓침")
        db.add_feedback(rid, "등급오류", "침수 심각도 높음")
        assert db.latest_feedback()[rid]["label"] == "등급오류"             # 가장 최근 표시
        db.add_feedback(rid, "reset")
        assert db.latest_feedback() == {}
        db.conn.close()


def test_export_copies_cases_and_media():
    with tempfile.TemporaryDirectory() as tmp:
        db, rid = mk(tmp)
        (Path(tmp) / "media").mkdir()
        (Path(tmp) / "media" / "a.jpg").write_bytes(b"jpg")
        db.add_feedback(rid, "놓침", "침수 사진")
        cfg = {"database": str(Path(tmp) / "t.db"), "media_dir": str(Path(tmp) / "media")}
        db.conn.close()
        n = export_feedback.export(Path(tmp) / "out", cfg)
        cases = json.loads((Path(tmp) / "out" / "cases.json").read_text(encoding="utf-8"))
        assert n == 1 and cases[0]["label"] == "놓침" and cases[0]["media"] == ["a.jpg"] and cases[0]["result"]["relevant"] is False
        assert (Path(tmp) / "out" / "media" / "a.jpg").read_bytes() == b"jpg"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
