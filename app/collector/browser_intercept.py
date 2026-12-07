"""2순위 수집기: 데이터 요청에 토큰·서명이 필요해 직접 호출이 막힐 때 사용.
Playwright로 제보톡 페이지를 열어 두고, 페이지가 받는 데이터 응답을 가로채 같은 매핑으로 변환한다.

설치: pip install playwright && playwright install chromium
"""
import asyncio
import logging
import time

from .mapping import dig, to_report

log = logging.getLogger("collector.browser")


class BrowserCollector:
    def __init__(self, cfg, on_report, status, fast_mode):
        self.cfg = cfg["collector"]
        self.b = self.cfg["browser"]
        self.h = self.cfg["http"]          # list_path / fields 는 http 설정을 함께 쓴다
        self.on_report = on_report
        self.status = status
        self.fast_mode = fast_mode
        self.seen: set[str] = set()
        if not self.b.get("page_url") or not self.b.get("response_url_contains"):
            raise ValueError("collector.browser.page_url 과 response_url_contains 를 채우세요.")

    async def _handle(self, response):
        if self.b["response_url_contains"] not in response.url:
            return
        try:
            body = await response.json()
        except Exception:
            return
        items = dig(body, self.h.get("list_path", ""))
        if not isinstance(items, list):
            self.status["warning"] = "가로챈 응답에서 제보 배열을 찾지 못했습니다 (list_path 확인)"
            return
        new = 0
        for item in items:
            rep = to_report(item, self.h.get("fields", {}))
            if rep and rep["source_id"] not in self.seen:
                self.seen.add(rep["source_id"])
                if await self.on_report(rep, origin="collector"):
                    new += 1
        self.status.update(last_success=time.time() * 1000, last_error=None, last_new=new)

    async def run(self):
        from playwright.async_api import async_playwright  # 선택 의존성
        self.status.update(mode="browser", running=True)
        while True:
            try:
                async with async_playwright() as p:
                    browser = await p.chromium.launch(headless=True)
                    page = await browser.new_page(locale="ko-KR")
                    page.on("response", lambda r: asyncio.ensure_future(self._handle(r)))
                    await page.goto(self.b["page_url"], wait_until="networkidle")
                    while True:  # 주기적으로 새로고침해 새 제보 요청을 일으킨다
                        wait = self.cfg["fast_interval_sec"] if self.fast_mode() else self.b.get("reload_sec", 60)
                        await asyncio.sleep(wait)
                        await page.reload(wait_until="networkidle")
            except Exception as e:
                log.warning("브라우저 수집 실패, 30초 뒤 재시작: %s", e)
                self.status.update(last_error=f"{type(e).__name__}: {e}", last_error_at=time.time() * 1000)
                await asyncio.sleep(30)
