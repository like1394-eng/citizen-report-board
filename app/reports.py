"""통계 보고서 파일 만들기 (근무별·월별): 블록(report_doc) → 마크다운(report_md) → kordoc → 한글(hwpx) → PDF.

  저장 위치: data/reports/YYYY/MM/  (config.yaml 의 reports.dir 로 바꿀 수 있다)
    2026-11-20_주간.hwpx / .pdf      11/20 08:00~17:00, 17시에 생성
    2026-11-20_야간.hwpx / .pdf      11/20 17:00~11/21 08:00, 11/21 08시에 생성
    2026-11_월보.hwpx / .pdf         12/01 08시에 생성
  만드는 데 쓴 마크다운·그림은 data/reports/_work/ 에 남긴다 (문제가 생겼을 때 다시 만들어 볼 수 있게).

한글(hwpx)은 kordoc(report_engine 폴더, Node.js 20 이상)이 만든다. 서버 PC 에 한글 프로그램이 없어도 된다.
PDF 는 kordoc 이 hwpx 를 그려서 Edge/Chrome 으로 저장한다. PDF 를 못 만들어도 한글 파일은 남긴다.
"""
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

from .config import ROOT
from .report_md import to_markdown

log = logging.getLogger("reports")

BROWSERS = [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe"]


def rcfg(cfg: dict) -> dict:
    return (cfg or {}).get("reports", {}) or {}


def out_dir(cfg: dict) -> Path:
    d = rcfg(cfg).get("dir") or "data/reports"
    p = Path(d)
    return p if p.is_absolute() else ROOT / p


def node_exe() -> str | None:
    return shutil.which("node") or next((p for p in (r"C:\Program Files\nodejs\node.exe",) if os.path.exists(p)), None)


def kordoc_cli() -> Path:
    return ROOT / "report_engine" / "node_modules" / "kordoc" / "dist" / "cli.js"


def browser(cfg: dict) -> str | None:
    want = rcfg(cfg).get("browser")
    for p in ([want] if want else []) + BROWSERS:
        p = os.path.expandvars(p)
        if p and os.path.exists(p):
            return p
    return None


def engine_status(cfg: dict) -> dict:
    """보고서 엔진 준비 상태 (상황판·점검 도구에서 보여 줄 말)."""
    node, cli = node_exe(), kordoc_cli()
    problems = []
    if not node:
        problems.append("Node.js 가 없습니다 (nodejs.org 에서 LTS 설치)")
    if not cli.exists():
        problems.append("kordoc 이 설치되지 않았습니다 (report_engine 폴더에서 npm install --omit=optional)")
    if not browser(cfg):
        problems.append("PDF 용 Edge/Chrome 을 찾지 못했습니다 (한글 파일만 만듭니다)")
    return {"node": node, "kordoc": str(cli) if cli.exists() else None, "browser": browser(cfg), "problems": problems}


def _run(args: list[str], timeout: int = 180) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, cwd=str(ROOT / "report_engine"),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return -1, f"{timeout}초 안에 끝나지 않음"
    except OSError as e:
        return -1, f"{type(e).__name__}: {e}"
    text = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
    return p.returncode, text


def hancom_installed() -> bool:
    """이 PC 에 한글(Hancom Office)이 있으면 PDF 를 한글로 만든다 (화면에서 여는 모양과 똑같다)."""
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "HWPFrame.HwpObject"))
        return True
    except OSError:
        return False


# 한글 자동화가 응답하지 않으면(서버 PC 에서 '접근 허용' 확인 창이 떠서 멈춤 등) 한동안 한글을 쓰지 않는다:
# 쪽·줄 맞춤은 건너뛰고 PDF 는 브라우저로 만든다 — 보고서가 늦어지거나 빠지지 않게. 서버를 다시 켜면 처음부터 다시 시도.
HANCOM_PAUSE_SEC = 6 * 3600
_HANCOM = {"until": 0.0, "why": ""}


