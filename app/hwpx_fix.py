"""kordoc 이 만든 한글(hwpx) 보고서의 쪽 나눔을 다듬는다 (보고서 내용은 건드리지 않는다).

kordoc 은 표를 '셀 단위로 나눔'으로 만들어, 쪽 끝에 걸린 표가 머리 행만 남고 다음 쪽으로 끊기거나 그림 설명이 그림과 떨어진다.
  - 작은 표(small_rows 행 이하): '나누지 않음' + '글자처럼 취급' → 쪽에 다 들어가지 않으면 표 전체가 순서를 지킨 채 다음 쪽으로 넘어간다
  - 큰 표: 셀 단위로 나누되 머리 행을 다음 쪽에서도 되풀이한다 (어느 열이 무엇인지 보이게)
  - 그림 문단, 그리고 표 바로 앞의 글 문단(소제목·설명)은 '다음 문단과 함께' → 그림·표와 떨어지지 않는다
  - 마크다운에 PAGE_MARK 만 있는 줄을 넣으면 그 자리에서 쪽을 넘긴다 (다음 문단을 새 쪽에서 시작)
한글 프로그램과 kordoc 미리보기 모두 이 표·문단 속성을 따른다.
"""
import re
import zipfile

PAGE_MARK = "〔쪽나눔〕"
TOP = "  <hp:p "                     # kordoc 은 본문 문단 하나를 한 줄에 쓴다 (표 안 문단은 같은 줄 안에 있다)


def _is_data_table(line: str) -> bool:
    i = line.find("<hp:tbl ")
    if i < 0:
        return False
    j = line.find("</hp:tbl>", i)
    return 'name="__kordoc_' not in line[i:j if j > 0 else None]      # 제목표·요약 상자·장 띠는 kordoc 이 칸에 이름을 붙인 표


class _ParaPr:
    """header.xml 의 문단 모양을 복제해 '다음 문단과 함께'·'쪽 나눔 먼저'를 켠 새 모양을 만든다."""

    def __init__(self, header: str):
        self.h = header
        self.cache: dict = {}
        self.next_id = max(int(x) for x in re.findall(r'<hh:paraPr id="(\d+)"', header)) + 1

    def variant(self, pid: str, keep: bool = False, before: bool = False, tight: bool = False) -> str:
        """keep: 다음 문단과 함께, before: 이 문단 앞에서 쪽 나눔, tight: 줄 간격 100%·가운데 (표·그림만 든 문단)"""
        key = (pid, keep, before, tight)
        if key in self.cache:
            return self.cache[key]
        m = re.search(r'<hh:paraPr id="%s".*?</hh:paraPr>' % re.escape(pid), self.h, re.S)
        if not m:
            return pid
        x = m.group(0).replace(f'<hh:paraPr id="{pid}"', f'<hh:paraPr id="{self.next_id}"', 1)
        if keep:
            x = re.sub(r'keepWithNext="\d"', 'keepWithNext="1"', x, count=1)
        if before:
            x = re.sub(r'pageBreakBefore="\d"', 'pageBreakBefore="1"', x, count=1)
        if tight:   # 글자처럼 취급한 표·그림은 줄 간격(%)이 개체 높이에 곱해져 아래에 큰 빈칸이 생긴다
            x = re.sub(r'<hh:lineSpacing type="\w+" value="\d+"', '<hh:lineSpacing type="PERCENT" value="100"', x)
            x = re.sub(r'<hh:align horizontal="\w+"', '<hh:align horizontal="CENTER"', x, count=1)
        self.h = self.h.replace("</hh:paraProperties>", x + "</hh:paraProperties>", 1)
        self.h = re.sub(r'<hh:paraProperties itemCnt="(\d+)">', lambda mm: f'<hh:paraProperties itemCnt="{int(mm.group(1)) + 1}">', self.h, count=1)
        self.cache[key] = str(self.next_id)
        self.next_id += 1
        return self.cache[key]


def _set_para(line: str, new_pid: str) -> str:
    return re.sub(r'^(  <hp:p paraPrIDRef=")\d+(")', lambda m: m.group(1) + new_pid + m.group(2), line, count=1)


