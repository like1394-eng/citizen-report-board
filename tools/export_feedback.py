"""담당자가 '판독 틀림'으로 표시한 제보를 정확도 시험 자료로 내보낸다.

    python tools/export_feedback.py                 # data/feedback_export/<오늘 날짜>/ 에 저장
    python tools/export_feedback.py --dest D:/시험자료

  cases.json    제보 번호, 글, 지역, 시각, 판독 결과(AI·규칙), 담당자 표시(놓침|오탐|등급오류), 사진 파일 이름
  media/        그 제보의 사진·영상 장면 (있으면 복사)
이 자료로 판독 설정(모델·생각 깊이·지침)을 바꿨을 때 틀린 사례가 줄었는지 다시 시험할 수 있다.
"""
import argparse
import json
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import ROOT, load_config  # noqa: E402
from app.db import DB  # noqa: E402


def export(dest: Path, cfg: dict | None = None) -> int:
    cfg = cfg or load_config()
    db = DB(cfg["database"])
    media_src = Path(cfg["media_dir"])
    if not media_src.is_absolute():
        media_src = ROOT / media_src
    out = dest / "media"
    cases = []
    for rid, fb in sorted(db.latest_feedback().items()):
        r = db.get_report(rid)
        if not r:
            continue
        files = [f for m in r["media"] for f in ([m.get("file")] + list(m.get("frames", []))) if f]
        out.mkdir(parents=True, exist_ok=True)
        for fn in files:
            src = media_src / fn
            if src.exists():
                shutil.copy2(src, out / fn)
        a = r.get("analysis") or {}
        cases.append({"id": rid, "label": fb["label"], "note": fb.get("note") or "", "marked_at": fb["at"],
                      "region": r["region"], "posted_at": r["posted_at"], "text": r.get("text") or "", "media": files,
                      "analyzer": r.get("analyzer"), "result": {k: a.get(k) for k in ("relevant", "disaster_type", "severity", "media_severity", "confidence", "summary", "flags")}})
    db.conn.close()
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "cases.json").write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(cases)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=None)
    args = ap.parse_args()
    d = Path(args.dest) if args.dest else ROOT / "data" / "feedback_export" / date.today().isoformat()
    print(f"판독 틀림 표시 {export(d)}건을 {d} 에 저장했습니다.")
