"""근무별 보고서(레퍼런스 틀)의 쪽·줄 맞춤: 한글로 열어 쪽 나눔·줄 바꿈을 재 보고, 고쳐서 다시 만든다 (한글이 있는 PC 에서만).

사용자 요청 (2026-11-23, 서버 PC 첫 보고서를 보고):
  1) 쪽 아래에 빈 곳이 크게 남으면(다음 표·그래프가 통째로 다음 쪽으로 넘어감) 그 쪽의 그래프·표·항목 간격을 늘려 채운다.
  2) □ 묶음(□ + ㅇ)의 한두 줄만 다음 쪽으로 넘어가면 그 장의 줄 간격을 줄여 같은 쪽에 넣는다. 안 되면 묶음째 다음 쪽으로.
  3) ㅇ 문단의 마지막 줄에 몇 글자만 넘어가면(-9.9℃) 자간을 넘친 만큼만 좁혀(최대 -12%) 한 줄로.
  4) 쉼표로 나열한 항목이 중간에서 갈라지면('…(최근 1시간 2' / '명)'): 넘어간 글자가 몇 자뿐이면 자간으로 끌어올리고,
     아니면 그 항목 앞(쉼표 뒤)에서 줄을 바꾼다 (한글의 묶음 빈칸은 줄 바꿈을 막지 못해 줄 바꿈을 직접 넣는다).
  5) 표 칸이 두 줄이 되면(서울 영등포구 → '구'만 아래 줄) 한 줄이 되는 만큼만 그 칸의 자간을 좁힌다(최대 -15%, 더 좁혀야 하면 두 줄 그대로).
재는 방법: ops/hwpx_measure.ps1 — 쪽마다 맨 위 문단, ㅇ 문단마다 줄이 시작하는 글자 위치, 표 칸마다 줄 수. 한 번 재는 데 약 5초.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from .report_hwpx import Fit, Template

log = logging.getLogger("report_fit")
ROOT = Path(__file__).resolve().parent.parent
SHORT_TAIL = 8            # 마지막 줄 글자 수가 이 이하이면 '몇 글자만 넘어감'
MAX_PCT = 12              # 자간을 좁히는 한도(%) — 더 좁히면 글자가 붙어 보인다
MAX_CELL_PCT = 15         # 표 칸 자간 한도(%): 사용자가 직접 조정한 -13% 는 잘 읽힌다
CELL_SIDE = 1380          # 칸 폭에서 글이 못 쓰는 폭(HWPUNIT): 좌우 안여백 510씩 + 실제로 한글이 남기는 폭 360 (서울 영등포구 12% 에서 한 줄로 맞춤)
BASE_LINE = {1: 160}      # 장별 □·ㅇ 기본 줄 간격 (레퍼런스: Ⅰ 160%, 나머지 180%)
MIN_LINE = {1: 140}
MAX_RUNS = 20             # 한글로 재는 횟수 한도 (한 번 약 5초, 보고서 하나에 2분 안)


def _base_line(sec: int) -> int:
    return BASE_LINE.get(sec, 180)


def _min_line(sec: int) -> int:
    return MIN_LINE.get(sec, 150)


def _as_list(v) -> list:
    return v if isinstance(v, list) else [v]


def measure(hwpx: Path, paras: list[int], json_path: Path, cells: bool = False) -> dict | None:
    from .reports import _run, hancom_pause, kill_hwp_automation
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "ops" / "hwpx_measure.ps1"),
            "-File", str(hwpx), "-Json", str(json_path), "-Paras", ",".join(map(str, paras))] + (["-Cells"] if cells else [])
    timeouts = 0
    for attempt in range(3):                                 # 실패했을 때만 남은 한글을 정리하고 다시 (매번 정리하면 느리다)
        code, text = _run(args, timeout=60)
        if code == 0 and json_path.exists():
            break
        kill_hwp_automation()
        timeouts += "끝나지 않음" in text
        if timeouts >= 2:                                     # 한 번은 우연한 멈춤일 수 있어 정리하고 다시, 두 번이면 확인 창 등 → 한동안 쉰다
            hancom_pause("쪽·줄 재기 응답 없음")
            break
    if code != 0 or not json_path.exists():
        log.warning("한글로 쪽·줄 재기 실패: %s", " ".join(text.split())[-200:])
        return None
    d = json.loads(json_path.read_text(encoding="utf-8-sig"))
    starts = d.get("page_starts") or []
    if starts and not isinstance(starts[0], list):          # 한 쪽뿐이면 PowerShell 이 [[…]] 을 […] 로 펴서 준다
        starts = [starts]
    lines = {int(k): {"len": int(v["len"]), "starts": [int(x) for x in _as_list(v["starts"])]} for k, v in (d.get("lines") or {}).items()}
    return {"pages": int(d.get("pages") or 0), "starts": [tuple(int(x) for x in s) for s in starts], "lines": lines,
            "cells": [{"len": int(c["len"]), "n": int(c["n"])} for c in _as_list(d.get("cells") or [])]}


@lru_cache(maxsize=None)
def _font(bold: bool, size100: int):
    from PIL import ImageFont
    name = "malgunbd.ttf" if bold else "malgun.ttf"
    return ImageFont.truetype(str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name), size100)


def cell_need_pct(text: str, width: int, size: float, bold: bool = False) -> int:
    """칸 글을 한 줄로 만들려면 자간을 몇 % 좁혀야 하나 (맑은 고딕 글자 폭으로 계산, 0 = 이미 한 줄). 한글로 재서 확인한다."""
    if not text:
        return 0
    try:
        w = _font(bold, int(size * 100)).getlength(text) / 100        # pt
    except OSError:
        w = len(text) * size                                          # 글꼴이 없으면 글자마다 크기만큼
    over = w - (width - CELL_SIDE) / 100
    return 0 if over <= 0 else math.ceil(100 * over / (len(text) * size))


def _sub_texts(rep: dict) -> dict:
    """ㅇ 문단·표 안내문 열쇠 → 글 (report_hwpx.Template.build 와 같은 번호 매김)."""
    out, sec, last_table = {}, 0, ""
    for b in rep["blocks"]:
        if b["t"] == "table":
            last_table = "type" if b["head"][0] == "유형" else "reg"
        elif b["t"] == "note" and b.get("kind") == "table":
            out[("tnote", last_table)] = "※ " + b["text"]
        if b["t"] == "h":
            sec += 1
        elif b["t"] == "bullets":
            s = max(sec, 1)
            for gi, x in enumerate(b["items"]):
                subs = [] if isinstance(x, str) else [t for t in x[1] if str(t).strip()]
                for j, t in enumerate(subs):
                    out[("sub", s, gi, j)] = str(t)
    return out


def _line_problems(text: str, info: dict) -> tuple[int, int, int, list]:
    """한 ㅇ 문단의 줄 상태: (줄 수, 마지막 줄 글자 수, 첫 줄 글자 수, [(항목 번호, 다음 줄로 넘어간 그 항목 글자 수)]).
    text 는 줄 바꿈('\\n')을 넣은 그대로의 글. 한글은 'ㅇ' 뒤 탭을 8칸으로 세므로 글이 시작하는 위치는 (문단 길이 - 글 길이).
    쉼표 뒤나 넣은 줄 바꿈 뒤에서 바뀐 줄은 문제 아님."""
    starts = info["starts"]
    lead = max(0, info["len"] - len(text))
    n, tail = len(starts), info["len"] - starts[-1]
    per_line = (starts[1] - lead) if n >= 2 else len(text)
    spans, off = [], 0                                       # 항목마다 (시작, 끝) — 구분자 ', ' 와 ',\\n' 은 둘 다 두 글자
    for it in text.replace(",\n", ", ").split(", "):
        spans.append((off, off + len(it)))
        off += len(it) + 2
    probs = []
    for st in starts[1:]:
        c = st - lead
        if c <= 0 or c > len(text) or text[c - 1] == "\n" or text[max(0, c - 2):c] == ", ":
            continue
        idx = next((k for k, (a, b) in enumerate(spans) if a <= c <= b), None)
        if idx is None:
            continue
        mid_word = text[c - 1] != " "                                  # 낱말 중간에서 갈라짐 ('정전단수 / 통신')
        fits_line = (spans[idx][1] - spans[idx][0]) <= per_line * 0.95  # 그 항목이 한 줄에 다 들어갈 만큼 짧은가
        if len(spans) > 1 and fits_line:
            probs.append((idx, spans[idx][1] - c))                     # 짧은 항목이 갈라짐 → 자간 또는 항목 앞 줄 바꿈
        elif mid_word:
            probs.append((-1, spans[idx][1] - c if spans[idx][1] - c <= SHORT_TAIL else c - spans[idx][0]))   # 긴 글의 낱말 중간 → 자간만
        # 한 줄보다 긴 항목이 띄어쓰기 자리에서 바뀐 것은 정상
    return n, tail, per_line, probs


class _Fitter:
    def __init__(self, rep: dict, work: Path, template: Template):
        self.rep, self.work, self.tpl = rep, work, template
        self.runs = 0
        self.texts = _sub_texts(rep)
        img = next((b for b in rep["blocks"] if b["t"] == "img"), None)
        self.chart_base = int(((img or {}).get("chart") or {}).get("height", 0)) or 0

    def run(self, fit: Fit, cells: bool = False) -> tuple[list[tuple], dict | None]:
        self.runs += 1
        path = self.work / f"fit_{self.runs}.hwpx"
        keys = self.tpl.build(self.rep, str(path), fit)
        subs = [i for i, k in enumerate(keys) if k[0] in ("sub", "tnote")]
        return keys, measure(path, subs, self.work / f"fit_{self.runs}.json", cells)

    # ── 5) 표 칸 ──
    def fix_cells(self, fit: Fit, m: dict, st: dict) -> bool:
        """두 줄이 된 표 칸을 한 줄로: 글꼴 폭으로 필요한 자간을 계산하고, 그래도 두 줄이면 1%씩 더(한도까지). 안 되면 되돌린다. 바꾼 것이 있으면 True."""
        ours, seen = self.tpl.last_cells, m.get("cells") or []
        if not ours or not seen:
            return False
        off = len(seen) - len(ours)                                           # 앞쪽에 머리말·쪽번호 같은 칸이 끼어 있다
        pairs = [(o, seen[i + off]) for i, o in enumerate(ours)] if off >= 0 else []
        data = [(o, s) for o, s in pairs if o["kind"]]
        if not data or sum(o["text"] and len(o["text"]) == s["len"] for o, s in data) < 0.9 * sum(1 for o, _ in data if o["text"]):
            log.warning("표 칸 순서를 맞출 수 없어 칸 자간 맞춤을 건너뜀")
            return False
        changed = False
        for o, s in data:
            key = (o["kind"], o["r"], o["c"])
            if st.get(key) == "done" or not o["text"]:
                continue
            if s["n"] < 2:
                continue
            pct = fit.cells.get(key, 0)
            if not pct:
                size, bold = self.tpl.last_styles.get(o["chars"][0], (12, False)) if o["chars"] else (12, False)
                need = cell_need_pct(o["text"], o["width"], size, bold)
                if need > MAX_CELL_PCT + 3:
                    st[key] = "done"                                          # 너무 길다 → 두 줄 그대로
                    continue
                fit.cells[key] = min(max(need, 2), MAX_CELL_PCT)
            elif pct < MAX_CELL_PCT:
                fit.cells[key] = pct + 1                                      # 조금 모자랐다
            else:
                fit.cells.pop(key)                                            # 한도까지 좁혀도 두 줄 → 되돌린다
                st[key] = "done"
            changed = True
        return changed

    # ── 3)·4) 줄 ──
    def fix_lines(self, fit: Fit, keys, m) -> tuple[Fit, list, dict]:
        """ㅇ 문단마다: 넘어간 글자가 몇 자뿐이면(마지막 줄이 짧거나, 항목이 몇 글자만 잘려 내려감) 넘친 만큼 자간을 좁힌다.
        한 번 더(+3%) 해 봐도 안 되면 자간을 되돌리고, 항목 중간에서 갈라진 곳은 그 항목 앞에서 줄을 바꾼다."""
        from .report_hwpx import items_text
        st: dict = {}
        st_cell: dict = {}
        for _ in range(6):
            changed = self.fix_cells(fit, m, st_cell)
            for i, k in enumerate(keys):
                if k[0] not in ("sub", "tnote") or i not in m["lines"]:
                    continue
                text = items_text(self.texts.get(k, ""), fit.breaks.get(k))
                n, tail, per_line, probs = _line_problems(text, m["lines"][i])
                s = st.setdefault(k, {"n0": n, "tries": 0})
                if s.get("done"):
                    continue
                if not probs and (n == 1 or tail > SHORT_TAIL or n < s["n0"]):
                    s["done"] = True
                    continue
                short = probs[0][1] if probs else tail                # 끌어올려야 할 글자 수
                pct = fit.condense.get(k, 0)
                if short <= SHORT_TAIL and s["tries"] < 2 and not fit.breaks.get(k):
                    # 숫자·괄호·쌍점은 한글보다 좁아 넘친 글자 수 그대로 계산하면 너무 많이 좁힌다 → 0.65 배로 잡고, 안 되면 +3%
                    need = max(3, math.ceil(65 * short / max(per_line, 1)) + 1) if s["tries"] == 0 else pct + 3
                    if need <= MAX_PCT:
                        fit.condense[k] = need
                        s["tries"] += 1
                        changed = True
                        continue
                if pct:
                    fit.condense.pop(k, None)                         # 자간으로 안 되면 되돌린다
                    changed = True
                if probs and probs[0][0] >= 1:                        # 그 항목 앞(쉼표 뒤)에서 줄을 바꾼다
                    fit.breaks[k] = set(fit.breaks.get(k, set())) | {probs[0][0]}
                    s["tries"] = 2
                    changed = True
                else:
                    s["done"] = True                                  # 첫 항목이거나 마지막 항목이 짧을 뿐 → 그대로
            if not changed or self.runs >= MAX_RUNS:
                break
            keys, m2 = self.run(fit, cells=True)
            if not m2:
                break
            m = m2
        return fit, keys, m

    # ── 1)·2) 쪽 ──
    @staticmethod
    def _same_break(m0: dict, m: dict | None, p: int) -> bool:
        return bool(m) and m["pages"] == m0["pages"] and len(m["starts"]) > p and m["starts"][p] == m0["starts"][p]

    def _grow(self, fit: Fit, m0: dict, p: int, lo: float, hi: float, setter):
        """쪽 p 끝까지(다음 쪽 맨 위 문단이 그대로인 한도) 값을 늘린다.
        돌려주는 값: (fit, keys, m, 끝까지 늘려도 남았나) 또는 None(빈 곳이 작아 건드리지 않음)."""
        def attempt(v):
            f = setter(replace(fit, spacing=dict(fit.spacing), lines=dict(fit.lines), row_extra=dict(fit.row_extra), cells=dict(fit.cells)), v)
            keys, m = self.run(f)
            return (f, keys, m) if self._same_break(m0, m, p) else None
        first = lo + (hi - lo) * 0.15
        got = attempt(first)
        if not got:
            return None
        top = attempt(hi) if self.runs < MAX_RUNS else None
        if top:
            return (*top, True)
        a, b = first, hi
        for _ in range(3):
            if self.runs >= MAX_RUNS:
                break
            mid = (a + b) / 2
            r = attempt(mid)
            if r:
                got, a = r, mid
            else:
                b = mid
        return (*got, False)

    def fix_pages(self, fit: Fit, keys, m) -> tuple[Fit, list, dict]:
        p = 1
        while p < len(m["starts"]) and self.runs < MAX_RUNS:
            lst, para, pos = m["starts"][p]
            if lst != 0 or para >= len(keys):
                p += 1
                continue
            k = keys[para]
            # 2) □ 묶음이 쪽 경계에서 갈라짐 → 그 장의 줄 간격을 줄여 같은 쪽에. 안 되면 묶음째 다음 쪽으로
            split = (k[0] == "sub" or (k[0] == "sq" and pos > 0)) and ("sq", k[1], k[2]) not in fit.keep
            if split:
                sec, gi = k[1], k[2]
                mine = [x for x in keys[m["starts"][p - 1][1]:para + 1] if x[0] in ("sq", "sub") and x[1] == sec]   # 그 쪽의 이 장 문단
                line, ok = fit.spacing.get(sec, _base_line(sec)), False
                while line - 10 >= _min_line(sec) and self.runs < MAX_RUNS:
                    line -= 10
                    f = replace(fit, lines={**fit.lines, **{x: line for x in mine}})
                    k2, m2 = self.run(f)
                    if not m2 or len(m2["starts"]) <= p:
                        if m2 and len(m2["starts"]) <= p:                     # 쪽이 하나 줄었다 = 넘친 줄이 들어왔다
                            fit, keys, m, ok = f, k2, m2, True
                            break
                        continue
                    l2, p2, q2 = m2["starts"][p]
                    top = k2[p2] if l2 == 0 and p2 < len(k2) else None
                    still = top is not None and top[0] in ("sub", "sq") and top[1] == sec and top[2] == gi and (top[0] == "sub" or q2 > 0)
                    if not still:
                        fit, keys, m, ok = f, k2, m2, True
                        log.info("쪽 %d: %d장 줄 간격 %d%% 로 묶음을 한 쪽에", p, sec, line)
                        break
                if not ok:
                    fit = replace(fit, keep=fit.keep | {("sq", sec, gi)})
                    keys, m2 = self.run(fit)
                    if not m2:
                        break
                    m = m2
                    log.info("쪽 %d: 묶음(%d장 %d번)을 다음 쪽으로", p, sec, gi)
                continue                                                      # 같은 경계를 다시 본다 (이번엔 빈 곳 채우기)
            # 1) 다음 쪽이 통째로 넘어간 덩어리(표 제목·표·그래프·장 제목·□ 묶음)로 시작 → 이 쪽 아래 빈 곳을 채운다
            #    (빈 곳이 작으면 _grow 의 첫 시험에서 걸러져 건드리지 않는다)
            if pos == 0 and k[0] in ("ttitle", "table", "pic", "h", "blank", "sq"):
                on_page = keys[m["starts"][p - 1][1]:para]
                knobs = []
                if ("pic",) in on_page and self.chart_base:
                    knobs.append((lambda f: f.chart_h or self.chart_base, lambda lo: self.chart_base * 2.2,
                                  lambda f, v: replace(f, chart_h=int(v))))
                for sec in sorted({x[1] for x in on_page if x[0] in ("sq", "sub")})[-1:]:      # 빈 곳에 가까운 항목 줄 간격부터 (이 쪽 문단만)
                    mine = [x for x in on_page if x[0] in ("sq", "sub") and x[1] == sec]
                    knobs.append((lambda f, sec=sec, mine=mine: max([f.lines.get(x, f.spacing.get(sec, _base_line(sec))) for x in mine]),
                                  lambda lo: lo + 40,
                                  lambda f, v, mine=mine: replace(f, lines={**f.lines, **{x: int(v) for x in mine}})))
                for name in [x[1] for x in on_page if x[0] == "table"][-1:]:                   # 그다음 표 줄 높이
                    knobs.append((lambda f, name=name: f.row_extra.get(name, 0), lambda lo: lo + 900,
                                  lambda f, v, name=name: replace(f, row_extra={**f.row_extra, name: int(v)})))
                for get_lo, get_hi, setter in knobs:
                    if self.runs >= MAX_RUNS:
                        break
                    lo = get_lo(fit)
                    r = self._grow(fit, m, p, lo, get_hi(lo), setter)
                    if not r:
                        break                                                 # 빈 곳이 작다
                    fit, keys, m, room = r
                    log.info("쪽 %d 아래 빈 곳 채움", p)
                    if not room:
                        break
            p += 1
        return fit, keys, m


def fit_and_build(rep: dict, out_hwpx: str, work: Path) -> dict:
    """레퍼런스 틀로 만들고, 한글로 재 보며 쪽·줄을 맞춘 최종 파일을 out_hwpx 에 쓴다. 돌려주는 값: {runs, seconds, ok, fit}"""
    t0 = time.time()
    work.mkdir(parents=True, exist_ok=True)
    tpl = Template()
    fitter = _Fitter(rep, work, tpl)
    fit = Fit()
    keys, m = fitter.run(fit, cells=True)                                      # 한글이 응답하지 않으면 m=None → 맞춤 없이 레퍼런스 그대로
    if m:
        fit, keys, m = fitter.fix_lines(fit, keys, m)
        if m:
            fit, keys, m = fitter.fix_pages(fit, keys, m)
    tpl.build(rep, out_hwpx, fit)
    for f in work.glob("fit_*"):                                              # 잰 파일은 지운다
        try:
            f.unlink()
        except OSError:
            pass
    info = {"runs": fitter.runs, "seconds": round(time.time() - t0), "ok": bool(m), "pages": (m or {}).get("pages"),
            "fit": {"chart_h": fit.chart_h, "spacing": fit.spacing, "lines": {"|".join(map(str, k)): v for k, v in fit.lines.items()}, "condense": {"|".join(map(str, k)): v for k, v in fit.condense.items()},
                    "breaks": {"|".join(map(str, k)): sorted(v) for k, v in fit.breaks.items()}, "keep": ["|".join(map(str, k)) for k in fit.keep],
                    "row_extra": fit.row_extra,
                    "cells": {"|".join(map(str, k)): v for k, v in fit.cells.items()}}}
    log.info("보고서 쪽·줄 맞춤: %s", info)
    return info
