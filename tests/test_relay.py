"""옮겨 적은 제보(공식 안내·재난문자·뉴스 전달) 시험: 단계의 '서로 다른 제보자 수'에서 빠지고, 표시는 남는다.
    python tests/test_relay.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import relay  # noqa: E402
from app.analyzer.prompt import normalize  # noqa: E402
from app.levels import evaluate_region  # noqa: E402

NOTICE = "현재 도로결빙으로 두촌면 역내리 두촌교 10중 추돌 교통사고 발생. 인제방향 도로 통제 중이오니 통행 시 참고하여 주시기 바랍니다. [홍천군]"


def test_looks_relayed_is_conservative():
    assert relay.looks_relayed(NOTICE)                                                   # 기관 표시
    assert relay.looks_relayed("오늘 15:14 서울양양선 인제터널 차량화재로 전면차단 중이오니 국도우회 바랍니다. [한국도로공사]")
    assert relay.looks_relayed("[속보] 강릉 시내 침수 잇따라")
    assert relay.looks_relayed("긴급재난문자 호우경보 발효 중이니 하천 접근을 자제하시기 바랍니다")
    assert not relay.looks_relayed("재난문자 왔는데 우리 동네 벌써 물 찼어요")                # 자기가 본 현장 (안내문 말투 없음)
    assert not relay.looks_relayed("우리 집 앞 도로가 잠겼어요 [사진]")
    assert not relay.looks_relayed("")


def test_ai_flag_and_mark():
    assert normalize({"relevant": True, "disaster_type": "호우", "severity": 3, "confidence": 0.8, "relayed": True, "summary": "s"})["relayed"] is True
    assert normalize({"relevant": True, "disaster_type": "호우", "severity": 3, "confidence": 0.8, "summary": "s"})["relayed"] is False
    a = {"relevant": True, "flags": []}
    assert relay.mark(a, NOTICE) and a["relayed"] and relay.FLAG in a["flags"] and relay.is_relayed(a)
    b = {"relevant": True, "flags": []}
    assert not relay.mark(b, "우리 동네 물 찼어요") and not relay.is_relayed(b)


def _rep(i, author, relayed, now):
    a = {"relevant": True, "disaster_type": "호우", "severity": 3, "confidence": 0.8, "flags": [], "relayed": relayed, "media_severity": 0}
    return {"id": i, "status": "done", "analysis": a, "posted_at": now - 5 * 60000, "author": author, "media": [], "text": "x"}


def test_copied_notices_do_not_raise_level():
    now = time.time() * 1000
    ten = [_rep(i, f"a{i}", True, now) for i in range(10)]                                # 10명이 같은 안내문을 옮김
    r = evaluate_region("강원 강릉시", "강원도", ten, {}, now)
    assert r["level"] == 0 and "옮겨 적은" in r["reason"] and r["relayed"] == 10
    assert all(u.get("relay") for u in r["used"].values())                                 # 피드에 '단계 계산에서 뺌'으로 표시
    mix = ten + [_rep(100, "witness1", False, now), _rep(101, "witness2", False, now)]   # 직접 본 사람 2명
    r2 = evaluate_region("강원 강릉시", "강원도", mix, {}, now)
    assert r2["counts"].get(3) == 2 and r2.get("relayed") == 10                            # 제보자 수는 직접 본 2명만


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