def _fix_table(line: str, small_rows: int) -> str:
    i = line.find("<hp:tbl ")
    end = line.find(">", i)
    tag = line[i:end]
    rows = int((re.search(r'rowCnt="(\d+)"', tag) or [0, 0])[1])
    if rows <= small_rows:
        new = re.sub(r'pageBreak="\w+"', 'pageBreak="NONE"', tag, count=1)
        line = line[:i] + new + line[end:]
        # 글자처럼 취급: kordoc 의 표는 '떠 있는 표'라 표만 다음 쪽으로 가고 뒤의 글이 앞 쪽 빈자리로 올라와 순서가 뒤섞인다.
        # 글자처럼 취급하면 표가 문단 안의 큰 글자처럼 순서를 지킨 채 통째로 넘어간다
        a = line.find("<hp:pos ", i)
        z = line.find(">", a)
        if a > 0:
            line = line[:a] + line[a:z].replace('treatAsChar="0"', 'treatAsChar="1"') + line[z:]
        return line
    new = re.sub(r'repeatHeader="\d"', 'repeatHeader="1"', tag, count=1)
    line = line[:i] + new + line[end:]
    a = line.find("<hp:tr>", i)
    b = line.find("</hp:tr>", a)
    if a > 0 and b > 0:                              # 첫 행 칸을 '제목 칸'으로: 다음 쪽에서 되풀이된다
        line = line[:a] + line[a:b].replace('<hp:tc name="" header="0"', '<hp:tc name="" header="1"') + line[b:]
    return line


def fix_layout(path: str, small_rows: int = 16) -> dict:
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        data = {i.filename: z.read(i.filename) for i in infos}
    sec = data["Contents/section0.xml"].decode("utf-8")
    pp = _ParaPr(data["Contents/header.xml"].decode("utf-8"))
    lines = sec.split("\n")
    tops = [k for k, ln in enumerate(lines) if ln.startswith(TOP)]
    stat = {"tables_kept": 0, "tables_repeat": 0, "keep": 0, "breaks": 0}
    drop, break_next = set(), False
    for n, k in enumerate(tops):
        ln = lines[k]
        txt = "".join(re.findall(r"<hp:t>([^<]*)</hp:t>", ln)).strip()
        pid = re.match(r'  <hp:p paraPrIDRef="(\d+)"', ln).group(1)
        if txt == PAGE_MARK:                         # 표시 문단은 지우고, 다음 문단을 새 쪽에서 시작
            drop.add(k)
            break_next = True
            continue
        keep = tight = False
        if _is_data_table(ln):
            rows = int((re.search(r'rowCnt="(\d+)"', ln) or [0, 0])[1])
            ln = _fix_table(ln, small_rows)
            tight = rows <= small_rows                   # 글자처럼 취급한 작은 표
            stat["tables_kept" if rows <= small_rows else "tables_repeat"] += 1
            nxt = lines[tops[n + 1]] if n + 1 < len(tops) else ""
            if rows <= small_rows and "".join(re.findall(r"<hp:t>([^<]*)</hp:t>", nxt)).lstrip().startswith("※"):
                keep = True                          # 표 바로 아래 ※ 설명을 표와 붙인다
        elif "<hp:pic" in ln:
            keep = tight = True                      # 그림과 그 아래 ※ 설명을 붙인다
        elif n + 1 < len(tops) and _is_data_table(lines[tops[n + 1]]) and "<hp:tbl" not in ln:
            keep = True                              # 표 바로 앞의 소제목·설명을 표와 붙인다
        if keep or break_next or tight:
            ln = _set_para(ln, pp.variant(pid, keep=keep, before=break_next, tight=tight))
            stat["keep"] += keep
            stat["breaks"] += break_next
            break_next = False
        lines[k] = ln
    sec = "\n".join(ln for k, ln in enumerate(lines) if k not in drop)
    data["Contents/section0.xml"] = sec.encode("utf-8")
    data["Contents/header.xml"] = pp.h.encode("utf-8")
    with zipfile.ZipFile(path, "w") as z:
        for i in infos:                              # 원래 순서·압축 방식 그대로 (mimetype 은 압축하지 않고 맨 앞)
            z.writestr(i, data[i.filename], compress_type=i.compress_type)
    return stat
