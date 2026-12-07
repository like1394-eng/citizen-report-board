"""판정 기록(DB)과 사진을 백업한다. 서버가 켜져 있어도 안전하게 복사한다.

    python tools/backup.py                      # backups/ 아래에 오늘 날짜로 저장
    python tools/backup.py --dest D:/백업        # 저장 위치 지정 (외장 디스크·공유 폴더 권장)
    python tools/backup.py --keep 30            # DB 백업을 30일치 보관 (기본 14)

  backups/YYYY-MM-DD/jebotalk.db   그날의 DB 사본 (오래된 것은 자동 삭제)
  backups/media/                   사진·영상 (새로 생긴 파일만 추가, 지우지 않음)
"""
import argparse
import shutil
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import ROOT, load_config  # noqa: E402


def backup(dest: Path, keep_days: int, cfg: dict | None = None, today: date | None = None) -> dict:
    cfg = cfg or load_config()
    today = today or date.today()
    day = dest / today.isoformat()
    day.mkdir(parents=True, exist_ok=True)
    # sqlite 의 backup 기능: 쓰는 중인 DB 를 깨뜨리지 않고 일관된 사본을 만든다
    src = sqlite3.connect(cfg["database"])
    out = sqlite3.connect(day / "jebotalk.db")
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    # 사진·영상: 이름이 해시라서 같은 이름이면 같은 파일. 없는 것만 복사한다
    media_dest = dest / "media"
    media_dest.mkdir(exist_ok=True)
    copied = 0
    for f in Path(cfg["media_dir"]).glob("*"):
        if f.is_file() and not (media_dest / f.name).exists():
            shutil.copy2(f, media_dest / f.name)
            copied += 1
    # 오래된 DB 사본 정리 (날짜 폴더만)
    removed = []
    for d in dest.iterdir():
        try:
            old = date.fromisoformat(d.name)
        except ValueError:
            continue
        if d.is_dir() and old < today - timedelta(days=keep_days):
            shutil.rmtree(d)
            removed.append(d.name)
    return {"db": str(day / "jebotalk.db"), "media_copied": copied, "removed": removed}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=str(ROOT / "backups"))
    ap.add_argument("--keep", type=int, default=14)
    a = ap.parse_args()
    r = backup(Path(a.dest), a.keep)
    print(f"DB 백업: {r['db']}\n사진·영상 새로 복사: {r['media_copied']}개\n오래되어 지운 백업: {r['removed'] or '없음'}")
