r"""보고서를 임시로 다시 만들어 본다 (시험용). 실제 자동 생성과 같은 과정 — 레퍼런스 틀 → 한글로 쪽·줄 맞춤 → 한글 PDF.
결과는 임시 폴더에만 저장하고, 기존 보고서(data\reports)를 덮어쓰지 않으며, 보고서 사이트에도 올리지 않는다.
한글 '접근 허용' 확인 창이 뜨는지 확인할 때 쓴다 (창이 뜨면 누르기 전에 화면을 찍는다).

    py -3.12 tools\test_report_temp.py                  # 가장 최근에 끝난 근무
    py -3.12 tools\test_report_temp.py 2026-11-23 주간  # 날짜·근무 지정
"""
import copy
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import reports  # noqa: E402
from app.config import load_config  # noqa: E402
from app.db import DB  # noqa: E402
from app.report_stats import kst, shift_range  # noqa: E402


def last_shift(now_ms: float) -> tuple[str, str]:
    from datetime import timedelta
    today = kst(now_ms).date()
    best = None
    for back in (0, 1, 2):
        d = (today - timedelta(days=back)).isoformat()
        for sh in ("주간", "야간"):
            a, b = shift_range(d, sh)
            if b <= now_ms and (best is None or b > best[2]):
                best = (d, sh, b)
    return best[0], best[1]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    day, shift = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else last_shift(time.time() * 1000)
    cfg = copy.deepcopy(load_config())
    out = Path(tempfile.gettempdir()) / "jebotalk_report_test"
    cfg["reports"]["dir"] = str(out)                                   # 임시 폴더에만
    cfg["reports"].setdefault("upload", {})["enabled"] = False         # 사이트에 올리지 않음
    print(f"시험 보고서: {day} {shift} → {out}")
    print(f"한글 있음: {reports.hancom_installed()} / 레퍼런스 틀: {cfg['reports'].get('shift_style', 'reference')} / 쪽·줄 맞춤: {cfg['reports'].get('fit', True)}")
    print("한글 확인 창이 뜨면 누르기 전에 Win+Shift+S 로 화면을 찍어 주세요.\n")
    t = time.time()
    r = reports.generate_shift(DB(cfg["database"]), cfg, day, shift)
    print(f"\n걸린 시간 {time.time() - t:.0f}초")
    print(f"한글 파일: {r.get('hwpx')}")
    print(f"PDF: {r.get('pdf')} ({r.get('pdf_by') or '없음'})")
    fit = r.get("fit") or {}
    print(f"쪽·줄 맞춤: {'함' if fit.get('ok') else '못 함/건너뜀'} (한글 재기 {fit.get('runs', 0)}번)")
    if reports._HANCOM.get("why"):
        print(f"※ 한글 자동화 멈춤 감지: {reports._HANCOM['why']} → 쪽·줄 맞춤 건너뛰고 PDF 는 브라우저로 만들었음")
    if r.get("error"):
        print("※ " + r["error"])
    if r.get("pdf") and os.name == "nt":
        os.startfile(r["pdf"])                                          # 만든 PDF 를 열어 보여 준다


if __name__ == "__main__":
    main()
