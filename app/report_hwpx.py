"""근무별 보고서를 사용자가 고친 레퍼런스 한글 파일(app/report_templates/shift.hwpx)을 틀로 만든다.

레퍼런스의 글꼴·크기·줄 간격·표 모양·여백(header.xml, 쪽 설정)은 그대로 두고, 본문(section0.xml)의 문단을 틀로 삼아
그날 글자·숫자·표 줄 수·그래프 그림만 바꿔 넣는다. 모양을 바꾸고 싶으면 레퍼런스 파일만 고쳐서 바꿔 끼우면 된다.
틀에서 찾는 것 (글자로 찾으므로 레퍼런스를 고칠 때 아래 글자는 남겨 둔다):
  - 첫 문단: 제목 표('제보톡 모니터링 보고' + 기간 줄)와 쪽 설정
  - '주요 상황' 장 제목 + 한눈 요약 표(4줄)가 든 문단
  - Ⅰ 의 □(첫 항목·다음 항목)·ㅇ 문단, '수집 공백' ※ 문단, 그 뒤 빈 문단
  - 장 제목 문단: 'Ⅱ 제보 현황'(첫 장 제목 뒤), 'Ⅲ …'(그 다음 장 제목들)
  - 그림 문단(그래프 + ※ 설명), '<…상위 5개>' 표 제목, '유형' 표(뒤에 ※ 안내문), 빈 문단, '지역' 표
  - Ⅲ·Ⅳ 의 □(첫 항목·다음 항목)·ㅇ 문단
설정: config.yaml reports.shift_style = reference(이 방식) | kordoc(예전 방식). 틀이 없거나 실패하면 kordoc 으로 만든다.
"""
from __future__ import annotations

import html
import io
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

TEMPLATE = Path(__file__).parent / "report_templates" / "shift.hwpx"
_LINESEG = re.compile(r"<hp:linesegarray>.*?</hp:linesegarray>", re.S)


def _esc(text: str) -> str:
    """글 넣기: '피해 우려' 처럼 곧은 따옴표 쌍은 레퍼런스처럼 둥근 따옴표(‘피해 우려’)로."""
    text = re.sub(r"'([^']*)'", r"‘\1’", str(text))
    return escape(text)


def _paras(body: str) -> list[str]:
    """section 본문을 최상위 문단(<hp:p>…</hp:p>)으로 나눈다 (표 안 문단은 그 문단 안에 남는다)."""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"<(/?)hp:p\b[^>]*?(/?)>", body):
        if not m.group(1):
            if depth == 0:
                start = m.start()
            if m.group(2) != "/":
                depth += 1
            elif depth == 0:
                out.append(body[start:m.end()])
        else:
            depth -= 1
            if depth == 0:
                out.append(body[start:m.end()])
    return out


def _txt(p: str) -> str:
    return "".join(re.findall(r"<hp:t>([^<]*)", p))


def _ppr(p: str) -> str:
    return re.match(r"<hp:p [^>]*paraPrIDRef=\"(\d+)\"", p).group(1)


def items_text(text: str, breaks=None) -> str:
    """쉼표로 나열한 글에서 breaks 번째 항목 앞은 줄을 바꾼다 (한글의 묶음 빈칸은 줄 바꿈을 막지 못해 직접 바꾼다). 줄 바꿈 = '\\n'."""
    items = str(text).split(", ")
    out = items[0]
    for i, it in enumerate(items[1:], 1):
        out += (",\n" if breaks and i in breaks else ", ") + it
    return out


def _bullet(tpl: str, text: str, breaks=None) -> str:
    """'□<tab/>글' · 'ㅇ<tab/>글' 문단: 첫 글 묶음의 탭 뒤 글을 바꾸고, 뒤에 붙은 다른 글 묶음은 지운다."""
    first = re.search(r"<hp:run [^>]*><hp:t>.*?</hp:t></hp:run>", tpl, re.S).group(0)
    body = _esc(items_text(text, breaks)).replace("\n", "<hp:lineBreak/>") if breaks else _esc(text)
    new = re.sub(r"(<hp:tab [^>]*/>).*?(</hp:t>)", lambda m: m.group(1) + body + m.group(2), first, count=1, flags=re.S)
    head = re.match(r"<hp:p [^>]*>", tpl).group(0)
    return head + new + "</hp:p>"


