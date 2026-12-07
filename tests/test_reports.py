"""통계 보고서(근무별·월별) 시험: 숫자 계산·문장·마크다운·자동 생성 시점. kordoc 은 부르지 않는다 (임시 DB·임시 폴더).
    python tests/test_reports.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import report_stats as st  # noqa: E402
from app import reports  # noqa: E402
from app.db import DB  # noqa: E402
from app.records import warn_rows  # noqa: E402
from app.report_doc import shift_report  # noqa: E402
from app.report_md import to_markdown  # noqa: E402
from app.report_month import month_report  # noqa: E402

DAY = "2026-11-20"
S0, S1 = st.shift_range(DAY, "주간")
MIN = 60000


def tmpdb() -> DB:
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    return DB(path)


def add(db, i, minute, region="충남 천안시", province="충청남도", typ="대설", sev=2, author="a", flags=(), rel=True, origin="collector"):
    a = {"relevant": rel, "disaster_type": typ if rel else "없음", "severity": sev if rel else 0, "confidence": 0.8, "flags": list(flags),
         "summary": f"{typ} 제보 {i}", "media_severity": 0}
    db._exec("INSERT INTO reports(source_id, region, province, text, posted_at, collected_at, media, status, analysis, analyzer, origin, author) "
             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
             (f"s{i}", region, province, "원문은 보고서에 싣지 않음", S0 + minute * MIN, S0 + minute * MIN, "[]", "done", json.dumps(a, ensure_ascii=False),
              "external", origin, author))


def seed(db):
    # 천안: 09:00 부터 대설 제보 3명(심각도 2·3), 같은 사람이 한 번 더. 서울: 일상 글 2건, 체감 1건. 시연 제보 1건(통계 제외)
    add(db, 1, 60, author="a")
    add(db, 2, 70, author="b", sev=3)
    add(db, 3, 80, author="c")
    add(db, 4, 90, author="a")
    add(db, 5, 30, region="서울 강남구", province="서울특별시", rel=False, author="d")
    add(db, 6, 31, region="서울 강남구", province="서울특별시", rel=False, author="e")
    add(db, 7, 400, region="서울 강남구", province="서울특별시", typ="한파", sev=1, author="f", flags=("체감언급",))
    add(db, 8, 100, origin="mock", author="z")
    # 대설주의보: 천안 10:30 발표 (첫 제보 09:00 보다 90분 늦음)
    items = [{"areaCode": "L1060400", "areaName": "천안", "warnVar": 8, "command": "1", "warnStress": 0, "tmFc": "202611201030",
              "tmSeq": 1, "cancel": 0, "startTime": "202611201030"}]
    rows = warn_rows(items, 1.0)
    rows = [r[:4] + ("충남 천안시",) + r[5:] for r in rows]          # 구역 → 시군구 키 (구역표와 상관없이 시험)
    db.log_warnings(rows)
    db._exec("INSERT INTO sms_log VALUES (?,?,?,?,?,?,?,?)", ("1", S0 + 120 * MIN, "충청남도 천안시 동남구 ,충청남도 천안시 서북구", "안전안내", "대설", "대설주의보 발효 중", 1, "live"))
    db._exec("INSERT INTO sms_log VALUES (?,?,?,?,?,?,?,?)", ("2", S0 + 121 * MIN, "전국", "위급재난", "기타", "(TEST ALERT) 시험 발송", 1, "live"))
    db._exec("INSERT INTO uptime(run, start_at, end_at, collect_ok) VALUES (?,?,?,?)", ("r", S0, S0 + 200 * MIN, 1))
    db._exec("INSERT INTO uptime(run, start_at, end_at, collect_ok) VALUES (?,?,?,?)", ("r", S0 + 300 * MIN, S1, 1))


def test_shift_range():
    a, b = st.shift_range("2026-11-20", "야간")
    assert st.kst(a).strftime("%m-%d %H") == "11-20 17" and st.kst(b).strftime("%m-%d %H") == "11-21 08"
    a, b = st.month_range("2026-12")
    assert st.kst(a).strftime("%Y-%m-%d") == "2026-12-01" and st.kst(b).strftime("%Y-%m-%d") == "2027-01-01"


def test_summary_counts():
    db = tmpdb(); seed(db)
    reps = st.load_reports(db, S0, S1)
    assert len(reps) == 7                                        # 시연 제보는 빠진다
    sm = st.report_summary(reps)
    assert (sm["total"], sm["rel"], sm["rel_people"], sm["dmg"], sm["feel"]) == (7, 5, 4, 1, 1)
    t = st.by_type(reps)
    assert t[0]["type"] == "대설" and t[0]["n"] == 4 and t[0]["people"] == 3


def test_lead_and_coverage_and_sms():
    db = tmpdb(); seed(db)
    reps = st.load_reports(db, S0, S1)
    warn = st.warnings(db, S0, S1)
    lead = st.lead_times(reps, warn)
    assert lead and lead[0]["key"] == "충남 천안시" and lead[0]["lead_min"] == 90
    cov = st.coverage(db, S0, S1)
    assert cov["known"] and len(cov["gaps"]) == 1                 # 200~300분 사이 수집 공백
    sms = st.sms_list(db, S0, S1)
    assert [m["sn"] for m in sms] == ["1"]                        # 시험 발송 문자 제외


def test_shift_report_blocks_and_markdown():
    db = tmpdb(); seed(db)
    rep = shift_report(db, DAY, "주간", {})
    assert rep["file_stem"] == "2026-11-20_주간"
    text = json.dumps(rep["blocks"], ensure_ascii=False, default=str)
    assert "원문은 보고서에 싣지 않음" not in text                  # 제보 원문은 싣지 않는다
    assert "특보보다 제보가 먼저 들어온 지역 1곳" in text
    assert "수집 공백 1구간" in text
    with tempfile.TemporaryDirectory() as d:
        md = to_markdown(rep, d)
        assert md.startswith("# 제보톡 모니터링 보고\n\n") and not md.startswith("# 제보톡 모니터링 보고\n\n> ")   # 제목 아래 요약 상자는 뺐다
        assert "나머지는 '그 밖'으로 합침" in text                    # 상위 5 밖은 '그 밖' 한 줄 (표 합 = 요약 건수)
        assert "서울상황센터" in json.dumps(rep["blocks"][0], ensure_ascii=False)
        assert "\n- 재난 관련 5건, 피해 관련 1건\n  - " in md       # □ 요지 / ○ 세부
        assert "## 주요 상황" in md and "## 1." not in md             # 장 번호는 kordoc 이 붙인다
        assert "—" not in md                                        # 공문서에 줄표를 쓰지 않는다
        pngs = [f for f in os.listdir(d) if f.endswith(".png")]
        assert pngs and all(f.startswith("2026-11-20_주간_") for f in pngs)


def test_month_report_runs():
    db = tmpdb(); seed(db)
    rep = month_report(db, "2026-11", {})
    assert rep["file_stem"] == "2026-11_월보"
    text = json.dumps(rep["blocks"], ensure_ascii=False, default=str)
    assert "11/20(금)" in text and "특보보다 먼저 포착" in text


def test_hwpx_fix_keeps_tables_and_order():
    """kordoc 모양의 작은 hwpx: 작은 표는 나누지 않고 글자처럼(순서 유지), 큰 표는 머리 행 되풀이, 표 앞 설명·그림은 다음 문단과 함께."""
    import zipfile
    from app.hwpx_fix import PAGE_MARK, fix_layout
    para = lambda pid, inner: f'  <hp:p paraPrIDRef="{pid}" styleIDRef="0">{inner}</hp:p>'
    tbl = lambda rows, name="": (f'<hp:run><hp:tbl id="1" pageBreak="CELL" repeatHeader="0" rowCnt="{rows}" colCnt="1"><hp:sz/>'
                                 f'<hp:pos treatAsChar="0" vertRelTo="PARA"/><hp:tr><hp:tc name="{name}" header="0"><hp:t>칸</hp:t></hp:tc></hp:tr></hp:tbl></hp:run>')
    sec = "\n".join(['<?xml version="1.0"?>', '<hs:sec>',
                      para(1, tbl(1, "__kordoc_h2")),                     # 장 띠 (kordoc 이름 있음) → 그대로
                      para(2, "<hp:run><hp:t>※ 표 설명</hp:t></hp:run>"),   # 표 앞 설명 → 다음 문단과 함께
                      para(3, tbl(6)),                                    # 작은 표 → 나누지 않음 + 글자처럼
                      para(2, f"<hp:run><hp:t>{PAGE_MARK}</hp:t></hp:run>"),  # 쪽 나눔 표시 → 지워지고 다음 문단이 새 쪽
                      para(3, tbl(40)),                                   # 큰 표 → 머리 행 되풀이
                      "</hs:sec>"])
    head = ('<hh:paraProperties itemCnt="4">' + "".join(
        f'<hh:paraPr id="{i}"><hh:align horizontal="RIGHT"/><hh:breakSetting keepWithNext="0" pageBreakBefore="0"/>'
        f'<hh:lineSpacing type="PERCENT" value="180"/></hh:paraPr>' for i in range(4)) + "</hh:paraProperties>")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.hwpx")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/hwp+zip")
            z.writestr("Contents/header.xml", head)
            z.writestr("Contents/section0.xml", sec)
        stat = fix_layout(path, 22)
        with zipfile.ZipFile(path) as z:
            s, h = z.read("Contents/section0.xml").decode(), z.read("Contents/header.xml").decode()
            assert z.namelist()[0] == "mimetype"
    assert stat == {"tables_kept": 1, "tables_repeat": 1, "keep": 1, "breaks": 1}
    assert PAGE_MARK not in s
    small, big = s.split('rowCnt="6"')[0][-80:] + s.split('rowCnt="6"')[1][:120], s.split('rowCnt="40"')[0][-80:] + s.split('rowCnt="40"')[1][:200]
    assert 'pageBreak="NONE"' in small and 'treatAsChar="1"' in small
    assert 'repeatHeader="1"' in big and 'header="1"' in big and 'treatAsChar="0"' in big
    assert 'itemCnt="7"' in h                                         # 새 문단 모양 3개 (표 앞 설명·작은 표·쪽 나눔)
    assert h.count('keepWithNext="1"') == 1 and h.count('pageBreakBefore="1"') == 1 and 'value="100"' in h


def test_table_cells_are_escaped():
    with tempfile.TemporaryDirectory() as d:
        md = to_markdown({"file_stem": "x", "blocks": [{"t": "table", "head": ["a|b"], "rows": [["줄\n바꿈 — 표"]]}]}, d)
        assert "a／b" in md and "줄 바꿈, 표" in md


def test_due_schedule():
    with tempfile.TemporaryDirectory() as d:
        cfg = {"reports": {"dir": d, "start_date": "2026-11-20", "catchup_days": 2, "grace_min": 3}}
        now = st.shift_range("2026-11-21", "주간")[0] + 10 * MIN     # 11/21 08:10
        assert reports.due(cfg, now) == [("shift", "2026-11-20", "주간"), ("shift", "2026-11-20", "야간")]
        (Path(d) / "2026" / "11").mkdir(parents=True)
        (Path(d) / "2026" / "11" / "2026-11-20_주간.hwpx").write_bytes(b"x")
        assert reports.due(cfg, now) == [("shift", "2026-11-20", "야간")]       # 이미 있는 것은 다시 만들지 않는다
        early = st.shift_range("2026-11-21", "주간")[0] + 1 * MIN               # 끝나고 3분이 지나기 전
        assert ("shift", "2026-11-20", "야간") not in reports.due(cfg, early)
        dec1 = st.month_range("2026-12")[0] + 8 * 60 * MIN + 5 * MIN           # 12/1 08:05 → 11월 월보
        assert ("month", "2026-11") in reports.due(cfg, dec1)
        nov1 = st.month_range("2026-11")[0] + 9 * 60 * MIN                     # 시작일 전 달(10월) 월보는 자동으로 만들지 않는다
        assert not [x for x in reports.due(cfg, nov1) if x[0] == "month"]


def test_reference_template_report():
    """사용자 레퍼런스 틀(app/report_templates/shift.hwpx)로 만든 한글 파일: 틀의 모양을 쓰고 그날 글·표 줄 수·그림만 바뀐다."""
    import re
    import zipfile
    import xml.etree.ElementTree as ET
    from app.report_hwpx import build
    db = tmpdb(); seed(db)
    rep = shift_report(db, DAY, "주간", {})
    text = json.dumps(rep["blocks"], ensure_ascii=False, default=str)
    assert "담당자 메모" not in text                                           # 사용자 요청으로 뺌
    assert '"t": "h", "text": "주요 상황"}, {"t": "kpi"' in text                # Ⅰ 장 제목 아래에 요약 표
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "r.hwpx")
        build(rep, out)
        with zipfile.ZipFile(out) as z:
            names, mt = z.namelist(), z.getinfo("mimetype").compress_type
            sec = z.read("Contents/section0.xml").decode("utf-8")
            head = z.read("Contents/header.xml").decode("utf-8")
            png = z.read("BinData/image1.png")
        assert names[0] == "mimetype" and mt == zipfile.ZIP_STORED
        ET.fromstring(sec)                                                     # XML 이 깨지지 않았다
        ET.fromstring(head)
        assert "2026. 11. 20." in sec and "1,369건" not in sec                  # 틀의 예시 숫자가 남지 않는다
        assert "&lt;제보 유형별 상위 5개&gt;" in sec and "&lt;제보 지역별 상위 5개&gt;" in sec
        assert "담당자 메모" not in sec and "<hp:linesegarray>" not in sec
        tbls = re.findall(r'<hp:tbl [^>]*rowCnt="(\d+)" colCnt="6"', sec)
        types = next(b for b in rep["blocks"] if b["t"] == "table" and b["head"][0] == "유형")
        regs = next(b for b in rep["blocks"] if b["t"] == "table" and b["head"][0] == "지역")
        assert tbls == [str(len(types["rows"]) + 1), str(len(regs["rows"]) + 1)]   # 표 줄 수 = 머리 + 자료
        img = next(b for b in rep["blocks"] if b["t"] == "img")
        assert png == img["png"]                                                # 그래프는 그날 그림
        assert "keepWithNext=\"1\"" in head                                    # 표 제목은 표와 같은 쪽에
    db.conn.close()


def test_month_template_report():
    """사용자가 고친 월보 레퍼런스(app/report_templates/month.hwpx)로 만든 한글 파일: 틀 모양에 그달 글·표 줄 수만 바뀐다."""
    import re
    import zipfile
    import xml.etree.ElementTree as ET
    from app.report_month_hwpx import build, squeeze_sub
    db = tmpdb(); seed(db)
    rep = month_report(db, "2026-11", {})
    text = json.dumps(rep["blocks"], ensure_ascii=False, default=str)
    assert "담당자 의견" not in text and "보고하고자 함" not in text and "생성 20" not in text   # 사용자가 뺀 것
    assert [b["t"] for b in rep["blocks"][:3]] == ["title", "h", "kpi"]                  # Ⅰ 장 제목 아래 요약 표
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "m.hwpx")
        build(rep, out)
        with zipfile.ZipFile(out) as z:
            names, mt = z.namelist(), z.getinfo("mimetype").compress_type
            sec = z.read("Contents/section0.xml").decode("utf-8")
            png = z.read("BinData/image1.png")
        assert names[0] == "mimetype" and mt == zipfile.ZIP_STORED
        ET.fromstring(sec)                                                     # XML 이 깨지지 않았다
        assert "44,789건" not in sec and "<hp:linesegarray>" not in sec        # 틀의 예시 숫자가 남지 않는다
        assert "&lt; 근무별 비교 " in sec and "붙임" in sec and "일자별 현황" in sec and "(수집률: " in sec
        assert "- 특보보다 먼저 포착한 사례: " in sec and "[기준]" in sec
        assert re.search(r'rowCnt="31" colCnt="8"', sec)                       # 부록: 머리 + 30일
        types = next(b for b in rep["blocks"] if b["t"] == "table" and b["head"][0] == "유형")
        assert re.search(rf'rowCnt="{len(types["rows"]) + 1}" colCnt="7"', sec)
        heads = re.findall(r"<hp:t>([ⅠⅡⅢⅣⅤⅥⅦ])</hp:t>", sec)
        assert heads == list("ⅠⅡⅢⅣⅤⅥⅦ")                                       # 장 번호 차례대로
        assert png == next(b for b in rep["blocks"] if b["t"] == "img")["png"]
    assert not squeeze_sub("짧은 글") and not squeeze_sub("가" * 80)              # 짧거나 많이 넘치면 좁히지 않는다
    assert squeeze_sub("11/17(화) 충북 청주시(지진, 33명), 11/5(목) 경기 수원시(물, 25명), 11/5(목) 경기 용인시(물, 23명)")
    db.conn.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
