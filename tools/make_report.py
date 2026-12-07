r"""통계 보고서를 직접 만든다 (서버가 켜져 있어도 된다). 서버는 근무가 끝날 때 자동으로 만들고, 이 도구는 다시 만들거나 지난 것을 만들 때 쓴다.

    py -3.12 tools\make_report.py --shift 2026-11-20 주간     # 근무별 (주간 08~17시 / 야간 17~다음 날 08시)
    py -3.12 tools\make_report.py --month 2026-11            # 월보
    py -3.12 tools\make_report.py --due                      # 끝났는데 아직 없는 보고서 모두
    py -3.12 tools\make_report.py --check                    # 보고서 엔진(Node.js·kordoc·PDF) 준비 상태만 보기

결과: data\reports\2026\11\2026-11-20_주간.hwpx / .pdf  (같은 이름이 있으면 새로 덮어쓴다)
처음 한 번: Node.js LTS 설치 → report_engine 폴더에서  npm install --omit=optional
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import reports  # noqa: E402
from app.config import load_config  # noqa: E402
from app.db import DB  # noqa: E402


def show(res: dict) -> None:
    print(f"  {res.get('stem')}: 한글 {res.get('hwpx') or '실패'}")
    print(f"  {'':{len(res.get('stem') or '')}}  PDF  {res.get('pdf') or '없음'}" + (f" ({res.get('pdf_by')})" if res.get("pdf_by") else ""))
    if res.get("error"):
        print("  ※ " + res["error"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shift", nargs=2, metavar=("날짜", "주간|야간"))
    ap.add_argument("--month", metavar="YYYY-MM")
    ap.add_argument("--due", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    cfg = load_config()
    st = reports.engine_status(cfg)
    print(f"보고서 엔진: Node.js {st['node'] or '없음'} / kordoc {'있음' if st['kordoc'] else '없음'} / "
          f"PDF {'한글' if reports.hancom_installed() else (st['browser'] or '없음')}")
    for p in st["problems"]:
        print("  ※ " + p)
    print(f"저장 위치: {reports.out_dir(cfg)}")
    if a.check:
        return
    db = DB(cfg["database"])
    t = time.time()
    if a.shift:
        if a.shift[1] not in ("주간", "야간"):
            sys.exit("근무는 주간 또는 야간")
        show(reports.generate_shift(db, cfg, a.shift[0], a.shift[1]))
    elif a.month:
        show(reports.generate_month(db, cfg, a.month))
    elif a.due:
        items = reports.due(cfg, time.time() * 1000)
        print(f"만들 보고서 {len(items)}개")
        for it in items:
            show(reports.generate_shift(db, cfg, it[1], it[2]) if it[0] == "shift" else reports.generate_month(db, cfg, it[1]))
    else:
        ap.print_help()
        return
    print(f"걸린 시간 {time.time() - t:.0f}초")


if __name__ == "__main__":
    main()
