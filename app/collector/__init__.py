"""수집기. 어떤 수집 방식이든 표준 제보 dict 를 on_report 콜백으로 넘긴다.

표준 제보: {"source_id", "region_raw", "text", "posted_at"(epoch ms), "media": [{"url", "kind"}]}
"""
from .http_poll import HttpPollCollector
from .browser_intercept import BrowserCollector
from .mock import MockCollector


def make_collector(cfg: dict, on_report, status: dict, fast_mode):
    mode = cfg["collector"].get("mode", "mock")
    if mode == "http":
        return HttpPollCollector(cfg, on_report, status, fast_mode)
    if mode == "browser":
        return BrowserCollector(cfg, on_report, status, fast_mode)
    if mode == "mock":
        return MockCollector(cfg, on_report, status, fast_mode)
    return None
