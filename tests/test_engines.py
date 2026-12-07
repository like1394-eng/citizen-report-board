"""외부 AI(Claude) 실행기 시험: 실제 호출 없이 요청 형식과 응답 처리를 확인한다.
    python tests/test_engines.py
"""
import asyncio
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.analyzer import engines  # noqa: E402
from app.analyzer.engines import EngineError, ExternalEngine  # noqa: E402

CFG = {"base_url": "https://api.anthropic.com/v1/messages", "model": "claude-sonnet-5-5", "effort": "low", "max_tokens": 2048,
       "api_key_env": "TEST_KEY_NOT_REAL", "timeout_sec": 5}
OK_JSON = {"relevant": True, "disaster_type": "침수", "severity": 4, "media_severity": 3, "confidence": 0.8,
           "place": "", "summary": "도로 침수", "evidence": ["무릎 높이"], "flags": [], "action": "현장 확인"}


def make(monkeypatch_env=True):
    import os
    os.environ["TEST_KEY_NOT_REAL"] = "sk-ant-test-not-real"
    return ExternalEngine(dict(CFG))


def fake_response(text=None, stop="end_turn", usage=None, blocks=None):
    return {"content": blocks if blocks is not None else [{"type": "text", "text": text}], "stop_reason": stop,
            "usage": usage or {"input_tokens": 900, "output_tokens": 120}}


def test_request_shape():
    e = make()
    body = e.request_body("프롬프트", [(b"\xff\xd8\xff-img", "image/jpeg")])
    assert body["model"] == "claude-sonnet-5-5" and body["max_tokens"] == 2048
    assert body["output_config"] == {"effort": "low"}
    assert "temperature" not in body and "thinking" not in body and "tool_choice" not in body   # 이 모델이 거부하는 값 없음
    parts = body["messages"][0]["content"]
    assert parts[0]["type"] == "image" and parts[0]["source"]["media_type"] == "image/jpeg" and parts[-1]["type"] == "text"
    no_effort = ExternalEngine({**CFG, "effort": ""})
    assert "output_config" not in no_effort.request_body("p", [])


def test_success_parses_and_counts_tokens():
    e = make()
    sent = {}
    def fake_post(url, headers, body, timeout):
        sent.update(url=url, headers=headers)
        return fake_response("```json\n" + json.dumps(OK_JSON, ensure_ascii=False) + "\n```", usage={"input_tokens": 1000, "output_tokens": 150, "cache_read_input_tokens": 200})
    with mock.patch.object(engines, "_post", fake_post):
        r = asyncio.run(e.analyze("p", []))
        asyncio.run(e.analyze("p", []))
    assert r["severity"] == 4 and r["disaster_type"] == "침수"
    assert e.usage == {"calls": 2, "input": 2400, "output": 300}
    assert sent["headers"]["x-api-key"] == "sk-ant-test-not-real" and sent["headers"]["anthropic-version"] == "2023-06-01"


def test_refusal_and_empty_raise_engine_error():
    e = make()
    for resp, word in [(fake_response("", stop="refusal"), "거절"), (fake_response(blocks=[{"type": "thinking", "thinking": ""}], stop="max_tokens"), "빈 응답")]:
        with mock.patch.object(engines, "_post", lambda *a, resp=resp: resp):
            try:
                asyncio.run(e.analyze("p", []))
                assert False, "예외가 나야 함"
            except EngineError as err:
                assert word in str(err)


def test_type_none_is_not_a_disaster():
    from app.analyzer.prompt import normalize
    n = normalize({"relevant": True, "disaster_type": "없음", "severity": 1, "confidence": 0.85})
    assert n["relevant"] is False and n["severity"] == 0
    ok = normalize({"relevant": True, "disaster_type": "침수", "severity": 4, "confidence": 0.7})
    assert ok["relevant"] is True and ok["severity"] == 4


def test_fallback_to_rules_when_external_fails():
    """AI가 실패해도 상황판이 멈추지 않고 규칙 판독으로 넘어간다."""
    from app.analyzer import Analyzer
    cfg = {"analyzer": {"mode": "external", "external": dict(CFG), "local": {"base_url": "", "model": ""}}}
    import os
    os.environ["TEST_KEY_NOT_REAL"] = "sk-ant-test-not-real"
    a = Analyzer(cfg)
    def boom(*args, **kw):
        raise EngineError("HTTP 429: rate limited")
    rep = {"text": "지금 도로가 무릎까지 잠겼어요", "region": "경기 고양시", "posted_at": 1_000_000_000_000, "media": []}
    with mock.patch.object(engines, "_post", boom):
        result, engine, note = asyncio.run(a.analyze(rep, [], ""))
    assert engine == "rules" and result["severity"] >= 4 and "외부 API 실패" in (note or "")
    assert a.stats["last_error"] and a.stats["last_error_at"]       # 상황판이 '최근 AI 오류'를 보여 주는 데 쓰는 값


def test_cooldown_after_error_then_recovery():
    """오류 직후에는 호출을 쉬어서 제보마다 헛된 호출을 하지 않고, 쉬는 시간이 지나면 다시 AI를 쓴다."""
    import os
    from app.analyzer import Analyzer
    os.environ["TEST_KEY_NOT_REAL"] = "sk-ant-test-not-real"
    cfg = {"analyzer": {"mode": "external", "cooldown_sec": 60, "external": dict(CFG), "local": {"base_url": "", "model": ""}}}
    a = Analyzer(cfg)
    calls = []
    def flaky(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise EngineError("HTTP 400: Your credit balance is too low")
        return fake_response(json.dumps(OK_JSON, ensure_ascii=False))
    rep = {"text": "지금 도로가 무릎까지 잠겼어요", "region": "경기 고양시", "posted_at": 1_000_000_000_000, "media": []}
    with mock.patch.object(engines, "_post", flaky):
        _, e1, _ = asyncio.run(a.analyze(rep, [], ""))            # 오류 → 규칙
        _, e2, n2 = asyncio.run(a.analyze(rep, [], ""))           # 쉬는 중 → 호출 안 함, 규칙
        assert e1 == "rules" and e2 == "rules" and len(calls) == 1 and "잠시 쉬는 중" in n2
        a._skip_until["external"] = 0                             # 쉬는 시간이 지났다고 가정
        _, e3, _ = asyncio.run(a.analyze(rep, [], ""))
    assert e3 == "external" and len(calls) == 2


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
