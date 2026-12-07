"""추위·바람 체감 언급: 한파·강풍 특보가 내린 지역에서만, 여러 명이 모일 때 '관심'까지 오르는지."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.analyzer import rules  # noqa: E402
from app.scoring import score_regions  # noqa: E402

NOW = time.time() * 1000
SC = {"window_min": 90, "half_life_min": 30, "spike_window_min": 30, "dismiss_rearm": 0.6,
      "thresholds": {"관심": 1.4, "주의": 2.4, "경계": 3.2, "심각": 4.0}}
COLD = {"name": "한파주의보", "types": ["한파"], "weight": 0.4}
WIND = {"name": "강풍주의보", "types": ["강풍"], "weight": 0.3}


def rep(i, text, region="경기 파주시", ago=3):
    return {"id": i, "region": region, "province": "경기도", "lat": 37.8, "lon": 126.8, "status": "done", "posted_at": NOW - ago * 60000,
            "author": f"u{i}", "media": [], "text": text, "analysis": rules.analyze({"text": text})}


def score(reps, official):
    out = score_regions(reps, official, SC, {}, NOW)
    return next((s for s in out if s["name"] == "경기 파주시"), None)


TEXTS = ["칼바람이예여 롱패딩꺼낼까바여", "바람때매추워요", "바람 정말 많이 불어서 추워요", "오늘 너무 춥네요", "바람막이 필수입니다 추워요"]


def test_rules_mark_weak_feel_not_questions_or_past():
    a = rules.analyze({"text": "바람때매추워요"})
    assert a["relevant"] and a["severity"] == 1 and "체감언급" in a["flags"] and a["disaster_type"] == "한파"
    assert not rules.analyze({"text": "내일 추울까요?"})["relevant"]                      # 질문
    assert not rules.analyze({"text": "어제는 추웠는데 오늘은 따뜻하네요"})["relevant"]      # 지난 일
    assert rules.analyze({"text": "추위에 얼어서 수도 동파됐어요"})["severity"] == 3        # 피해가 있으면 기존 규칙 그대로
    for chat in ("날씨 경량패딩 입어야  할까요?", "11월 말부터 패딩 꺼내 입었던 것 같네요", "오늘 패딩 꺼냈어요", "작년 겨울엔 정말 추웠어요 그때가 생각나네요"):
        assert not rules.analyze({"text": chat})["relevant"], chat                              # 옷 질문·지난 일 회상·패딩 한 단어는 체감 언급이 아니다
    assert "체감언급" in rules.analyze({"text": "롱패딩 꺼냈어요 너무 추워요"})["flags"]


def test_no_official_warning_means_no_score():
    s = score([rep(i, t) for i, t in enumerate(TEXTS)], {})
    assert s is None or s["score"] == 0 and s["level"] == 0                              # 특보가 없으면 몇 명이 말해도 점수 없음


def test_counts_only_with_matching_warning_and_needs_several_people():
    one = score([rep(1, TEXTS[0])], {"경기 파주시": COLD})
    two = score([rep(1, TEXTS[0]), rep(2, TEXTS[1])], {"경기 파주시": COLD})
    four = score([rep(i, t) for i, t in enumerate(TEXTS[:4])], {"경기 파주시": COLD})
    assert one["level"] == 0 and two["level"] == 0 and four["level"] == 1, (one["score"], two["score"], four["score"])   # 4명이 모여야 '관심'
    assert four["type"] == "한파" and four["off_name"] == "한파주의보"


def test_wind_warning_picks_wind_for_mixed_text_and_wrong_warning_ignored():
    mixed = [rep(i, "바람 많이 불어서 추워요") for i in range(4)]
    s = score(mixed, {"경기 파주시": WIND})
    assert s["type"] == "강풍" and s["score"] > 0                                         # 추위+바람 글은 지역에 내린 특보 쪽 유형으로
    s2 = score([rep(i, "오늘 너무 춥네요") for i in range(4)], {"경기 파주시": WIND})
    assert s2 is None or s2["score"] == 0                                                 # 한파 얘기인데 강풍 특보뿐이면 반영 안 함


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
