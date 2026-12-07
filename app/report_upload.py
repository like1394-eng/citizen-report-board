"""보고서 사이트(Netlify)에 보고서 파일을 올린다 (서버 PC → 인터넷, 나가는 방향만).

- 올릴 곳·키는 config.yaml 의 reports.upload 와 환경변수 REPORT_UPLOAD_KEY (업로드 전용 키, 읽기 권한 없음).
- 올린 기록은 보고서 폴더의 _uploaded.json 에 남겨, 파일이 바뀐 것·못 올린 것만 다시 올린다.
- 실패해도 보고서 생성에는 영향이 없다 (다음에 다시 시도).
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .reports import out_dir, rcfg

log = logging.getLogger("report_upload")
STATE = "_uploaded.json"
_NAME = re.compile(r"^\d{4}-\d{2}(-\d{2})?_(주간|야간|월보)\.(hwpx|pdf)$")


def ucfg(cfg: dict) -> dict:
    return rcfg(cfg).get("upload", {}) or {}


def enabled(cfg: dict) -> tuple[bool, str]:
    u = ucfg(cfg)
    if not u.get("enabled"):
        return False, "보고서 사이트 올리기 꺼짐"
    if not str(u.get("url") or "").startswith("https://"):
        return False, "보고서 사이트 주소(reports.upload.url) 없음"
    if not os.environ.get(u.get("key_env") or "REPORT_UPLOAD_KEY"):
        return False, "업로드 키(REPORT_UPLOAD_KEY) 없음"
    return True, ""


def candidates(cfg: dict) -> list[Path]:
    base = out_dir(cfg)
    found = []
    for p in sorted(base.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/*")):
        if p.is_file() and _NAME.match(p.name):
            found.append(p)
    return found


def _sig(p: Path) -> list:
    s = p.stat()
    return [s.st_size, int(s.st_mtime)]


def pending(cfg: dict) -> list[Path]:
    base = out_dir(cfg)
    try:
        done = json.loads((base / STATE).read_text(encoding="utf-8"))
    except Exception:
        done = {}
    return [p for p in candidates(cfg) if done.get(p.relative_to(base).as_posix()) != _sig(p)]


def put(cfg: dict, rel: str, data: bytes, timeout: float = 60) -> tuple[bool, str]:
    u = ucfg(cfg)
    key = os.environ.get(u.get("key_env") or "REPORT_UPLOAD_KEY", "")
    url = u["url"].rstrip("/") + "/api/upload?path=" + urllib.parse.quote(rel, safe="/")
    req = urllib.request.Request(url, data=data, method="PUT", headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/octet-stream", "User-Agent": "report-uploader"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200, ""
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} {e.read()[:120].decode('utf-8', 'replace')}"
    except Exception as e:
        return False, str(e)[:150]


def sync(cfg: dict, only_new: bool = True) -> dict:
    """올릴 것이 있으면 올린다. 돌려주는 값: {sent, failed, skipped(이유)}"""
    ok, why = enabled(cfg)
    if not ok:
        return {"sent": 0, "failed": 0, "skipped": why}
    base = out_dir(cfg)
    try:
        done = json.loads((base / STATE).read_text(encoding="utf-8"))
    except Exception:
        done = {}
    files = pending(cfg) if only_new else candidates(cfg)
    sent = failed = 0
    last = ""
    for p in files:
        rel = p.relative_to(base).as_posix()
        good, err = put(cfg, rel, p.read_bytes())
        if good:
            done[rel] = _sig(p)
            sent += 1
            log.info("보고서 사이트에 올림: %s", rel)
        else:
            failed += 1
            last = err
            log.warning("보고서 사이트 올리기 실패(%s): %s", rel, err)
            if err.startswith("HTTP 401"):          # 키가 틀렸으면 나머지도 실패하므로 멈춘다
                break
    if sent:
        (base / STATE).write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"sent": sent, "failed": failed, "skipped": "", "error": last}
