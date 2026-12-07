r"""보고서 파일을 보고서 사이트(Netlify)에 올린다. 지난 보고서를 한꺼번에 올릴 때도 쓴다.

    py -3.12 tools\upload_reports.py            # 아직 안 올린 것·바뀐 것만
    py -3.12 tools\upload_reports.py --all      # 전부 다시
    py -3.12 tools\upload_reports.py --list     # 올릴 목록만 보기

필요: config.yaml 의 reports.upload.url, 환경변수 REPORT_UPLOAD_KEY (ops\setup_report_key.bat 로 저장)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import report_upload, reports  # noqa: E402
from app.config import load_config  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    cfg = load_config()
    base = reports.out_dir(cfg)
    files = report_upload.candidates(cfg) if a.all else report_upload.pending(cfg)
    print(f"보고서 폴더: {base}\n올릴 파일 {len(files)}개")
    for p in files:
        print("  " + p.relative_to(base).as_posix())
    if a.list:
        return
    ok, why = report_upload.enabled(cfg)
    if not ok:
        sys.exit("※ " + why)
    r = report_upload.sync(cfg, only_new=not a.all)
    print(f"올림 {r['sent']}개, 실패 {r['failed']}개" + (f" ({r['error']})" if r.get("error") else ""))
    sys.exit(1 if r["failed"] else 0)


if __name__ == "__main__":
    main()
