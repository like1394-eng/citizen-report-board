"""가상 제보 생성기 (시연·개발용). 평시 잡담 + 한 지역에서 호우 피해가 커지는 시나리오를 반복한다."""
import asyncio
import random
import time

CHATTER = [
    ("대전광역시 서구", "여기는 비 그쳤어요 출근 조심하세요"),
    ("광주광역시 북구", "오늘 날씨 흐리네요"),
    ("대구광역시 수성구", "비 오다 그쳤다 해요"),
    ("강원도 강릉시", "바람이 세서 간판이 흔들려요"),
    ("경기도 수원시", "비 많이 오네요 우산 써도 다 젖음"),
    ("부산광역시 사하구", "감천동 축대 아래로 흙이 조금씩 흘러내려요"),
    ("서울특별시 영등포구", "도림천 수위 많이 올라왔어요 산책로 거의 잠김"),
]
SCENARIO = [
    ("경기도 고양시", "일산 쪽 비 계속 오네요"),
    ("경기도 고양시", "창릉천 물이 많이 불었어요"),
    ("경기도 고양시", "화정역 앞 도로 물 차오르는 중 발목까지 왔어요"),
    ("경기도 고양시", "창릉천 산책로 다 잠겼어요 들어가지 마세요"),
    ("경기도 고양시", "다리 밑 주차된 차들 바퀴까지 잠김"),
    ("경기도 고양시", "덕양구청 앞 사거리 물바다예요 무릎까지 차요"),
    ("경기도 고양시", "창릉천 둑 넘칠 것 같아요 주민들 대피하는 중"),
]


class MockCollector:
    def __init__(self, cfg, on_report, status, fast_mode):
        self.speed = float(cfg["collector"].get("mock_speed", 1.0)) or 1.0
        self.on_report = on_report
        self.status = status
        self.n = 0

    async def emit(self, region, text):
        self.n += 1
        await self.on_report({"source_id": f"mock-{int(time.time())}-{self.n}", "region_raw": region, "text": text,
                              "posted_at": time.time() * 1000, "media": []}, origin="mock")
        self.status.update(last_success=time.time() * 1000, last_new=1)

    async def run(self):
        self.status.update(mode="mock", running=True)
        for region, text in random.sample(CHATTER, len(CHATTER)):  # 시작 시 평시 제보 몇 건
            await self.emit(region, text)
        while True:
            for region, text in SCENARIO:
                await asyncio.sleep(random.uniform(6, 12) / self.speed)
                await self.emit(region, text)
                if random.random() < 0.4:
                    await self.emit(*random.choice(CHATTER))
            await asyncio.sleep(120 / self.speed)
