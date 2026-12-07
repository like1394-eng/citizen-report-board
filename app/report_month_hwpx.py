"""월보를 사용자가 고친 레퍼런스 한글 파일(app/report_templates/month.hwpx, 2026-11-30)을 틀로 만든다.

근무별 보고서(app/report_hwpx.py)와 같은 방식: 레퍼런스의 글꼴·크기·줄 간격·표 모양·여백(header.xml, 쪽 설정)은 그대로 두고,
본문 문단을 틀로 삼아 그달 글자·숫자·표 줄 수·그래프 그림만 바꿔 넣는다. 모양을 바꾸려면 레퍼런스 파일만 바꿔 끼우면 된다.
틀에서 찾는 것 (글자로 찾으므로 레퍼런스를 고칠 때 아래 글자는 남겨 둔다):
  - 첫 문단: 제목 표('월간 분석 보고' + 기간 줄)와 쪽 설정, 그 뒤 빈 문단
  - 장 제목 표(Ⅰ·Ⅱ… + 장 이름): 장 순서대로 (모자라면 마지막 것)
  - 요약 표('구분' 머리의 4열 표), □(장 첫 항목·다음 항목)·ㅇ 문단, Ⅰ 장 끝 빈 문단
  - 그림 문단과 그 뒤 '※ 설명' 문단 (그림 순서대로), '< … >' 표 제목 문단
  - 자료 표: 머리 첫 칸 글과 열 수로 찾는다 (근무 6 · 유형 7 · 시도 4 · 순위 6 · 지역 5 · 날짜 5 · 재난문자 구분 3 · 날짜 8)
  - ※ 안내문: 표 아래(지역 표 뒤) · 제보 급증일 · [기준], 표 앞 '- 설명' 문단(순서대로), '붙임' 머리 표, 부록 표 뒤 괄호 설명
설정: config.yaml reports.month_style = reference(이 방식, 기본) | kordoc(예전 방식). 틀이 없거나 실패하면 kordoc 으로 만든다.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from .report_hwpx import _LINESEG, _bullet, _cell_text, _cells, _esc, _paras, _png_size, _set_runs, _table, _txt

TEMPLATE = Path(__file__).parent / "report_templates" / "month.hwpx"
NUMERALS = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"
_TBL = re.compile(r"<hp:tbl .*?</hp:tbl>", re.S)


def _has_tbl(p: str) -> bool:
    return "<hp:tbl " in p


def _blank(p: str) -> bool:
    return not _has_tbl(p) and "<hp:pic " not in p and not _txt(p).strip()


def _tbl_key(p: str) -> tuple[str, int] | None:
    """자료 표 문단 → (머리 첫 칸 글, 열 수). 장 제목·제목 표는 None."""
    m = _TBL.search(p)
    if not m:
        return None
    t = m.group(0)
    cols = int(re.search(r'colCnt="(\d+)"', t).group(1))
    tr = re.search(r"<hp:tr>.*?</hp:tr>", t, re.S).group(0)
    first = _txt(_cells(tr)[0]).strip()
    return first, cols


def _is_heading(p: str) -> bool:
    k = _tbl_key(p)
    return bool(k) and k[1] == 3 and re.fullmatch(f"[{NUMERALS}]+", k[0] or "") is not None


SUB_LINE_PT = 440        # ㅇ 한 줄에 들어가는 글 폭(pt, 맑은 고딕 11.5pt 로 잰 값). 실제 한 줄은 이보다 조금 넓다 (안전하게)


def squeeze_sub(text: str, size: float = 11.5) -> bool:
    """ㅇ 글이 한 줄을 조금 넘으면 True: 좁은 글자 모양(레퍼런스의 자간 -7%·장평 95%)으로 한 줄에 넣는다.
    많이 넘쳐 좁혀도 두 줄이면 False (두 줄 그대로가 읽기 낫다). 레퍼런스에서 kordoc·사용자가 같은 방법을 썼다."""
    try:
        from .report_fit import _font
        w = _font(False, int(size * 100)).getlength(text) / 100
    except Exception:  # noqa: BLE001  (글꼴·Pillow 가 없으면 좁히지 않는다)
        return False
    return w > SUB_LINE_PT and w * 0.95 - len(text) * size * 0.07 <= SUB_LINE_PT


def _after_mark(tpl: str, text: str) -> str:
    """'※<tab/>글' 문단의 글 바꾸기: 첫 글 묶음의 탭 뒤에 글이 있으면 거기를, 탭 뒤가 비어 있으면 다음 글 묶음을 바꾼다 (나머지 글은 지운다)."""
    runs = list(re.finditer(r'<hp:run charPrIDRef="\d+">(.*?)</hp:run>', tpl, re.S))
    first = runs[0]
    if re.search(r"<hp:tab [^>]*/>[^<]", first.group(1)) or len(runs) == 1:
        return _bullet(tpl, text)
    head = re.match(r"<hp:p [^>]*>", tpl).group(0)
    second = runs[1].group(0)
    new2 = re.sub(r"<hp:t>.*?</hp:t>", lambda _m: f"<hp:t>{_esc(text)}</hp:t>", second, count=1, flags=re.S)
    return head + first.group(0) + new2 + "</hp:p>"


class MonthTemplate:
    def __init__(self, path: Path = TEMPLATE):
        self.path = Path(path)
        z = zipfile.ZipFile(self.path)
        self.files = {n: z.read(n) for n in z.namelist()}
        self.order = z.namelist()
        x = self.files["Contents/section0.xml"].decode("utf-8")
        i = x.index(">", x.index("<hs:sec")) + 1
        self.head, self.tail = x[:i], x[x.rindex("</hs:sec>"):]
        ps = [_LINESEG.sub("", p) for p in _paras(x[i:x.rindex("</hs:sec>")])]
        self.ps = ps
        self.title = ps[0]
        self.title_gap = ps[1] if _blank(ps[1]) else ""
        self.headings = [p for p in ps if _is_heading(p)]
        self.annex = next(p for p in ps if _has_tbl(p) and "붙임" in _txt(p) and not _is_heading(p))
        self.kpi = next(p for p in ps if _tbl_key(p) == ("구분", 4))
        sq = [k for k, p in enumerate(ps) if _txt(p).startswith("□")]
        first = [k for k in sq if k > 0 and (_is_heading(ps[k - 1]) or _tbl_key(ps[k - 1]) == ("구분", 4))]
        nxt = [k for k in sq if k not in first]
        self.b_first, self.b_next = ps[first[0]], ps[nxt[0] if nxt else first[0]]
        self.b_sub = next(p for p in ps if _txt(p).startswith("ㅇ") and p.count("<hp:run ") == 1)
        two = next((p for p in ps if _txt(p).startswith("ㅇ") and p.count("<hp:run ") == 2), None)   # 뒷부분을 좁힌 ㅇ 문단
        runs2 = re.findall(r'<hp:run charPrIDRef="(\d+)"', two) if two else []
        self.sub_narrow = runs2[1] if len(runs2) == 2 and runs2[0] != runs2[1] else None
        h2 = next(k for k, p in enumerate(ps) if _is_heading(p) and k > ps.index(self.headings[0]))
        self.ch1_gap = ps[h2 - 1] if _blank(ps[h2 - 1]) else ""                       # Ⅰ 장 끝 빈 문단 (레퍼런스대로)
        pics = [k for k, p in enumerate(ps) if "<hp:pic " in p]
        self.pics = [(ps[k], ps[k + 1] if _txt(ps[k + 1]).startswith("※") else "") for k in pics]
        self.ttitle = next(p for p in ps if not _has_tbl(p) and _txt(p).strip().startswith("&lt;"))
        self.tables = {}
        for k, p in enumerate(ps):
            key = _tbl_key(p)
            if key and not _is_heading(p) and p is not self.annex and key != ("구분", 4) and key not in self.tables:
                self.tables[key] = p
        notes = [k for k, p in enumerate(ps) if not _has_tbl(p) and _txt(p).startswith("※") and "<hp:pic " not in ps[k - 1]]
        self.note_table = next((ps[k] for k in notes if _tbl_key(ps[k - 1])), None)       # 표 바로 아래 ※
        self.note_basis = next((ps[k] for k in notes if "[기준]" in _txt(ps[k])), None)
        self.note_plain = next((ps[k] for k in notes if ps[k] is not self.note_table and ps[k] is not self.note_basis), None)
        self.note_plain = self.note_plain or self.note_basis or self.note_table
        self.descs = [p for p in ps if not _has_tbl(p) and _txt(p).startswith("- ")]

    # ── 블록 → 문단 ──
    def _title(self, b: dict) -> str:
        p = self.title
        tcs = _cells(p)
        sub = b.get("sub", "")
        date, _, rest = sub.partition(", ")
        sub_xml = escape(date).replace(" ", "<hp:nbSpace/>") + (", " + escape(rest) if rest else "")
        new0 = _cell_text(tcs[0], [b["text"]])
        new1 = re.sub(r"(<hp:t>).*?(</hp:t>)", lambda m: m.group(1) + sub_xml + m.group(2), tcs[1], count=1, flags=re.S)
        return p.replace(tcs[0], new0, 1).replace(tcs[1], new1, 1)

    def _heading(self, n: int, text: str) -> str:
        tpl = self.headings[min(n - 1, len(self.headings) - 1)]
        tcs = _cells(tpl)
        out = tpl.replace(tcs[0], _cell_text(tcs[0], [NUMERALS[n - 1] if n <= len(NUMERALS) else str(n)]), 1)
        return out.replace(tcs[-1], _cell_text(tcs[-1], [text]), 1)

    def _annex(self, b: dict) -> str:
        tcs = _cells(self.annex)
        out = self.annex.replace(tcs[0], _cell_text(tcs[0], [b.get("label", "붙임")]), 1)
        return out.replace(tcs[-1], _cell_text(tcs[-1], [" " + b["text"]]), 1)

    def _kpi(self, items: list) -> str:
        p = self.kpi
        tbl = _TBL.search(p).group(0)
        trs = re.findall(r"<hp:tr>.*?</hp:tr>", tbl, re.S)
        new = [trs[0]]
        for r, tr in enumerate(trs[1:]):
            pair = items[2 * r:2 * r + 2]
            cells = []
            for c, tc in enumerate(_cells(tr)):
                k = c // 2
                if k >= len(pair):
                    cells.append(_cell_text(tc, [""]))
                    continue
                name, val, extra = pair[k]
                cells.append(_cell_text(tc, [name] if c % 2 == 0 else [val, f" ({extra})" if extra else ""]))
            new.append("<hp:tr>" + "".join(cells) + "</hp:tr>")
        return p.replace(tbl, tbl[:tbl.index("<hp:tr>")] + "".join(new) + "</hp:tbl>", 1)

    def _table(self, b: dict, after: str | None = None) -> str:
        key = (b["head"][0], len(b["head"]))
        tpl = self.tables.get(key) or next(p for k, p in self.tables.items() if k[1] == len(b["head"]))
        tbl = _TBL.search(tpl).group(0)
        p = tpl.replace(tbl, _table(tbl, b["rows"], head_texts=b["head"]), 1)
        tail = p[p.index("</hp:tbl>"):]
        if "<hp:t>" in tail:                                                  # 표 뒤에 붙은 글: 부록 표 아래 설명이면 바꾸고 아니면 지운다
            runs = re.findall(r'<hp:run charPrIDRef="\d+"><hp:t>[^<]*</hp:t></hp:run>', tail)
            if after is not None and runs:
                texts = [""] * (len(runs) - 1) + [after]
                if len(runs) > 1:
                    texts[0] = re.search(r"<hp:t>([^<]*)", runs[0]).group(1)      # 앞 빈칸 묶음은 그대로
                p = p[:p.index("</hp:tbl>")] + _set_runs(tail, texts)
            else:
                p = p[:p.index("</hp:tbl>")] + _set_runs(tail, [])
        return p

    def _picture(self, i: int, png: bytes) -> tuple[str, str]:
        p = self.pics[min(i, len(self.pics) - 1)][0]
        ref = re.search(r'binaryItemIDRef="([^"]+)"', p).group(1)
        w_px, h_px = _png_size(png)
        width = int(re.search(r'<hp:sz width="(\d+)"', p).group(1))
        height = round(width * h_px / w_px)
        p = re.sub(r'<hp:orgSz width="\d+" height="\d+"/>', f'<hp:orgSz width="{width}" height="{height}"/>', p)
        p = re.sub(r'(<hp:sz width="\d+" widthRelTo="\w+" height=")\d+', lambda m: m.group(1) + str(height), p)
        p = re.sub(r'(<hp:rotationInfo [^>]*centerY=")\d+', lambda m: m.group(1) + str(height // 2), p)
        p = re.sub(r'<hc:pt2 x="(\d+)" y="\d+"/>', lambda m: f'<hc:pt2 x="{m.group(1)}" y="{height}"/>', p)
        p = re.sub(r'<hc:pt3 x="0" y="\d+"/>', f'<hc:pt3 x="0" y="{height}"/>', p)
        dw, dh = w_px * 150, h_px * 150                                    # 그림 원래 크기 (레퍼런스: 900px → 135000)
        p = re.sub(r'<hp:imgClip left="0" right="\d+" top="0" bottom="\d+"/>', f'<hp:imgClip left="0" right="{dw}" top="0" bottom="{dh}"/>', p)
        p = re.sub(r'<hp:imgDim dimwidth="\d+" dimheight="\d+"/>', f'<hp:imgDim dimwidth="{dw}" dimheight="{dh}"/>', p)
        return p, ref

    def build(self, rep: dict, out_path: str) -> None:
        blocks = rep["blocks"]
        files = dict(self.files)
        hpf = self.files["Contents/content.hpf"].decode("utf-8")
        body: list[str] = []
        h_n = n_img = n_desc = 0
        k = 0
        while k < len(blocks):
            b = blocks[k]
            t = b["t"]
            nxt = blocks[k + 1] if k + 1 < len(blocks) else {}
            if t == "title":
                body.append(self._title(b))
                if self.title_gap:
                    body.append(self.title_gap)
            elif t == "h":
                h_n += 1
                if h_n == 2 and self.ch1_gap:
                    body.append(self.ch1_gap)
                body.append(self._heading(h_n, b["text"]))
            elif t == "kpi":
                body.append(self._kpi(b["items"]))
            elif t == "bullets":
                for gi, x in enumerate(b["items"]):
                    head_txt, subs = (x, []) if isinstance(x, str) else x
                    first = gi == 0 and blocks[k - 1]["t"] in ("h", "kpi")
                    body.append(_bullet(self.b_first if first else self.b_next, head_txt))
                    for s in subs:
                        if not str(s).strip():
                            continue
                        p = _bullet(self.b_sub, s)
                        if self.sub_narrow and squeeze_sub(str(s)):
                            p = re.sub(r'(<hp:run charPrIDRef=")\d+', lambda m: m.group(1) + self.sub_narrow, p, count=1)
                        body.append(p)
            elif t == "img":
                p, ref = self._picture(n_img, b["png"])
                body.append(p)
                item = re.search(rf'<opf:item id="{re.escape(ref)}" href="([^"]+)"', hpf)
                files[item.group(1) if item else f"BinData/{ref}.png"] = b["png"]
                cap_tpl = self.pics[min(n_img, len(self.pics) - 1)][1]
                if b.get("cap") and cap_tpl:
                    body.append(_after_mark(cap_tpl, b["cap"]))
                n_img += 1
            elif t == "ttitle":
                body.append(_set_runs(self.ttitle, b.get("parts") or [b["text"]]))
            elif t == "table":
                after = nxt.get("text") if nxt.get("t") == "note" and nxt.get("kind") == "annex" else None
                body.append(self._table(b, after))
                if after is not None:
                    k += 1
            elif t == "annex":
                body.append(self._annex(b))
            elif t == "note":
                kind = b.get("kind")
                if kind == "desc" and self.descs:
                    tpl = self.descs[min(n_desc, len(self.descs) - 1)]
                    n_desc += 1
                    body.append(_set_runs(tpl, ["- " + b["text"]]))
                elif kind == "basis" and self.note_basis:
                    body.append(_after_mark(self.note_basis, b["text"]))
                elif kind == "table" and self.note_table:
                    body.append(_after_mark(self.note_table, b["text"]))
                else:
                    body.append(_after_mark(self.note_plain, b["text"]))
            # 'break' 는 틀의 '붙임' 머리 문단이 새 쪽에서 시작하므로 따로 넣지 않는다
            k += 1
        x = self.head + "".join(body) + self.tail
        files["Contents/section0.xml"] = x.encode("utf-8")
        prv = "\r\n".join(re.sub(r"<[^>]+>", "", p) for p in body)
        if "Preview/PrvText.txt" in files:
            files["Preview/PrvText.txt"] = prv.encode("utf-16-le") if files["Preview/PrvText.txt"][:2] == b"\xff\xfe" else prv.encode("utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in self.order:                                     # mimetype 은 맨 앞·압축 없이 (hwpx 규칙)
                z.writestr(zipfile.ZipInfo(n), files[n], compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
        Path(out_path).write_bytes(buf.getvalue())


def build(rep: dict, out_path: str, template: str | Path | None = None) -> None:
    MonthTemplate(Path(template) if template else TEMPLATE).build(rep, out_path)
