"""AI 판독 실행기 두 가지.

- ExternalEngine: Claude Messages API (외부 API 모드)
- LocalEngine   : OpenAI 호환 채팅 API를 내는 내부 추론 서버 (vLLM, TGI, Ollama 등 / 내부 설치 모드)

둘 다 analyze(prompt, images) -> dict(정규화 전) 를 제공한다. images = [(bytes, media_type)]
"""
import asyncio
import base64
import json
import os
import urllib.error
import urllib.request

from .prompt import parse_json


class EngineError(Exception):
    pass


def _post(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise EngineError(f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'ignore')}") from e
    except Exception as e:
        raise EngineError(f"{type(e).__name__}: {e}") from e


class ExternalEngine:
    name = "external"

    def __init__(self, c: dict):
        self.c = c
        self.key = os.environ.get(c.get("api_key_env", "ANTHROPIC_API_KEY"), "")
        self.usage = {"calls": 0, "input": 0, "output": 0}   # 누적 사용 토큰 (비용 확인용)

    def available(self) -> bool:
        return bool(self.key)

    def request_body(self, prompt: str, images: list[tuple[bytes, str]]) -> dict:
        content = [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": base64.b64encode(b).decode()}}
                   for b, mt in images]
        content.append({"type": "text", "text": prompt})
        # 이 모델은 따로 지정하지 않으면 답하기 전에 길게 '생각'하고 그 토큰도 출력으로 계산된다.
        # 판독은 짧은 분류 작업이라 생각 깊이(effort)를 낮추고, 생각 때문에 답이 잘리지 않게 넉넉한 한도를 둔다.
        body = {"model": self.c["model"], "max_tokens": int(self.c.get("max_tokens", 2048)),
                "messages": [{"role": "user", "content": content}]}
        if self.c.get("effort"):
            body["output_config"] = {"effort": self.c["effort"]}
        return body

    async def analyze(self, prompt: str, images: list[tuple[bytes, str]]) -> dict:
        body = self.request_body(prompt, images)
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        res = await asyncio.to_thread(_post, self.c["base_url"], headers, body, self.c.get("timeout_sec", 60))
        u = res.get("usage") or {}
        self.usage["calls"] += 1
        self.usage["input"] += int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
        self.usage["output"] += int(u.get("output_tokens") or 0)
        if res.get("stop_reason") == "refusal":
            raise EngineError("모델이 이 요청을 거절함")
        text = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")
        if not text:
            raise EngineError(f"빈 응답 (stop_reason={res.get('stop_reason')})")
        return parse_json(text)


class LocalEngine:
    name = "local"

    def __init__(self, c: dict):
        self.c = c
        self.key = os.environ.get(c.get("api_key_env") or "", "")

    def available(self) -> bool:
        return bool(self.c.get("base_url"))

    async def analyze(self, prompt: str, images: list[tuple[bytes, str]]) -> dict:
        content = [{"type": "image_url", "image_url": {"url": f"data:{mt};base64,{base64.b64encode(b).decode()}"}}
                   for b, mt in images]
        content.append({"type": "text", "text": prompt})
        body = {"model": self.c["model"], "max_tokens": 1024, "temperature": 0,
                "messages": [{"role": "user", "content": content}]}
        headers = {"authorization": f"Bearer {self.key}"} if self.key else {}
        res = await asyncio.to_thread(_post, self.c["base_url"], headers, body, self.c.get("timeout_sec", 90))
        try:
            text = res["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as e:
            raise EngineError("응답 형식 오류") from e
        if isinstance(text, list):  # 일부 서버는 content 를 블록 배열로 준다
            text = "".join(x.get("text", "") for x in text)
        return parse_json(text)
