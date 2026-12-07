"""새 기준 시험 운영: 전환을 검토할 만큼 자료가 모였는지 알리는 판단."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.levels import trial_status  # noqa: E402

DAY = 86400000
START = 1_800_000_000_000


def rise(region, old, new, at=START):
    return {"region": region, "old_level": old, "new_level": new, "at": at}


def events(n):
    """서로 다른 지역에서 2단계로 올라갔다 내려온 사례 n건"""
    rows = []
    for i in range(n):
        rows += [rise(f"r{i}", 1, 2), rise(f"r{i}", 0, 0)]
    return rows


def test_running_then_ready_after_14_days_and_5_events():
    assert trial_status(events(5), 0, START, START + 3 * DAY)["state"] == "running"
    assert trial_status(events(4), 0, START, START + 15 * DAY)["state"] == "thin"          # 기간은 찼지만 사례 부족
    s = trial_status(events(5), 2, START, START + 15 * DAY)
    assert s["state"] == "ready" and s["events2"] == 5 and s["decisions"] == 2 and "전환 검토 준비됨" in s["message"]


def test_early_ready_when_many_events():
    assert trial_status(events(10), 0, START, START + 6 * DAY)["state"] == "running"
    assert trial_status(events(10), 0, START, START + 7.5 * DAY)["state"] == "ready"


def test_counts_rises_not_every_row():
    rows = [rise("a", 1, 2), rise("a", 2, 2), rise("a", 2, 3), rise("a", 1, 1), rise("a", 2, 2)]   # 같은 지역: 2단계 진입 2번, 3단계 진입 1번
    s = trial_status(rows, 0, START, START + DAY)
    assert s["events2"] == 2 and s["events3"] == 1


def test_reverted_does_not_suggest_switch():
    s = trial_status(events(5), 0, START, START + 15 * DAY, reverted=True)
    assert s["state"] == "reverted" and "되돌린" in s["message"] and "전환 검토" not in s["message"]


def test_off_without_start_date():
    assert trial_status([], 0, None, START)["state"] == "off"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
