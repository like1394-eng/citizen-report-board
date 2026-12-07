"""보고서 블록(report_doc) → kordoc 이 읽는 마크다운. 그래프는 같은 폴더에 PNG 로 저장하고 ![](파일) 로 가리킨다.

kordoc 보고서 서식에서: '# 제목' = 제목표, '## 소제목' = 장 띠(번호는 kordoc 이 Ⅰ·Ⅱ… 로 붙인다),
'- 글' = □ 항목, '  - 글' = ○ 항목, '※ 글' = 참고 문단, 표는 | 칸 | 칸 | (머리 행 음영).
"""
import os
import re


def cell(v) -> str:
    return str(v if v is not None else "").replace("|", "／").replace("\n", " ").replace(" — ", ", ").replace("—", ",").strip() or " "


def table(head: list, rows: list[list]) -> str:
    out = ["| " + " | ".join(cell(h) for h in head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(cell(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def to_markdown(rep: dict, img_dir: str) -> str:
    os.makedirs(img_dir, exist_ok=True)
    parts, n_img = [], 0
    for b in rep["blocks"]:
        t = b["t"]
        if t == "title":
            parts.append(f"# {b['text']}")
            if b.get("lead"):                           # 제목 바로 아래 요약 상자 (보고 목적 한 문장)
                parts.append(f"> {b['lead']}")
        elif t == "kpi":
            items = b["items"]
            rows = []
            for i in range(0, len(items), 2):
                pair = items[i:i + 2]
                row = []
                for name, val, sub in pair:
                    row += [name, f"**{val}**" + (f" ({sub})" if sub else "")]
                rows.append(row + [""] * (4 - len(row)))
            parts.append(table(["구분", "현황", "구분", "현황"], rows))
        elif t == "h":
            parts.append("## " + re.sub(r"^\d+\.\s*", "", b["text"]))
        elif t == "bullets":                         # 글 또는 (요지, [세부...]) → □ 요지 / ○ 세부
            lines = []
            for x in b["items"]:
                head, subs = (x, []) if isinstance(x, str) else x
                lines.append(f"- {head}")
                lines += [f"  - {s}" for s in subs]
            parts.append("\n".join(lines))
        elif t == "table":
            parts.append(table(b["head"], b["rows"]))
        elif t == "img":
            n_img += 1
            name = f"{rep.get('file_stem', 'report')}_그림{n_img}.png"     # 보고서마다 이름이 달라야 서로 덮어쓰지 않는다
            with open(os.path.join(img_dir, name), "wb") as f:
                f.write(b["png"])
            parts.append(f"![{cell(b.get('cap', ''))}]({name})")
            if b.get("cap"):
                parts.append(f"※ {b['cap']}")
        elif t == "note" and b.get("kind") == "desc":      # 표 앞 설명 '- 글' (□ 항목이 되지 않게 '-' 를 글자로)
            parts.append("\\- " + b["text"])
        elif t == "note" and b.get("kind") == "annex":     # 부록 표 아래 설명 (괄호 글 그대로)
            parts.append(b["text"])
        elif t == "note":
            parts.append(f"※ {b['text']}")
        elif t == "annex":                           # '붙임 | 일자별 현황' 머리 (kordoc 서식에는 장 띠 대신 굵은 한 줄)
            parts.append(f"**[{b.get('label', '붙임')}] {b['text']}**")
        elif t == "ttitle":                          # 표 제목 '<제보 유형별 상위 5개>' (굵게)
            parts.append("**" + b["text"].replace("<", "\\<").replace(">", "\\>") + "**")
        elif t == "break":                         # 쪽 나눔 표시 (hwpx_fix 가 이 줄을 지우고 다음 문단을 새 쪽에서 시작)
            from .hwpx_fix import PAGE_MARK
            parts.append(PAGE_MARK)
    return "\n\n".join(parts) + "\n"
