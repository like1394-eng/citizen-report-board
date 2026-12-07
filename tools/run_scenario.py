"""모의 상황 재연: 가상의 제보를 시간 순서로 넣어, 기존 점수 기준과 새 기준(제보 1~4단계)이 단계를 어떻게 바꾸는지 나란히 보여 준다.

    python tools/run_scenario.py                 # 모든 시나리오
    python tools/run_scenario.py --id flood      # 하나만
    python tools/run_scenario.py --list          # 목록
    python tools/run_scenario.py --out D:/보고서  # 마크다운 보고서를 이 폴더에 저장 (기본 data/scenario_reports)

운영 중인 서버·DB는 건드리지 않는다 (같은 계산 코드를 메모리에서만 돌린다). 제보 글은 실제 판독 규칙(app/analyzer/rules.py)을 그대로 거친다.
시나리오는 tools/scenarios.py 에 있다. 모두 가상의 상황이다.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import load_config  # noqa: E402
from app.levels import LEVEL_MEANS, LEVEL_NAMES  # noqa: E402
from app.scenarios import SCENARIOS  # noqa: E402
from app.scoring import LEVELS  # noqa: E402

from app.simulate import MIN, T0, first_reach, run  # noqa: E402


def markdown(sc: dict, rows: list[dict]) -> str:
    L = [f"# 모의 상황: {sc['title']}", "", f"- 지역: {sc['region']} (가상) · 시작 시각을 +0분으로 한 경과 시간", f"- 설명: {sc['about']}",
         "- 기존 점수 기준과 새 기준(제보 1~4단계)에 같은 제보를 넣은 결과입니다. 모두 가상의 상황이며 운영 기록에는 쓰지 않았습니다.", "",
         "| 시점 | 일어난 일 | 기존 기준(점수) | 새 기준(제보 단계) | 새 기준 근거 |", "| --- | --- | --- | --- | --- |"]
    for r in rows:
        new = f"{r['new_name']} · {r['new_means']}" if r["new_level"] else "단계 없음"
        L.append(f"| +{r['minute']}분 | {r['event'] or '-'} | {r['old_name']} ({r['old_score']:.2f}) | {new} | {r['reason']}{' · ' + r['official'] if r['official'] and r['new_level'] else ''} |")
    L += ["", "## 요약", ""]
    for lv in (1, 2, 3, 4):
        o, n = first_reach(rows, "old_level", lv), first_reach(rows, "new_level", lv)
        if o is None and n is None:
            continue
        L.append(f"- 새 기준 {LEVEL_NAMES[lv]}({LEVEL_MEANS[lv]}) 도달: " + (f"+{n}분" if n is not None else "도달하지 않음")
                 + " / 기존 기준 같은 높이(" + LEVELS[lv] + ") 도달: " + (f"+{o}분" if o is not None else "도달하지 않음"))
    top_old, top_new = max(r["old_level"] for r in rows), max(r["new_level"] for r in rows)
    L.append(f"- 최고 단계: 기존 {LEVELS[top_old]} / 새 기준 {LEVEL_NAMES[top_new]}" + (f" · {LEVEL_MEANS[top_new]}" if top_new else ""))
    return "\n".join(L) + "\n"


def console(sc: dict, rows: list[dict]) -> None:
    print(f"\n■ {sc['title']}  ({sc['region']}, 가상)")
    print(f"{'시점':>6}  {'기존 기준':<18}{'새 기준':<24}일어난 일")
    for r in rows:
        old = f"{LEVELS[r['old_level']]}({r['old_score']:.2f})"
        new = f"{r['new_name']}" if r["new_level"] else "단계 없음"
        print(f"{'+' + str(r['minute']) + '분':>6}  {old:<18}{new:<24}{r['event'][:70]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--id")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.list:
        for s in SCENARIOS:
            print(f"{s['id']:<10} {s['title']}")
        sys.exit(0)
    cfg = load_config()
    out = Path(a.out) if a.out else Path(__file__).resolve().parent.parent / "data" / "scenario_reports"
    out.mkdir(parents=True, exist_ok=True)
    chosen = [s for s in SCENARIOS if not a.id or s["id"] == a.id]
    if not chosen:
        sys.exit(f"없는 시나리오: {a.id}")
    summary = ["# 모의 상황 재연 요약 (가상 상황, 기존 점수 기준 vs 새 기준)", "",
               "| 상황 | 새 기준 최고 단계 | 새 기준 2단계 도달 | 새 기준 3단계 도달 | 새 기준 4단계 도달 | 기존 기준 최고 단계 |", "| --- | --- | --- | --- | --- | --- |"]
    for s in chosen:
        rows = run(s, cfg)
        console(s, rows)
        (out / f"{s['id']}.md").write_text(markdown(s, rows), encoding="utf-8")
        top_n, top_o = max(r["new_level"] for r in rows), max(r["old_level"] for r in rows)
        reach = lambda lv: (f"+{first_reach(rows, 'new_level', lv)}분" if first_reach(rows, "new_level", lv) is not None else "-")
        summary.append(f"| {s['title']} | {LEVEL_NAMES[top_n] if top_n else '단계 없음'} | {reach(2)} | {reach(3)} | {reach(4)} | {LEVELS[top_o]} |")
    if len(chosen) > 1:
        (out / "00_전체요약.md").write_text(chr(10).join(summary) + chr(10), encoding="utf-8")
    print(f"{chr(10)}보고서 {len(chosen)}건을 {out} 에 저장했습니다.")