def _set_runs(p_xml: str, texts: list[str]) -> str:
    """문단 안 글 묶음(run)의 글을 차례로 바꾼다. 글이 모자라면 남는 묶음은 빈 글, 넘치면 마지막 묶음에 이어 붙인다."""
    runs = list(re.finditer(r"<hp:run charPrIDRef=\"(\d+)\"(?:/>|>.*?</hp:run>)", p_xml, re.S))
    if not runs:
        return p_xml
    texts = list(texts)
    if len(texts) > len(runs):
        texts = texts[:len(runs) - 1] + ["".join(texts[len(runs) - 1:])]
    out, last = [], 0
    for k, m in enumerate(runs):
        t = texts[k] if k < len(texts) else ""
        out.append(p_xml[last:m.start()])
        out.append(f'<hp:run charPrIDRef="{m.group(1)}"><hp:t>{_esc(t)}</hp:t></hp:run>' if t else "")
        last = m.end()
    out.append(p_xml[last:])
    return "".join(out)


def _cells(tr: str) -> list[str]:
    return re.findall(r"<hp:tc .*?</hp:tc>", tr, re.S)


def _cell_text(tc: str, texts: list[str], char_ids: list[str] | None = None) -> str:
    m = re.search(r"(<hp:subList[^>]*>)(.*?)(</hp:subList>)", tc, re.S)
    p = m.group(2)
    p = _set_runs(p, texts)
    if char_ids:                                              # 글자 모양을 바꿔 끼울 때 (지역 표를 유형 표와 같은 맑은 고딕으로)
        it = iter(char_ids)
        p = re.sub(r'charPrIDRef="\d+"', lambda _m: f'charPrIDRef="{next(it, char_ids[-1])}"', p)
    return tc[:m.start(2)] + p + tc[m.end(2):]


def _table(tbl: str, rows: list[list[str]], head_char: str | None = None, data_char: str | None = None, row_extra: int = 0,
           head_texts: list[str] | None = None) -> str:
    """표: 머리 줄은 틀의 모양에 보고서의 머리말(head_texts)을 넣고, 자료 줄은 틀의 첫 줄·가운데 줄·마지막 줄 모양을 써서 줄 수만큼 만든다."""
    trs = re.findall(r"<hp:tr>.*?</hp:tr>", tbl, re.S)
    head, body = trs[0], trs[1:]
    first, mid, last = body[0], body[1] if len(body) > 2 else body[0], body[-1]
    if head_char or head_texts:
        tcs = _cells(head)
        texts = [head_texts[c] if head_texts and c < len(head_texts) else _txt(tc) for c, tc in enumerate(tcs)]
        head = "<hp:tr>" + "".join(_cell_text(tc, [texts[c]], [head_char] if head_char else None) for c, tc in enumerate(tcs)) + "</hp:tr>"
    rows = rows or [[""] * len(_cells(first))]
    new_trs = [head]
    for r, row in enumerate(rows, 1):
        tpl = first if r == 1 else last if r == len(rows) and len(rows) > 1 else mid
        tcs = _cells(tpl)
        cells = []
        for c, tc in enumerate(tcs):
            tc = _cell_text(tc, [str(row[c]) if c < len(row) else ""], [data_char] if data_char else None)
            tc = re.sub(r'rowAddr="\d+"', f'rowAddr="{r}"', tc)
            if row_extra:                                                    # 쪽 아래 빈 곳을 채울 때 줄 높이를 늘린다
                tc = re.sub(r'(<hp:cellSz width="\d+" height=")(\d+)', lambda m: m.group(1) + str(int(m.group(2)) + row_extra), tc)
            cells.append(tc)
        new_trs.append("<hp:tr>" + "".join(cells) + "</hp:tr>")
    height = sum(int(re.search(r'<hp:cellSz width="\d+" height="(\d+)"', t).group(1)) for t in new_trs)
    pre = tbl[:tbl.index("<hp:tr>")]
    pre = re.sub(r'rowCnt="\d+"', f'rowCnt="{len(new_trs)}"', pre, count=1)
    pre = re.sub(r'(<hp:sz width="\d+" widthRelTo="\w+" height=")\d+', lambda m: m.group(1) + str(height), pre, count=1)
    return pre + "".join(new_trs) + "</hp:tbl>"


