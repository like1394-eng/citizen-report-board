"""판독 라우터: 설정된 모드에 따라 실행기를 고르고, 실패하면 external → local → rules 순으로 넘어간다."""
import logging
import time

from . import rules
from .engines import EngineError, ExternalEngine, LocalEngine
from .prompt import build_prompt, normalize

log = logging.getLogger("analyzer")

ORDER = {
    "external": ["external", "local", "rules"],
    "local": ["local", "rules"],
    "hybrid": ["external", "local", "rules"],
    "rules": ["rules"],
}


class Analyzer:
    def __init__(self, cfg: dict):
        self.cfg = cfg["analyzer"]
        self.engines = {"external": ExternalEngine(self.cfg["external"]), "local": LocalEngine(self.cfg["local"])}
        self.mode = self.cfg.get("mode", "rules")
        self.stats = {"external": 0, "local": 0, "rules": 0, "errors": 0, "last_error": None, "last_error_at": None}
        self._skip_until: dict[str, float] = {}   # 실행기별 '이 시각까지 호출 쉬기'

    def set_mode(self, mode: str):
        if mode not in ORDER:
            raise ValueError(f"알 수 없는 모드: {mode}")
        self.mode = mode

    def describe(self) -> dict:
        return {"mode": self.mode, "chain": ORDER[self.mode],
                "external_ready": self.engines["external"].available(),
                "local_configured": self.engines["local"].available(),
                "tokens": self.engines["external"].usage, **self.stats}

    async def analyze(self, report: dict, images, media_desc: str) -> tuple[dict, str, str | None]:
        """(판독 결과, 사용한 실행기 이름, 메모) 를 돌려준다."""
        notes = []
        prompt = build_prompt(report, media_desc)
        for name in ORDER[self.mode]:
            if name == "rules":
                if images:
                    notes.append("사진·영상은 판독하지 못함")
                result = rules.analyze(report)
                self.stats["rules"] += 1
                return normalize(result), "rules", " / ".join(notes) or None
            eng = self.engines[name]
            if not eng.available():
                notes.append({"external": "외부 API 키 없음", "local": "내부 모델 주소 없음"}[name])
                continue
            # hybrid: 1단 필터(규칙)로 명백한 잡담은 정밀 판독을 건너뛴다
            if self.mode == "hybrid" and not images:
                first = rules.analyze(report)
                # 재난 단어가 있었는데 문장 성격(과거·질문 등) 때문에 뺀 글은 AI가 한 번 더 본다
                if not first["relevant"] and not first.get("needs_ai"):
                    self.stats["rules"] += 1
                    return normalize(first), "rules", "1단 필터에서 무관 판정"
                # 추위·바람을 말한 일상 언급은 규칙이 약한 신호(심각도 1)로 정해 둔다 (AI 호출 불필요, 특보 지역에서만 점수 반영)
                if "체감언급" in first.get("flags", []):
                    self.stats["rules"] += 1
                    return normalize(first), "rules", "추위·바람 체감 언급 (약한 신호)"
            # 직전에 연결·인증·충전금 오류가 났다면 잠시 호출을 쉰다 (제보마다 헛되이 호출하고 오류 기록이 쌓이는 것을 막음)
            if time.time() < self._skip_until.get(name, 0):
                notes.append({"external": "외부 API 오류 직후라 잠시 쉬는 중", "local": "내부 모델 오류 직후라 잠시 쉬는 중"}[name])
                continue
            for attempt in range(2):  # 형식 오류면 1회 재시도
                try:
                    result = normalize(await eng.analyze(prompt, images))
                    self.stats[name] += 1
                    return result, name, " / ".join(notes) or None
                except (EngineError, ValueError, KeyError) as e:
                    self.stats["errors"] += 1
                    self.stats["last_error"] = f"{name}: {e}"
                    self.stats["last_error_at"] = time.time() * 1000
                    log.warning("%s 판독 실패(%d): %s", name, attempt + 1, e)
                    if isinstance(e, EngineError):
                        self._skip_until[name] = time.time() + float(self.cfg.get("cooldown_sec", 60))
                        break  # 연결·인증 오류는 재시도하지 않고 다음 실행기로
            notes.append({"external": "외부 API 실패", "local": "내부 모델 실패"}[name])
        return normalize(rules.analyze(report)), "rules", " / ".join(notes)
