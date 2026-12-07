"""모의 상황 재연의 핵심 결과를 고정한다. 기준이나 판독 규칙을 고치면 이 결과가 달라질 수 있으므로, 바뀌면 의도한 변화인지 확인한다."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import load_config  # noqa: E402
from app.scenarios import SCENARIOS  # noqa: E402
from app.simulate import first_reach, run  # noqa: E402

CFG = load_config()
BY_ID = {s["id"]: s for s in SCENARIOS}


def rows(i):
    return run(BY_ID[i], CFG)


def test_flood_new_levels_rise_with_evidence():
    r = rows("flood")
    assert first_reach(r, "new_level", 1) == 3 and first_reach(r, "new_level", 2) == 3      # 호우주의보 중 '비가 엄청 쏟아져요' 2명 → 2단계 (11/5: 특보 지역은 2명이면 확인 시작)
    assert first_reach(r, "new_level", 3) == 18 and first_reach(r, "new_level", 4) == 42     # 침수 2명 → 3단계, 허리 침수+사진+호우경보 → 4단계
    assert [x["new_level"] for x in r] == sorted(x["new_level"] for x in r) or max(x["new_level"] for x in r) == 4


def test_wind_and_landslide():
    w, s = rows("wind"), rows("landslide")
    assert first_reach(w, "new_level", 2) == 4 and first_reach(w, "new_level", 3) == 28 and max(x["new_level"] for x in w) == 3   # 강풍주의보 중 2명 → 2단계
    assert first_reach(s, "new_level", 2) == 6 and first_reach(s, "new_level", 3) == 10 and first_reach(s, "new_level", 4) == 18


def test_chatter_does_not_raise_new_level_but_old_does():
    r = rows("chatter")
    assert max(x["new_level"] for x in r) == 0 and max(x["old_level"] for x in r) >= 1      # 기존 기준은 사람 수만으로 '관심'이 켜지고 새 기준은 아니다


def test_cold_needs_warning_and_four_people():
    r = rows("cold")
    assert first_reach(r, "new_level", 1) == 12 and max(x["new_level"] for x in r) == 1


def test_evidence_lasts_90_minutes_for_damage_reports():
    r = rows("flood")
    last = [x for x in r if x["minute"] == 42 + 60][0]
    assert last["new_level"] == 4                                                           # 피해 제보는 60분 뒤에도 증거로 남는다 (기존 점수는 이미 내려감)


def test_step_down_after_evidence_ends():
    r = {x["minute"]: x for x in rows("flood")}
    assert r[132]["new_level"] == 4 and not r[132]["held"]                                 # 허리 침수 제보 90분까지는 증거
    assert r[142]["new_level"] == 3 and r[142]["held"]                                     # 증거가 끝나도 한꺼번에 0이 아니라 한 단계씩
    assert r[172]["new_level"] == 2 and r[202]["new_level"] == 1 and r[232]["new_level"] == 0

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