_TBL = re.compile(r"<hp:tbl .*?</hp:tbl>", re.S)
_TC = re.compile(r"<hp:tc .*?</hp:tc>", re.S)


def table_kind(tbl: str) -> str:
    """자료 표의 종류: 요약(kpi, 4열) · 유형(type) · 지역(reg). 제목·장 제목 표는 ''."""
    cols = re.search(r'colCnt="(\d+)"', tbl).group(1)
    return "kpi" if cols == "4" else ("reg" if "같은 시간 특보" in tbl else "type") if cols == "6" else ""


def list_cells(x: str) -> list[dict]:
    """본문의 모든 표 칸을 문서 순서대로: 종류·줄·칸·글·칸 폭·글자 모양 번호들. 한글이 재 주는 칸 목록(같은 순서)과 짝짓는다."""
    out = []
    for t in _TBL.findall(x):
        kind = table_kind(t)
        for tc in _TC.findall(t):
            txt = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<hp:nbSpace/>", " ", "".join(re.findall(r"<hp:t>(.*?)</hp:t>", tc, re.S)))))
            out.append({"kind": kind, "r": int(re.search(r'rowAddr="(\d+)"', tc).group(1)), "c": int(re.search(r'colAddr="(\d+)"', tc).group(1)),
                        "text": txt, "width": int(re.search(r'<hp:cellSz width="(\d+)"', tc).group(1)),
                        "chars": re.findall(r'<hp:run charPrIDRef="(\d+)">', tc)})
    return out


def apply_cells(x: str, pcts: dict, head: "_Head") -> str:
    """자간을 좁힐 칸(종류, 줄, 칸 → %)의 글자 모양을 좁힌 것으로 바꾼다."""
    def tbl(m):
        t = m.group(0)
        kind = table_kind(t)

        def tc(mm):
            c = mm.group(0)
            key = (kind, int(re.search(r'rowAddr="(\d+)"', c).group(1)), int(re.search(r'colAddr="(\d+)"', c).group(1)))
            pct = int(pcts.get(key, 0))
            return re.sub(r'(<hp:run charPrIDRef=")(\d+)', lambda q: q.group(1) + head.char(q.group(2), -pct), c) if pct else c
        return _TC.sub(tc, t) if kind else t
    return _TBL.sub(tbl, x) if pcts else x


def char_style(header_xml: str, cid: str) -> tuple[float, bool]:
    """글자 모양의 크기(pt)와 굵기."""
    m = re.search(rf'<hh:charPr id="{cid}".*?</hh:charPr>', header_xml, re.S).group(0)
    return int(re.search(r'height="(\d+)"', m).group(1)) / 100, "<hh:bold" in m


def _heading(tpl: str, numeral: str, text: str) -> str:
    out = re.sub(r"(<hp:t>)[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+(</hp:t>)", lambda m: m.group(1) + numeral + m.group(2), tpl, count=1)
    return re.sub(r'(name="__kordoc_h2".*?<hp:t>)[^<]*(</hp:t>)', lambda m: m.group(1) + _esc(text) + m.group(2), out, count=1, flags=re.S)


def _png_size(png: bytes) -> tuple[int, int]:
    return struct.unpack(">II", png[16:24])


