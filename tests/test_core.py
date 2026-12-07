"""핵심 로직 시험: python -m pytest tests  (pytest 없으면 python tests/test_core.py)"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import regions  # noqa: E402
from app.analyzer import rules  # noqa: E402
from app.analyzer.prompt import normalize, parse_json  # noqa: E402
from app.collector.mapping import dig, parse_time, to_report  # noqa: E402
from app.scoring import score_regions  # noqa: E402

SC = {"window_min": 90, "half_life_min": 30, "spike_window_min": 30,
      "thresholds": {"관심": 1.4, "주의": 2.4, "경계": 3.2, "심각": 4.0}, "dismiss_rearm": 0.6}


def test_regions():
    assert regions.resolve("서울특별시 강남구")["name"] == "서울 강남구"
    assert regions.resolve("경기도 고양시 덕양구")["name"] == "경기 고양시"
    assert regions.resolve("강원특별자치도 강릉시")["name"] == "강원 강릉시"
    assert regions.resolve("세종특별자치시")["name"] == "세종"
    assert regions.resolve("부산 사하구")["lat"] is not None
    # 통합 시도: 구는 광주, 시·군은 전남으로 풀리고 울산·대전의 같은 이름 구로 새지 않는다
    for raw, name in [("전남광주통합특별시 북구", "광주 북구"), ("전남광주통합특별시 남구", "광주 남구"),
                      ("전남광주통합특별시 서구", "광주 서구"), ("전남광주통합특별시 순천시", "전남 순천시")]:
        assert regions.resolve(raw)["name"] == name, raw
    # 개편으로 바뀐 이름
    for raw, name in [("인천광역시 미추홀구", "인천 미추홀구"), ("인천광역시 서해구", "인천 서해구")]:
        r = regions.resolve(raw)
        assert r["name"] == name and r["lat"] is not None, raw
    # 시도를 모르는 모호한 이름은 추측하지 않는다
    assert regions.resolve("북구")["lat"] is None


def test_mapping():
    body = json.loads((Path(__file__).parent / "sample_response.json").read_text(encoding="utf-8"))
    items = dig(body, "result.items")
    rep = to_report(items[2], {"id": "talkId", "text": "contents", "posted_at": "regDate", "region": "areaName",
                               "media": "images", "media_url": "url", "media_type": "type"})
    assert rep["source_id"] == "t-1003" and rep["media"][0]["kind"] == "video"
    assert parse_time("1700000000") == 1700000000000
    assert abs(parse_time("5분 전") - (time.time() * 1000 - 300000)) < 2000


def test_rules_and_parse():
    assert rules.analyze({"text": "무릎까지 잠겼어요"})["severity"] == 4
    assert rules.analyze({"text": "오늘 날씨 좋네요"})["relevant"] is False
    a = normalize(parse_json('설명 ```json\n{"disaster_type":"침수","severity":"4","confidence":0.8}\n```'))
    assert a["severity"] == 4 and a["relevant"] is True


def _rep(i, region, prov, sev, mins, dtype="침수", media=None, msev=0):
    return {"id": i, "region": region, "province": prov, "lat": 37.5, "lon": 127.0, "status": "done",
            "posted_at": time.time() * 1000 - mins * 60000, "media": media or [],
            "analysis": normalize({"disaster_type": dtype, "severity": sev, "confidence": 0.8, "media_severity": msev})}


def test_scoring_gate():
    # 텍스트 1건만으로는 심각도 5여도 '주의'까지만
    one = score_regions([_rep(1, "서울 강남구", "서울특별시", 5, 1)], {}, SC, {})
    assert one[0]["level"] <= 2 and one[0]["gate"]
    # 여러 건 + 특보 일치면 경계 이상
    many = [_rep(i, "서울 강남구", "서울특별시", 4, i * 3) for i in range(1, 7)]
    off = {"서울특별시": {"name": "호우경보", "types": ["호우", "침수", "하천범람"], "weight": 0.7}}
    s = score_regions(many, off, SC, {})[0]
    assert s["level"] >= 3, s
    # 오탐 처리 후 점수가 그대로면 판정 유지
    dec = {"서울 강남구": {"decision": "dismissed", "score": s["score"], "at": 0}}
    assert score_regions(many, off, SC, dec)[0]["decision"]["decision"] == "dismissed"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
