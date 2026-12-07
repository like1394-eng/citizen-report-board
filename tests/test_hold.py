"""'관심'·'주의' 단계 유지(10분) 시험: 점수가 기준선 근처에서 오르내려도 단계가 깜빡이지 않는지.
    python tests/test_hold.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.scoring import apply_hold  # noqa: E402

MIN = 60000
T0 = 1_000_000_000_000.0


def sc(name, level):
    return {"name": name, "level": level, "score": 1.0}


def run(peaks, level, at_min, name="제주 제주시", hold=10):
    s = [sc(name, level)]
    apply_hold(s, peaks, T0 + at_min * MIN, hold)
    return s[0]


def test_interest_level_is_held_for_ten_minutes_then_released():
    p = {}
    assert run(p, 1, 0)["level"] == 1                                 # 관심으로 오름
    a = run(p, 0, 3)                                                  # 3분 뒤 점수가 내려감 → 유지
    assert a["level"] == 1 and a["level_now"] == 0 and a["held"] is True and a["held_until"] == T0 + 10 * MIN
    b = run(p, 0, 9.9)
    assert b["level"] == 1 and b["held"]
    c = run(p, 0, 10.1)                                               # 10분이 지나면 내려간다
    assert c["level"] == 0 and c["held"] is False and c["held_until"] is None


def test_flicker_around_threshold_is_smoothed_and_timer_refreshes():
    p = {}
    seq = [(0, 1), (2, 0), (4, 1), (6, 0), (8, 0), (13, 0), (15, 0)]  # 4분에 다시 올라가면 그때부터 10분을 다시 센다
    shown = [run(p, lv, t)["level"] for t, lv in seq]
    assert shown == [1, 1, 1, 1, 1, 1, 0]                             # 13분까지 유지(4분+10분=14분), 15분에 내려감


def test_high_levels_are_not_held():
    p = {}
    assert run(p, 3, 0)["level"] == 3
    d = run(p, 0, 1)                                                  # 경계였다가 바로 내려가면 유지하지 않는다
    assert d["level"] == 0 and d["held"] is False
    assert run(p, 4, 2)["level"] == 4 and run(p, 2, 3)["level"] == 2  # 심각 → 주의로 내려가는 것은 그대로(점수 그대로)


def test_higher_current_level_is_never_lowered_and_peak_decays_stepwise():
    p = {}
    run(p, 2, 0)                                                      # 주의
    e = run(p, 1, 4)                                                  # 점수가 관심 수준으로 내려옴 → 주의를 10분 유지
    assert e["level"] == 2 and e["held"] and e["level_now"] == 1
    f = run(p, 1, 11)                                                 # 유지 시간이 끝나면 지금 단계(관심)가 된다
    assert f["level"] == 1 and f["held"] is False
    g = run(p, 3, 12)                                                 # 올라가는 것은 늘 바로 반영
    assert g["level"] == 3 and g["held"] is False


def test_regions_are_independent_and_disabled_when_zero():
    p = {}
    run(p, 1, 0, "A")
    assert run(p, 0, 1, "B")["level"] == 0                            # 다른 지역에는 영향 없음
    assert run(p, 0, 1, "A")["level"] == 1
    q = {}
    run(q, 1, 0, hold=0)
    r = run(q, 0, 1, hold=0)
    assert r["level"] == 0 and r["held"] is False                     # hold_min 0 이면 꺼짐


def test_stale_entries_for_disappeared_regions_are_cleaned():
    p = {}
    run(p, 1, 0, "사라질 지역")
    apply_hold([sc("다른 지역", 0)], p, T0 + 30 * MIN, 10)             # 사라진 지역이 목록에 없고 오래됨
    assert "사라질 지역" not in p


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