class Template:
    def __init__(self, path: Path = TEMPLATE):
        self.path = Path(path)
        z = zipfile.ZipFile(self.path)
        self.files = {n: z.read(n) for n in z.namelist()}
        self.order = z.namelist()
        x = self.files["Contents/section0.xml"].decode("utf-8")
        i = x.index(">", x.index("<hs:sec")) + 1
        self.head, self.tail = x[:i], x[x.rindex("</hs:sec>"):]
        ps = [_LINESEG.sub("", p) for p in _paras(x[i:x.rindex("</hs:sec>")])]
        find = lambda cond, after=0: next(k for k in range(after, len(ps)) if cond(ps[k]))
        self.title = ps[0]
        k1 = find(lambda p: "주요 상황" in _txt(p) and p.count("<hp:tbl ") >= 2)
        self.h1kpi = ps[k1]
        k_gap = find(lambda p: "수집 공백" in _txt(p), k1)
        sq = [k for k in range(k1 + 1, k_gap) if _txt(ps[k]).startswith("□")]
        sub = [k for k in range(k1 + 1, k_gap) if _txt(ps[k]).startswith("ㅇ")]
        self.b1_first, self.b1_next, self.b1_sub = ps[sq[0]], ps[sq[1] if len(sq) > 1 else sq[0]], ps[sub[0]]
        self.gap = ps[k_gap]
        self.gap_after = ps[k_gap + 1] if not _txt(ps[k_gap + 1]).strip() and "<hp:tbl " not in ps[k_gap + 1] else ""
        heads = [k for k in range(k_gap, len(ps)) if 'name="__kordoc_h2"' in ps[k]]
        self.h2, self.h3 = ps[heads[0]], ps[heads[1] if len(heads) > 1 else heads[0]]
        k_pic = find(lambda p: "<hp:pic " in p)
        self.pic = ps[k_pic]
        k_tt = find(lambda p: "상위" in _txt(p) and "<hp:tbl " not in p and _txt(p).strip().startswith("&lt;"), k_pic)
        self.ttitle = ps[k_tt]
        k_t1 = find(lambda p: "<hp:tbl " in p and "주요 지역" in _txt(p), k_pic)
        k_t2 = find(lambda p: "<hp:tbl " in p and "같은 시간 특보" in _txt(p), k_pic)
        self.t_type, self.t_reg = ps[k_t1], ps[k_t2]
        self.t_gap = ps[k_t1 + 1] if not _txt(ps[k_t1 + 1]).strip() and "<hp:tbl " not in ps[k_t1 + 1] else ""
        sq3 = [k for k in range(heads[1] if len(heads) > 1 else k_t2, len(ps)) if _txt(ps[k]).startswith("□")]
        sub3 = [k for k in range(heads[1] if len(heads) > 1 else k_t2, len(ps)) if _txt(ps[k]).startswith("ㅇ") and ps[k].count("<hp:run ") == 1]
        self.b3_first, self.b3_next, self.b3_sub = ps[sq3[0]], ps[sq3[1] if len(sq3) > 1 else sq3[0]], ps[sub3[0]]
        self.ttitle = self._keep_with_next(self.ttitle)
        tail = self.t_type[self.t_type.index("</hp:tbl>"):]
        self.note_chars = re.findall(r'<hp:run charPrIDRef="(\d+)"><hp:t>', tail) or [self.head_char_default(tail)]
        self.note_para = _ppr(self.t_type)
        tt = re.search(r"<hp:tbl .*?</hp:tbl>", self.t_type, re.S).group(0)
        trs = re.findall(r"<hp:tr>.*?</hp:tr>", tt, re.S)
        self.head_char = re.search(r'<hp:run charPrIDRef="(\d+)"', trs[0]).group(1)
        self.data_char = re.search(r'<hp:run charPrIDRef="(\d+)"', trs[1]).group(1)

    @staticmethod
    def head_char_default(tail: str) -> str:
        m = re.search(r'charPrIDRef="(\d+)"', tail)
        return m.group(1) if m else "0"

    def _note(self, text: str, fit: "Fit", head: "_Head", key: tuple) -> str:
        """표 아래 ※ 안내문 문단 (레퍼런스에서는 표와 한 문단이었지만, 줄을 재고 고치려고 따로 둔다 — 모양은 같은 문단·글자 모양)."""
        c_mark, c_text = (self.note_chars + self.note_chars)[:2]
        if fit.condense.get(key):
            c_mark, c_text = (head.char(c, -int(fit.condense[key])) for c in (c_mark, c_text))
        brk = fit.breaks.get(key)
        body = _esc(items_text(text, brk)).replace("\n", "<hp:lineBreak/>") if brk else _esc(text)
        return (f'<hp:p id="0" paraPrIDRef="{self.note_para}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                f'<hp:run charPrIDRef="{c_mark}"><hp:t>※ </hp:t></hp:run><hp:run charPrIDRef="{c_text}"><hp:t>{body}</hp:t></hp:run></hp:p>')

    def _keep_with_next(self, p: str) -> str:
        """문단 모양을 복사해 '다음 문단과 함께'(keepWithNext)를 켠 새 모양을 header.xml 에 더하고, 그 모양을 쓰게 한다."""
        h = self.files["Contents/header.xml"].decode("utf-8")
        pid = _ppr(p)
        m = re.search(rf'<hh:paraPr id="{pid}".*?</hh:paraPr>', h, re.S)
        ids = [int(x) for x in re.findall(r'<hh:paraPr id="(\d+)"', h)]
        new_id = str(max(ids) + 1)
        clone = re.sub(r'^<hh:paraPr id="\d+"', f'<hh:paraPr id="{new_id}"', m.group(0))
        clone = clone.replace('keepWithNext="0"', 'keepWithNext="1"')
        h = h.replace("</hh:paraProperties>", clone + "</hh:paraProperties>", 1)
        h = re.sub(r'(<hh:paraProperties itemCnt=")\d+', lambda mm: mm.group(1) + str(len(ids) + 1), h, count=1)
        self.files["Contents/header.xml"] = h.encode("utf-8")
        return re.sub(r'paraPrIDRef="\d+"', f'paraPrIDRef="{new_id}"', p, count=1)

    # ── 블록 → 문단 ──
    def _kpi(self, p: str, items: list) -> str:
        tbls = re.findall(r"<hp:tbl .*?</hp:tbl>", p, re.S)
        kpi = tbls[1]
        trs = re.findall(r"<hp:tr>.*?</hp:tr>", kpi, re.S)
        new = [trs[0]]
        for r, tr in enumerate(trs[1:]):
            tcs = _cells(tr)
            pair = items[2 * r:2 * r + 2]
            cells = []
            for c, tc in enumerate(tcs):
                k = c // 2
                if k >= len(pair):
                    cells.append(_cell_text(tc, [""]))
                    continue
                name, val, extra = pair[k]
                cells.append(_cell_text(tc, [name] if c % 2 == 0 else [val, f" ({extra})" if extra else ""]))
            new.append("<hp:tr>" + "".join(cells) + "</hp:tr>")
        new_kpi = kpi[:kpi.index("<hp:tr>")] + "".join(new) + "</hp:tbl>"
        return p.replace(kpi, new_kpi, 1)

    def _picture(self, png: bytes, cap: str) -> tuple[str, str]:
        """그림 문단: 그림 파일 이름(BinData)과 크기를 새 그래프에 맞추고, 그림 뒤 ※ 설명을 바꾼다."""
        p = self.pic
        ref = re.search(r'binaryItemIDRef="([^"]+)"', p).group(1)
        w_px, h_px = _png_size(png)
        width = int(re.search(r'<hp:sz width="(\d+)"', p).group(1))
        height = round(width * h_px / w_px)
        p = re.sub(r'<hp:orgSz width="\d+" height="\d+"/>', f'<hp:orgSz width="{width}" height="{height}"/>', p)
        p = re.sub(r'<hp:curSz width="\d+" height="\d+"/>', f'<hp:curSz width="0" height="{height}"/>', p)
        p = re.sub(r'(<hp:sz width="\d+" widthRelTo="\w+" height=")\d+', lambda m: m.group(1) + str(height), p)
        p = re.sub(r'(<hc:scaMatrix [^>]*e5=")[^"]+', lambda m: m.group(1) + "1", p)
        p = re.sub(r'(<hp:rotationInfo [^>]*centerY=")\d+', lambda m: m.group(1) + str(height // 2), p)
        p = re.sub(r'<hc:pt2 x="(\d+)" y="\d+"/>', lambda m: f'<hc:pt2 x="{m.group(1)}" y="{height}"/>', p)
        p = re.sub(r'<hc:pt3 x="0" y="\d+"/>', f'<hc:pt3 x="0" y="{height}"/>', p)
        dw, dh = w_px * 75, h_px * 75                                  # 그림 원래 크기 (1픽셀 = 75 HWPUNIT)
        p = re.sub(r'<hp:imgClip left="0" right="\d+" top="0" bottom="\d+"/>', f'<hp:imgClip left="0" right="{dw}" top="0" bottom="{dh}"/>', p)
        p = re.sub(r'<hp:imgDim dimwidth="\d+" dimheight="\d+"/>', f'<hp:imgDim dimwidth="{dw}" dimheight="{dh}"/>', p)
        p = re.sub(r"(<hp:tab [^>]*/>)[^<]*(</hp:t>)", lambda m: m.group(1) + _esc(cap) + m.group(2), p, count=1)
        return p, ref

    def build(self, rep: dict, out_path: str, fit: "Fit | None" = None) -> list[tuple]:
        """한글 파일을 쓴다. 돌려주는 값: 본문 문단마다 열쇠 — ('sq', 장, 묶음) □ / ('sub', 장, 묶음, 번호) ㅇ / ('pic',) / ('table', 'type'|'reg') …
        (app/report_fit.py 가 한글에서 잰 쪽·줄 위치를 이 열쇠로 알아보고 fit 값을 바꿔 다시 만든다)"""
        fit = fit or Fit()
        blocks = rep["blocks"]
        body: list[str] = []
        keys: list[tuple] = []
        files = dict(self.files)
        head = _Head(files["Contents/header.xml"].decode("utf-8"))
        h_n = 0
        numerals = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"

        def add(p: str, key: tuple) -> None:
            body.append(p)
            keys.append(key)

        def bullets(items, sec: int) -> None:
            first_tpl, next_tpl, sub_tpl = (self.b1_first, self.b1_next, self.b1_sub) if sec <= 1 else (self.b3_first, self.b3_next, self.b3_sub)
            for gi, x in enumerate(items):
                head_txt, subs = (x, []) if isinstance(x, str) else x
                subs = [s for s in subs if str(s).strip()]
                keep = ("sq", sec, gi) in fit.keep
                tpl = first_tpl if gi == 0 else next_tpl
                p = _bullet(tpl, head_txt)
                line = fit.lines.get(("sq", sec, gi), fit.spacing.get(sec))
                if line:
                    p = _with_para(p, head.para(_ppr(tpl), line=line))
                add(p, ("sq", sec, gi))
                for j, s in enumerate(subs):
                    key = ("sub", sec, gi, j)
                    line = fit.lines.get(key, fit.spacing.get(sec))
                    p = _bullet(sub_tpl, s, breaks=fit.breaks.get(key))
                    last = j == len(subs) - 1
                    if line or (keep and not last):
                        p = _with_para(p, head.para(_ppr(sub_tpl), line=line, keep=True if keep and not last else None))
                    if fit.condense.get(key):
                        p = _with_char(p, head.char(_first_char(sub_tpl), -int(fit.condense[key])))
                    add(p, key)

        k = 0
        while k < len(blocks):
            b = blocks[k]
            t = b["t"]
            if t == "title":
                p = re.sub(r"(<hp:t>)제보톡 모니터링 보고(</hp:t>)", lambda m: m.group(1) + _esc(b["text"]) + m.group(2), self.title, count=1)
                sub = _esc(b.get("sub", "")).replace(" ~ ", "<hp:nbSpace/>~<hp:nbSpace/>")
                p = re.sub(r"(<hp:t>)\(\d{4}\..*?(</hp:t>)", lambda m: m.group(1) + sub + m.group(2), p, count=1, flags=re.S)
                add(p, ("title",))
            elif t == "h":
                h_n += 1
                if h_n == 1 and k + 1 < len(blocks) and blocks[k + 1]["t"] == "kpi":       # Ⅰ 장 제목 + 요약 표는 한 문단
                    p = _heading(self.h1kpi, numerals[0], b["text"])
                    add(self._kpi(p, blocks[k + 1]["items"]), ("h", 1))
                    k += 2
                    continue
                if h_n == 2 and self.gap_after:
                    add(self.gap_after, ("blank", 1))                                         # Ⅰ 과 Ⅱ 사이 빈 줄 (레퍼런스대로)
                add(_heading(self.h2 if h_n == 2 else self.h3, numerals[h_n - 1], b["text"]), ("h", h_n))
            elif t == "bullets":
                bullets(b["items"], max(h_n, 1))
            elif t == "note" and b.get("kind") == "gap":
                p = _set_runs(self.gap, ["  ※ " + b["text"]])
                if fit.spacing.get(1):
                    p = _with_para(p, head.para(_ppr(self.gap), line=fit.spacing[1]))
                add(p, ("gap",))
            elif t == "img":
                png = b["png"]
                if fit.chart_h and b.get("chart"):                                          # 쪽 아래 빈 곳을 채우려고 그래프 높이를 바꿀 때
                    from . import report_charts as ch
                    c = b["chart"]
                    png = ch.bars(c["points"], c["labels"], c["marks"], c.get("width", 900), fit.chart_h)
                p, ref = self._picture(png, b.get("cap", ""))
                add(p, ("pic",))
                item = re.search(rf'<opf:item id="{re.escape(ref)}" href="([^"]+)"', self.files["Contents/content.hpf"].decode("utf-8"))
                files[item.group(1) if item else f"BinData/{ref}.png"] = png
            elif t == "ttitle":
                add(_set_runs(self.ttitle, [b["text"]]), ("ttitle", "type" if "유형" in b["text"] else "reg"))
            elif t == "table":
                is_type = b["head"][0] == "유형"
                name = "type" if is_type else "reg"
                tpl = self.t_type if is_type else self.t_reg
                tbl = re.search(r"<hp:tbl .*?</hp:tbl>", tpl, re.S).group(0)
                new_tbl = _table(tbl, b["rows"], None if is_type else self.head_char, None if is_type else self.data_char,
                                 row_extra=int(fit.row_extra.get(name, 0)), head_texts=b["head"])
                p = tpl.replace(tbl, new_tbl, 1)
                note = blocks[k + 1] if k + 1 < len(blocks) and blocks[k + 1]["t"] == "note" and blocks[k + 1].get("kind") == "table" else None
                tail_runs = p[p.index("</hp:tbl>"):]
                if "<hp:t>" in tail_runs:                                                     # 틀에서 표 뒤에 붙은 글은 떼어 낸다
                    p = p[:p.index("</hp:tbl>")] + _set_runs(tail_runs, [])
                add(p, ("table", name))
                if note:                                                                      # ※ 안내문은 표 바로 아래 따로 문단
                    add(self._note(note["text"], fit, head, ("tnote", name)), ("tnote", name))
                    k += 1
                if is_type and self.t_gap:
                    add(self.t_gap, ("blank", 2))
            elif t == "note":
                add(_set_runs(self.gap, ["※ " + b["text"]]), ("note",))
            k += 1
        x = self.head + "".join(body) + self.tail
        x = apply_cells(x, fit.cells, head)                          # 한 줄로 만들 표 칸('서울 영등포구')의 자간
        self.last_cells = list_cells(x)
        self.last_styles = {c: char_style(head.x, c) for cell in self.last_cells for c in cell["chars"]}
        files["Contents/section0.xml"] = x.encode("utf-8")
        files["Contents/header.xml"] = head.x.encode("utf-8")
        prv = "\r\n".join(re.sub(r"<[^>]+>", "", p) for p in body)
        files["Preview/PrvText.txt"] = prv.encode("utf-16-le") if files.get("Preview/PrvText.txt", b"")[:2] == b"\xff\xfe" else prv.encode("utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in self.order:                                     # mimetype 은 맨 앞·압축 없이 (hwpx 규칙)
                z.writestr(zipfile.ZipInfo(n), files[n], compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
        Path(out_path).write_bytes(buf.getvalue())
        return keys


@dataclass
class Fit:
    """쪽·줄 맞춤 값. app/report_fit.py 가 한글로 쪽·줄 위치를 재 보며 정한다 (기본값이면 레퍼런스 그대로)."""
    chart_h: int = 0                                    # 그래프 높이(px, 0 = 보고서가 정한 높이)
    spacing: dict = field(default_factory=dict)         # 장 번호 → □·ㅇ 줄 간격(%)
    lines: dict = field(default_factory=dict)           # □·ㅇ 문단 열쇠 → 줄 간격(%) (그 쪽에 있는 문단만 바꿀 때, 장 전체 값보다 먼저)
    condense: dict = field(default_factory=dict)        # ㅇ 열쇠 → 자간을 좁힐 정도(%, 예: 8 → 자간 -8%)
    breaks: dict = field(default_factory=dict)          # ㅇ 열쇠 → 이 번호의 항목(쉼표로 나뉜) 앞에서 줄을 바꿈
    keep: set = field(default_factory=set)              # □ 열쇠: □와 그 ㅇ을 같은 쪽에
    row_extra: dict = field(default_factory=dict)       # 표(type/reg) → 자료 줄마다 더할 높이(HWPUNIT)
    cells: dict = field(default_factory=dict)           # 표 칸 (kpi|type|reg, 줄, 칸) → 자간을 좁힐 정도(%) — 두 줄이 된 칸을 한 줄로


class _Head:
    """header.xml 에 문단·글자 모양을 복사해 더한다 (줄 간격·다음 문단과 함께·자간만 바꾼 것). 같은 요청은 한 번만 만든다."""

    def __init__(self, x: str):
        self.x, self.cache = x, {}

    def _add(self, kind: str, src_id: str, edit) -> str:
        tag, box = ("paraPr", "paraProperties") if kind == "p" else ("charPr", "charProperties")
        m = re.search(rf'<hh:{tag} id="{src_id}".*?</hh:{tag}>', self.x, re.S).group(0)
        ids = [int(v) for v in re.findall(rf'<hh:{tag} id="(\d+)"', self.x)]
        nid = str(max(ids) + 1)
        clone = edit(re.sub(rf'^<hh:{tag} id="\d+"', f'<hh:{tag} id="{nid}"', m))
        self.x = self.x.replace(f"</hh:{box}>", clone + f"</hh:{box}>", 1)
        self.x = re.sub(rf'(<hh:{box} itemCnt=")\d+', lambda mm: mm.group(1) + str(len(ids) + 1), self.x, count=1)
        return nid

    def para(self, pid: str, line: int | None = None, keep: bool | None = None) -> str:
        if line is None and keep is None:
            return pid
        key = ("p", pid, line, keep)
        if key not in self.cache:
            def edit(c: str) -> str:
                if line is not None:
                    c = re.sub(r'(<hh:lineSpacing type="PERCENT" value=")\d+', lambda mm: mm.group(1) + str(int(line)), c)
                if keep is not None:
                    c = re.sub(r'keepWithNext="\d"', f'keepWithNext="{1 if keep else 0}"', c)
                return c
            self.cache[key] = self._add("p", pid, edit)
        return self.cache[key]

    def char(self, cid: str, spacing: int) -> str:
        key = ("c", cid, spacing)
        if key not in self.cache:
            attrs = " ".join(f'{a}="{spacing}"' for a in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"))
            self.cache[key] = self._add("c", cid, lambda c: re.sub(r"<hh:spacing [^/]*/>", f"<hh:spacing {attrs}/>", c))
        return self.cache[key]


def _with_para(p: str, pid: str) -> str:
    return re.sub(r'paraPrIDRef="\d+"', f'paraPrIDRef="{pid}"', p, count=1)


def _first_char(p: str) -> str:
    return re.search(r'<hp:run charPrIDRef="(\d+)"', p).group(1)


def _with_char(p: str, cid: str) -> str:
    return re.sub(r'(<hp:run charPrIDRef=")\d+', lambda m: m.group(1) + cid, p)


def build(rep: dict, out_path: str, template: str | Path | None = None, fit: Fit | None = None) -> list[tuple]:
    return Template(Path(template) if template else TEMPLATE).build(rep, out_path, fit)