def hancom_pause(why: str) -> None:
    _HANCOM.update(until=time.time() + HANCOM_PAUSE_SEC, why=why)
    log.warning("한글 자동화를 %d시간 쉰다 (%s). 쪽·줄 맞춤은 건너뛰고 PDF 는 브라우저로 만든다", HANCOM_PAUSE_SEC // 3600, why)


def hancom_usable() -> bool:
    return hancom_installed() and time.time() >= _HANCOM["until"]


def kill_hwp_automation() -> int:
    """자동화로 띄운 한글(명령줄에 -Automation)만 닫는다. 변환이 끝나도 숨은 한글이 남아 있으면 다음 변환이 거기에 붙어 멈추기 때문.
    사용자가 직접 연 한글 창은 건드리지 않는다."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='Hwp.exe'\" | Where-Object { $_.CommandLine -like '*-Automation*' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }")
    code, text = _run(["powershell", "-NoProfile", "-Command", ps], timeout=30)
    return len([x for x in text.split() if x.isdigit()])


def pdf_with_hancom(hwpx: Path, pdf: Path) -> tuple[bool, str]:
    text, timeouts = "", 0
    for _ in range(2):                                # 한 번 실패하면 남은 한글을 정리하고 한 번 더
        kill_hwp_automation()
        code, text = _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "ops" / "hwpx_to_pdf.ps1"),
                           "-File", str(hwpx), "-Pdf", str(pdf)], timeout=90)
        kill_hwp_automation()
        if code == 0 and pdf.exists() and pdf.stat().st_size > 0:
            return True, text
        timeouts += "끝나지 않음" in text
    if timeouts >= 2:                                 # 두 번 다 응답 없음(확인 창 등) → 한동안 한글을 쓰지 않는다
        hancom_pause("PDF 변환 응답 없음")
    return False, text


def pdf_with_browser(hwpx: Path, pdf: Path, title: str, cfg: dict, work: Path) -> tuple[bool, str]:
    """kordoc 이 hwpx 를 HTML 로 그리고, Edge/Chrome 이 그 HTML 을 PDF 로 저장한다 (상황판 전체화면 창과 겹치지 않게 따로 된 프로필로)."""
    html = work / (hwpx.stem + ".html")
    code, text = _run([node_exe(), str(kordoc_cli()), "render", str(hwpx), "--format", "html", "-o", str(html), "--title", title, "--silent"])
    if code != 0 or not html.exists():
        return False, "HTML 변환 실패: " + _tail(text)
    prof = out_dir(cfg) / "_work" / "_browser"
    args = [browser(cfg), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            "--disable-background-networking", "--disable-component-update", "--disable-sync", f"--user-data-dir={prof}",
            "--no-pdf-header-footer", f"--print-to-pdf={pdf}", html.as_uri()]
    # 브라우저는 PDF 를 다 쓰고도 한참(1~3분) 안 끝나는 일이 있어, 파일이 다 써지면(크기가 더 늘지 않으면) 바로 닫는다
    import time
    try:
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        return False, f"{type(e).__name__}: {e}"
    size, stable, t0 = -1, 0, time.time()
    try:
        while time.time() - t0 < 150:
            if p.poll() is not None:
                break
            now = pdf.stat().st_size if pdf.exists() else -1
            stable = stable + 1 if now > 0 and now == size else 0
            size = now
            if stable >= 3:                                 # 1.5초 동안 크기가 그대로면 다 쓴 것
                break
            time.sleep(0.5)
    finally:
        if p.poll() is None:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return pdf.exists() and pdf.stat().st_size > 0, f"{time.time() - t0:.0f}초"


def kordoc_args(rep: dict, cfg: dict) -> list[str]:
    k = rcfg(cfg).get("kordoc", {}) or {}
    args = ["--preset", k.get("preset", "report"), "--font", k.get("font", "gothic")]
    if k.get("levels"):
        args += ["--levels", k["levels"]]
    if k.get("pt"):
        args += ["--pt", str(k["pt"])]
    title = next((b for b in rep["blocks"] if b["t"] == "title"), {})
    if title.get("sub"):
        args += ["--report-info", title["sub"]]
    if k.get("footer"):
        args += ["--footer", k["footer"]]
    return args


def make_files(rep: dict, cfg: dict, month_dir: str, template: bool | str = False) -> dict:
    """rep(report_doc 결과) → hwpx·pdf 파일. 돌려주는 값: {hwpx, pdf, md, warnings, error, style}
    template=True 면 한글 파일은 사용자 레퍼런스 틀(app/report_hwpx.py)로, "month" 면 월보 레퍼런스 틀(app/report_month_hwpx.py)로 만든다.
    브라우저 PDF 용 kordoc 원본은 그대로 만든다."""
    base = out_dir(cfg)
    dest = base / month_dir
    work = base / "_work" / rep["file_stem"]
    dest.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    md_path = work / (rep["file_stem"] + ".md")
    md_path.write_text(to_markdown(rep, str(work)), encoding="utf-8")
    out = {"md": str(md_path), "hwpx": None, "pdf": None, "pdf_by": None, "warnings": [], "error": None}
    st = engine_status(cfg)
    if not st["node"] or not st["kordoc"]:
        out["error"] = "; ".join(st["problems"][:2])
        return out
    hwpx = dest / (rep["file_stem"] + ".hwpx")
    code, text = _run([st["node"], str(kordoc_cli()), "generate", str(md_path), "-o", str(hwpx), "--image-dir", str(work),
                       "--json", "--silent", *kordoc_args(rep, cfg)])
    info = _last_json(text)
    if code != 0 or not hwpx.exists():
        out["error"] = "한글 파일 생성 실패: " + _tail(text)
        return out
    out["hwpx"] = str(hwpx)
    raw = work / (rep["file_stem"] + ".kordoc.hwpx")   # 다듬기 전 원본: 브라우저 PDF 는 이것으로 그린다 (kordoc 미리보기가 '나누지 않는 표'를 겹쳐 그림)
    shutil.copyfile(hwpx, raw)
    try:                                              # 표가 쪽 끝에서 끊기거나 그림과 설명이 떨어지지 않게 다듬는다
        from .hwpx_fix import fix_layout
        out["layout"] = fix_layout(str(hwpx), int(rcfg(cfg).get("keep_table_rows", 22)))
    except Exception as e:
        log.warning("쪽 나눔 다듬기 실패(보고서는 그대로 사용): %s", e)
    out["warnings"] = (info or {}).get("warnings", [])
    out["style"] = "kordoc"
    if template:                                      # 레퍼런스 틀로 다시 만든다 (실패하면 kordoc 결과를 그대로 쓴다)
        try:
            if template == "month":                                  # 월보: 사용자가 고친 레퍼런스(app/report_templates/month.hwpx) 틀
                from .report_month_hwpx import build as build_month
                build_month(rep, str(hwpx))
            elif rcfg(cfg).get("fit", True) and hancom_usable():     # 한글로 재 보며 쪽·줄 맞춤 (app/report_fit.py, 1~2분)
                from .report_fit import fit_and_build
                out["fit"] = fit_and_build(rep, str(hwpx), work)
            else:
                from .report_hwpx import build
                build(rep, str(hwpx))
            out["style"] = "reference"
        except Exception as e:  # noqa: BLE001
            log.warning("레퍼런스 틀로 만들기 실패, kordoc 서식으로 둠: %s", e)
            shutil.copyfile(raw, hwpx)
            try:
                from .hwpx_fix import fix_layout
                fix_layout(str(hwpx), int(rcfg(cfg).get("keep_table_rows", 22)))
            except Exception:  # noqa: BLE001
                pass
    pdf = dest / (rep["file_stem"] + ".pdf")
    if pdf.exists():
        pdf.unlink()
    how = rcfg(cfg).get("pdf", "auto")                 # auto: 한글이 있으면 한글, 없으면 브라우저 / hancom / browser / off
    errs = []
    if how in ("auto", "hancom") and hancom_usable():
        ok, text = pdf_with_hancom(hwpx, pdf)
        if ok:
            out["pdf"], out["pdf_by"] = str(pdf), "한글"
        else:
            errs.append("한글: " + _tail(text, 150))
    if not out["pdf"] and how in ("auto", "browser") and st["browser"]:
        ok, text = pdf_with_browser(raw, pdf, rep["title"], cfg, work)
        if ok:
            out["pdf"], out["pdf_by"] = str(pdf), "브라우저"
        else:
            errs.append("브라우저: " + _tail(text, 150))
    if not out["pdf"] and how != "off":
        out["error"] = "PDF 생성 실패(한글 파일은 정상): " + (" / ".join(errs) or "PDF 를 만들 프로그램 없음")
    (work / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _last_json(text: str) -> dict | None:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def _tail(text: str, n: int = 300) -> str:
    return " ".join(text.split())[-n:]


# ── 보고서 만들기 (근무별·월별) 와 자동 생성 시점 ──
def month_dir_of(day: str) -> str:
    return day[:4] + "/" + day[5:7]


def generate_shift(db, cfg: dict, day: str, shift: str) -> dict:
    from .report_doc import shift_report
    rep = shift_report(db, day, shift, cfg)
    style = str(rcfg(cfg).get("shift_style", "reference")).lower()     # reference(사용자 레퍼런스 틀) | kordoc(예전 서식)
    return {"kind": "근무", "stem": rep["file_stem"], **make_files(rep, cfg, month_dir_of(day), template=style == "reference")}


def generate_month(db, cfg: dict, month: str) -> dict:
    from .report_month import month_report
    rep = month_report(db, month, cfg)
    style = str(rcfg(cfg).get("month_style", "reference")).lower()    # reference(사용자 레퍼런스 틀, 2026-11-30) | kordoc(예전 서식)
    return {"kind": "월보", "stem": rep["file_stem"], **make_files(rep, cfg, month.replace("-", "/"), template="month" if style == "reference" else False)}


def existing(cfg: dict, stem: str, month_dir: str) -> bool:
    return (out_dir(cfg) / month_dir / (stem + ".hwpx")).exists()


def due(cfg: dict, now_ms: float) -> list[tuple]:
    """지금 만들어야 하는(끝났는데 아직 파일이 없는) 보고서. 서버가 꺼져 있던 동안 끝난 근무도 catchup_days 일 안이면 만든다.
    돌려주는 값: [("shift", 날짜, 주간|야간) | ("month", 'YYYY-MM')] 오래된 것부터."""
    from datetime import timedelta
    from .report_stats import SHIFTS, kst, shift_range
    c = rcfg(cfg)
    grace = float(c.get("grace_min", 3)) * 60000          # 근무가 끝나고 늦게 들어온 제보까지 반영되도록 조금 기다린다
    since = str(c.get("start_date", "2026-11-20"))         # 이 날짜 전 근무는 자동으로 만들지 않는다 (기록 저장 시작 전)
    today = kst(now_ms).date()
    out = []
    for back in range(int(c.get("catchup_days", 2)), -1, -1):
        d = (today - timedelta(days=back)).isoformat()
        if d < since:
            continue
        for sh in SHIFTS:
            a, b = shift_range(d, sh)
            if b + grace <= now_ms and not existing(cfg, f"{d}_{sh}", month_dir_of(d)):
                out.append(("shift", d, sh))
    first = today.replace(day=1)
    prev = (first - timedelta(days=1)).strftime("%Y-%m")
    month_at = kst(now_ms).replace(day=1, hour=int(c.get("month_hour", 8)), minute=0, second=0, microsecond=0).timestamp() * 1000
    if now_ms >= month_at + grace and prev >= since[:7] and not existing(cfg, f"{prev}_월보", prev.replace("-", "/")):
        out.append(("month", prev))
    return out
