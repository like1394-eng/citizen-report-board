"""근무별 보고서 쪽·줄 맞춤(app/report_fit.py)의 판단 시험 — 한글 없이, 한글이 잰 값처럼 숫자를 넣어 본다.
실제 한글로 재는 부분(ops/hwpx_measure.ps1)은 한글이 있는 PC 에서 보고서를 만들 때 쓰인다.
    python tests/test_report_fit.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.report_doc import compact_warns  # noqa: E402
from app.report_fit import MAX_CELL_PCT, _Fitter, _line_problems, cell_need_pct  # noqa: E402
from app.report_hwpx import Fit, Template, items_text, list_cells  # noqa: E402

LIST = "경기 안양시(최근 1시간 8명), 경기 부천시(최근 1시간 3명), 서울 종로구(최근 1시간 2명), 강원 태백시(최근 1시간 2명)"
LEAD = 9            # 'ㅇ' 1칸 + 탭 8칸 (한글은 탭을 8칸으로 센다)


def info(text, *line_starts_in_text):
    return {"len": LEAD + len(text), "starts": [0] + [LEAD + c for c in line_starts_in_text]}


def test_items_text_breaks_before_item():
    assert items_text(LIST, {3}) == "경기 안양시(최근 1시간 8명), 경기 부천시(최근 1시간 3명), 서울 종로구(최근 1시간 2명),\n강원 태백시(최근 1시간 2명)"
    assert items_text(LIST) == LIST


def test_line_problems():
    one = _line_problems(LIST, info(LIST))
    assert one[0] == 1 and one[3] == []
    c = LIST.index("명), 강원") - 0                                  # '…(최근 1시간 2' 다음 '명)' 이 다음 줄로 (사용자 사례 4)
    n, tail, per_line, probs = _line_problems(LIST, info(LIST, c))
    assert n == 2 and probs == [(2, 2)]                             # 3번째 항목에서 2글자만 내려감 → 자간으로 끌어올릴 수 있음
    c2 = LIST.index("강원")                                         # 쉼표 뒤에서 바뀐 줄은 문제 아님
    assert _line_problems(LIST, info(LIST, c2))[3] == []
    br = items_text(LIST, {3})                                      # 넣은 줄 바꿈 뒤도 문제 아님
    assert _line_problems(br, info(br, br.index("강원")))[3] == []
    t = "적설 삼각봉 28.5cm, 일 강수 적성 21.5mm, 순간풍속 미시령 27.6m/s, 최저기온 강림 -9.9℃"   # 사용자 사례 3
    n, tail, per_line, probs = _line_problems(t, info(t, t.index("-9.9")))
    assert tail == len("-9.9℃") and probs == [(3, len("-9.9℃"))]


def test_compact_warns_and_fit_defaults():
    assert compact_warns("강풍주의보, 대설주의보") == "강풍·대설주의보"
    assert compact_warns("강풍주의보, 호우경보, 대설주의보") == "호우경보, 강풍·대설주의보"
    assert compact_warns("-") == "-"
    f = Fit()
    assert not (f.chart_h or f.spacing or f.lines or f.condense or f.breaks or f.keep or f.row_extra or f.cells)   # 기본값 = 레퍼런스 그대로


def test_hangul_not_answering_pauses_automation():
    """한글이 두 번 멈추면(서버 PC 의 '접근 허용' 확인 창 등): 재기를 그만두고 한동안 한글을 쓰지 않는다 (PDF 는 브라우저로).
    한 번 멈춘 것은 우연일 수 있어 정리하고 다시 해 본다 — 다음이 되면 쉬지 않는다."""
    import tempfile
    from app import report_fit, reports
    calls = []
    real_run, real_kill, real_inst = reports._run, reports.kill_hwp_automation, reports.hancom_installed
    reports._run = lambda args, timeout=180: (calls.append(timeout), (-1, f"{timeout}초 안에 끝나지 않음"))[1]
    reports.kill_hwp_automation = lambda: 0
    reports.hancom_installed = lambda: True
    try:
        reports._HANCOM.update(until=0.0, why="")
        with tempfile.TemporaryDirectory() as d:
            assert report_fit.measure(Path(d) / "x.hwpx", [1], Path(d) / "x.json") is None
        assert len(calls) == 2 and not reports.hancom_usable()          # 두 번 기다리고 그만둠, 이후 한글 안 씀
        assert "응답 없음" in reports._HANCOM["why"]

        reports._HANCOM.update(until=0.0, why="")                       # 한 번 멈췄다가 다음에 되는 경우
        calls.clear()

        def once(args, timeout=180):
            calls.append(timeout)
            if len(calls) == 1:
                return -1, f"{timeout}초 안에 끝나지 않음"
            Path(args[args.index("-Json") + 1]).write_text('{"pages": 1, "page_starts": [[0,0,0]], "lines": {}}', encoding="utf-8-sig")
            return 0, ""
        reports._run = once
        with tempfile.TemporaryDirectory() as d:
            got = report_fit.measure(Path(d) / "x.hwpx", [1], Path(d) / "x.json")
        assert got and got["pages"] == 1 and reports.hancom_usable() and len(calls) == 2
    finally:
        reports._run, reports.kill_hwp_automation, reports.hancom_installed = real_run, real_kill, real_inst
        reports._HANCOM.update(until=0.0, why="")


def test_table_cell_to_one_line():
    """사용자 사례: '서울 영등포구' 칸이 두 줄 → 자간을 좁혀 한 줄. 한도(15%)를 넘어야 하면 두 줄 그대로."""
    import os
    import tempfile
    assert cell_need_pct("경기 고양시", 8034, 12) == 0                                       # 이미 한 줄
    assert cell_need_pct("서울 영등포구", 8034, 12) == 12                                    # 한글로 재서 확인한 값 (사용자는 -13)
    assert cell_need_pct("아주 긴 지역 이름이 들어간 칸의 글자", 8034, 12) > MAX_CELL_PCT + 3    # 너무 길면 줄 바꿈 그대로

    # 실제 틀로 만들고, 한글이 '서울 영등포구' 칸을 두 줄로 쟀다고 했을 때
    rows = [["경기 고양시", "7", "7", "한파", "-", "-"], ["서울 영등포구", "4", "4", "한파", "-", "-"], ["그 밖 69곳", "105", "108", "한파", "-", "-"]]
    rep = {"blocks": [{"t": "title", "text": "제보톡 모니터링 보고", "sub": "(x)"}, {"t": "h", "text": "주요 상황"},
                      {"t": "kpi", "items": [(f"이름{i}", "1건", "설명") for i in range(8)]}, {"t": "bullets", "items": [("가", ["나"])]},
                      {"t": "h", "text": "제보 현황"},
                      {"t": "table", "head": ["유형", "건수", "제보자", "피해 관련", "평소", "주요 지역"], "rows": [["한파", "1", "1", "0", "-", "경기 고양시"]]},
                      {"t": "table", "head": ["지역", "제보자", "건수", "주 유형", "상황판 판정", "같은 시간 특보"], "rows": rows}], "file_stem": "x"}
    with tempfile.TemporaryDirectory() as d:
        from pathlib import Path as P
        fitter = _Fitter(rep, P(d), Template())
        fit = Fit()
        fitter.tpl.build(rep, os.path.join(d, "a.hwpx"), fit)
        cells = fitter.tpl.last_cells
        seen = [{"len": 0, "n": 1}] + [{"len": len(c["text"]), "n": 2 if c["text"] == "서울 영등포구" else 1} for c in cells]
        st: dict = {}
        assert fitter.fix_cells(fit, {"cells": seen}, st) and fit.cells == {("reg", 2, 0): 12}
        fitter.tpl.build(rep, os.path.join(d, "b.hwpx"), fit)
        c = next(c for c in fitter.tpl.last_cells if c["text"] == "서울 영등포구")
        import re
        import zipfile
        head = zipfile.ZipFile(os.path.join(d, "b.hwpx")).read("Contents/header.xml").decode("utf-8")
        sp = re.search(rf'<hh:charPr id="{c["chars"][0]}".*?<hh:spacing hangul="(-?\d+)"', head, re.S).group(1)
        assert sp == "-12"                                                                       # 그 칸만 -12%, 다른 칸은 그대로
        other = next(x for x in fitter.tpl.last_cells if x["text"] == "경기 고양시" and x["kind"] == "reg")
        assert re.search(rf'<hh:charPr id="{other["chars"][0]}".*?<hh:spacing hangul="(-?\d+)"', head, re.S).group(1) == "0"
        # 재 보니 한 칸이 모자라면 1%씩 더, 한도까지 안 되면 되돌린다
        assert fitter.fix_cells(fit, {"cells": seen}, st) and fit.cells[("reg", 2, 0)] == 13
        for _ in range(MAX_CELL_PCT):
            if not fitter.fix_cells(fit, {"cells": seen}, st):
                break
        assert ("reg", 2, 0) not in fit.cells and st[("reg", 2, 0)] == "done"
        bad = seen[:-1]                                                                          # 칸 순서를 맞출 수 없으면 손대지 않는다
        assert not fitter.fix_cells(Fit(), {"cells": bad[:3]}, {})


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
