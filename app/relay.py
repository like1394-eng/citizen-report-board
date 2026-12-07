"""옮겨 적은 제보(공식 안내·재난문자·뉴스 전달) 알아보기.

직접 보거나 겪은 제보와 달리, 지자체 안내문·재난문자·뉴스를 그대로 옮긴 글은 상황실이 이미 아는 내용이라
'서로 다른 제보자 수'(단계·제보 급증 경보)에는 넣지 않는다. 사건 알림과 제보 목록에는 '공식안내전달' 표시와 함께 그대로 보인다.
판단: AI 판독의 relayed 가 1순위, AI 가 없거나 놓쳤을 때 아래 규칙 (보수적으로 — 애매하면 직접 본 제보로 둔다).
"""
from __future__ import annotations

import re

FLAG = "공식안내전달"

# '[홍천군]', '[행정안전부]', '[○○경찰서]' 같은 기관 표시 (안내문·재난문자 끝이나 앞에 붙는다)
_AGENCY = re.compile(r"\[(?:[가-힣]{1,12}(?:시|군|구|청|도청|부|처|원|공사|공단|경찰서|경찰청|소방서|소방본부|본부|센터|도로관리사무소)|행정안전부|기상청|산림청|한국도로공사)\]")
# 재난문자라는 말 + 안내문 말투 (재난문자 왔다며 자기 동네 상황을 적은 글은 안내문 말투가 없어 걸리지 않는다)
_SMS = re.compile(r"긴급재난문자|위급재난문자|안전안내문자|안전 안내 문자|재난문자|재난 문자|재난알림")
_NOTICE_TONE = re.compile(r"바랍니다|하시기 바라|유의하시|자제하시|주시기 바랍|하시기 바랍니다|안내드립니다|알려드립니다")
_NEWS_HEAD = re.compile(r"^\s*\[(?:속보|단독|종합)\]")


def looks_relayed(text: str) -> bool:
    t = text or ""
    if not t.strip():
        return False
    if _AGENCY.search(t) or _NEWS_HEAD.search(t):
        return True
    return bool(_SMS.search(t) and _NOTICE_TONE.search(t))


def is_relayed(analysis: dict | None) -> bool:
    a = analysis or {}
    return bool(a.get("relayed")) or FLAG in (a.get("flags") or [])


def mark(analysis: dict, text: str) -> bool:
    """판독 결과에 '옮겨 적은 글' 표시를 붙인다 (AI 가 relayed 라고 했거나 규칙에 걸리면). 붙였으면 True."""
    if not analysis.get("relayed") and looks_relayed(text):
        analysis["relayed"] = True
    if analysis.get("relayed"):
        flags = analysis.setdefault("flags", [])
        if FLAG not in flags:
            flags.append(FLAG)
        return True
    return False
