"""휴대폰 알림: 새로 생긴 일만 한 번씩 찾는지 (네트워크 없이 계산만 확인)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.notify import Notifier  # noqa: E402

NOW = 1_800_000_000_000


def mk(**kw):
    return Notifier({"notify": {"enabled": True, **kw}})


def sc(name, level, decision=None):
    return {"name": name, "level": level, "type": "호우", "same": 4, "score": 2.5, "decision": decision}


def inc(key, sev=4, status=""):
    return {"key": key, "type": "화재", "region": "서울 중구", "severity": sev, "people": 2, "credibility": "높음", "status": status, "summary": "상가 화재", "wildfire": False}


def state(**kw):
    base = {"scores": [], "incidents": [], "hazards": {"quakes": [], "typhoons": [], "wildfire": {"sms": [], "news": []}}, "collector": {"mode": "mock"}}
    base.update(kw)
    return base


def test_first_scan_is_baseline_only():
    n = mk()
    assert n.scan(state(scores=[sc("a", 4)], incidents=[inc(1)]), NOW) == []
    assert n.scan(state(scores=[sc("a", 4)], incidents=[inc(1)]), NOW) == []          # 그대로면 계속 조용


def test_level_rise_and_decision():
    n = mk()
    n.scan(state(scores=[sc("a", 2), sc("b", 3)]), NOW)
    out = n.scan(state(scores=[sc("a", 3), sc("b", 4, decision="dismissed"), sc("c", 3)]), NOW)
    assert len(out) == 2 and "a" in out[0] and "c" in out[1]                              # 이미 처리한 지역(b)은 알리지 않음
    assert n.scan(state(scores=[sc("a", 3), sc("c", 3)]), NOW) == []                      # 같은 단계 유지는 다시 알리지 않음
    assert len(n.scan(state(scores=[sc("a", 2), sc("c", 3)]), NOW)) == 0                  # 내려가도 알리지 않음
    assert len(n.scan(state(scores=[sc("a", 3), sc("c", 3)]), NOW)) == 1                  # 내려갔다 다시 오르면 새로 알림


def test_incident_only_new_open_severe():
    n = mk()
    n.scan(state(), NOW)
    out = n.scan(state(incidents=[inc(1, 4), inc(2, 3), inc(3, 5, status="확인중")]), NOW)
    assert len(out) == 1 and "사건" in out[0]
    assert n.scan(state(incidents=[inc(1, 4), inc(2, 3), inc(3, 5, "확인중")]), NOW) == []


def test_quake_typhoon_wildfire():
    n = mk()
    n.scan(state(), NOW)
    hz = {"quakes": [{"key": "q1", "at": NOW - 60000, "mag": 3.4, "loc": "경북 경주시", "foreign": False},
                     {"key": "q2", "at": NOW - 60000, "mag": 2.0, "loc": "작은", "foreign": False},
                     {"key": "q3", "at": NOW - 60000, "mag": 6.0, "loc": "일본", "foreign": True},
                     {"key": "q4", "at": NOW - 7200000, "mag": 3.5, "loc": "옛날", "foreign": False}],
          "typhoons": [{"no": 5, "name": "가나", "loc": "제주 남쪽"}],
          "wildfire": {"sms": [{"at": NOW - 600000, "regions": "경남 밀양시", "text": "산불 대피"}],
                       "news": [{"title": "[속보] 밀양 산불 확산 중", "at": NOW - 60000, "source": "연합"}, {"title": "밀양 산불 진화 중", "at": NOW - 60000}]}}
    out = n.scan(state(hazards=hz), NOW)
    kinds = [m.split("]")[0] for m in out]
    assert kinds == ["▲ [지진", "🌀 [태풍", "🔥 [산불 재난문자", "📰 [산불 속보 기사"], kinds   # 작은·외국·오래된 지진과 속보 아닌 기사는 제외


def test_collector_stall_and_recovery():
    n = mk(collector_stall_sec=300)
    n.scan(state(collector={"mode": "http", "last_success": NOW - 1000}), NOW)
    out = n.scan(state(collector={"mode": "http", "last_success": NOW - 400000, "last_error": "HTTP 401"}), NOW)
    assert len(out) == 1 and "수집 중단" in out[0] and "HTTP 401" in out[0]
    assert n.scan(state(collector={"mode": "http", "last_success": NOW - 500000}), NOW) == []     # 계속 멈춰 있어도 한 번만
    out = n.scan(state(collector={"mode": "http", "last_success": NOW - 1000}), NOW)
    assert len(out) == 1 and "복구" in out[0]
    assert n.scan(state(collector={"mode": "mock", "last_success": NOW - 9999999}), NOW) == []   # 가상 제보는 감시 안 함


def test_pack_limits_burst():
    n = mk(max_per_scan=2)
    out = n.pack(["a", "b", "c", "d"])
    assert out[:2] == ["a", "b"] and len(out) == 3 and "2건" in out[2]
    assert n.pack(["a"]) == ["a"]


def test_sending_is_blocked_even_if_enabled():
    n = mk()
    assert n.enabled is False                                    # 설정에서 켜도 켜지지 않는다
    try:
        n.send("x")
        assert False
    except NotImplementedError:
        pass


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
