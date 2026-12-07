"""상황실 PC에 설치할 '배포 묶음'(zip)을 만든다. 개발 PC에서 시험을 통과한 뒤에 만든다.

    python tools/build_release.py                 # dist/jebotalk-alert-<버전>.zip
    python tools/build_release.py --version 2026.10.22
    python tools/build_release.py --with-wheels   # 파이썬 패키지까지 담는다 (상황실 PC가 인터넷에 못 나갈 때. 이 PC에서 인터넷이 필요)

묶음에 들어가는 것: 프로그램(app, ops, tools, tests), 설치 파일, 기본 설정(config.default.yaml), 관측소 위치 목록.
묶음에 절대 안 들어가는 것: 판정 기록(DB)·사진·로그·백업, 작성자 식별용 salt, API 키 메모, 개인 파일.
  → 운영 기록과 키를 덮어쓰지 않고, 키가 PC 밖으로 새지 않는다.
"""
import argparse
import re
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE_DIRS = ["app", "ops", "tools", "tests", "installers"]      # installers: 파이썬 설치 파일 (서버 PC에 파이썬이 없을 때 설치하기.bat 이 쓴다)
INCLUDE_FILES = ["run.py", "requirements.txt", "requirements-lock.txt", "README.md", "PROJECT_STATUS.md", "설치하기.bat", "00_서버설치_안내.md"]
INCLUDE_DATA = ["data/aws_stations.csv"]                      # 프로그램이 읽는 고정 자료만. data 폴더의 나머지는 이 PC의 운영 기록이다
SKIP_PARTS = {"__pycache__", ".pytest_cache"}
# 어떤 이름이 들어 있으면 만들기를 멈춘다 (실수로 키·기록이 묶이는 것을 막는 마지막 확인)
FORBIDDEN = re.compile(r"(\.db$|\.sqlite|author_salt|API키|\.env$|\.key$|secret|password|data/media|/logs/|/backups/|photo_test|feedback_export)", re.I)


def collect() -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    for d in INCLUDE_DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_PARTS) and p.suffix != ".pyc":
                out.append((p, p.relative_to(ROOT).as_posix()))
    for f in INCLUDE_FILES + INCLUDE_DATA:
        p = ROOT / f
        if p.exists():
            out.append((p, f))
    out.append((ROOT / "config.yaml", "config.default.yaml"))     # 새 PC에서는 이것을 config.yaml 로 복사해서 쓴다 (이미 있으면 덮어쓰지 않는다)
    return out


def build(version: str, with_wheels: bool = False, dest: Path | None = None) -> Path:
    dest = dest or ROOT / "dist"
    dest.mkdir(parents=True, exist_ok=True)
    items = collect()
    bad = [arc for _, arc in items if FORBIDDEN.search("/" + arc)]
    if bad:
        raise SystemExit("묶음에 넣으면 안 되는 파일이 들어 있어 중단합니다: " + ", ".join(bad))
    wheels = []
    if with_wheels:
        wdir = dest / "_wheels"
        wdir.mkdir(exist_ok=True)
        req = ROOT / ("requirements-lock.txt" if (ROOT / "requirements-lock.txt").exists() else "requirements.txt")
        subprocess.run([sys.executable, "-m", "pip", "download", "-r", str(req), "-d", str(wdir), "--disable-pip-version-check", "-q"], check=True)
        wheels = [(p, f"wheels/{p.name}") for p in sorted(wdir.iterdir())]
    out = dest / f"jebotalk-alert-{version}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p, arc in items + wheels:
            z.write(p, arc)
        z.writestr("VERSION", f"{version}\n빌드일 {date.today().isoformat()}\n")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=date.today().strftime("%Y.%m.%d"))
    ap.add_argument("--with-wheels", action="store_true")
    ap.add_argument("--dest", default=None)
    a = ap.parse_args()
    z = build(a.version, a.with_wheels, Path(a.dest) if a.dest else None)
    with zipfile.ZipFile(z) as zf:
        names = zf.namelist()
    print(f"만들었습니다: {z}  ({z.stat().st_size / 1e6:.1f}MB, 파일 {len(names)}개)")
    print("들어 있지 않은 것: 판정 기록·사진·로그·백업·작성자 salt·API 키 메모")
