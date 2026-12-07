"""저장된 제보의 지역(region·province·lat·lon)을 region_raw 로 다시 계산한다.
지역 매핑(app/regions.py)을 고친 뒤 이미 쌓인 제보에 반영할 때 쓴다.

    python tools/reresolve_regions.py            # 바뀔 내용만 보여 줌
    python tools/reresolve_regions.py --apply    # DB 백업 후 실제 반영 (서버를 끈 상태에서)
"""
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import regions  # noqa: E402

DB = Path(__file__).resolve().parent.parent / "data" / "jebotalk.db"


def main():
    apply = "--apply" in sys.argv
    con = sqlite3.connect(DB)
    rows = con.execute("SELECT id, region_raw, region, province, lat FROM reports WHERE region_raw IS NOT NULL").fetchall()
    changes = []
    for rid, raw, region, province, lat in rows:
        loc = regions.resolve(raw)
        if (loc["name"], loc["province"], loc["lat"]) != (region, province, lat):
            changes.append((rid, raw, region, loc))
    summary = {}
    for _, raw, old, loc in changes:
        summary.setdefault((raw, old, loc["name"]), 0)
        summary[(raw, old, loc["name"])] += 1
    for (raw, old, new), n in sorted(summary.items()):
        print(f"{n:4}건  {raw!r}: {old!r} -> {new!r}")
    print(f"전체 {len(rows)}건 중 {len(changes)}건 변경" + ("" if apply else " (미리보기, --apply 로 반영)"))
    if apply and changes:
        backup = DB.with_name("jebotalk.pre-regionfix.db")
        shutil.copyfile(DB, backup)
        print("백업:", backup)
        for rid, _, _, loc in changes:
            con.execute("UPDATE reports SET region=?, province=?, lat=?, lon=? WHERE id=?",
                        (loc["name"], loc["province"], loc["lat"], loc["lon"], rid))
        con.commit()
        print("반영 완료")


if __name__ == "__main__":
    main()
