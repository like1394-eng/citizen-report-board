"""이어 받기(http.more): 첫 쪽이 모두 처음 보는 글이면 더 예전 쪽을 이미 받은 글에 닿을 때까지 더 받는다."""
import asyncio

from app.collector.http_poll import HttpPollCollector

MORE = {"max_pages": 3, "next_path": "result.morePage.next",
        "params": {"pageType": "more", "moreParam.direction": "next", "moreParam.next": "{next}"}, "drop": ["initialize"]}


def make(feed, stored, more=MORE, page_size=3):
    """feed: 최신 글부터 번호 목록. stored: 이미 DB에 있는 번호. 쪽마다 page_size 건, '다음' 표시는 그 쪽 마지막 위치."""
    cfg = {"collector": {"interval_sec": 60, "fast_interval_sec": 15, "http": {
        "url": "https://example.invalid/list", "params": {"page": 1, "pageSize": page_size, "initialize": "true"},
        "list_path": "result.commentList", "fields": {"id": "no", "text": "t", "posted_at": "at", "region": "r"},
        **({"more": more} if more else {})}}}
    calls, saved = [], []

    async def on_report(rep, origin="collector"):
        if rep["source_id"] in stored:
            return None  # DB UNIQUE → 이미 수집한 제보
        stored.add(rep["source_id"])
        saved.append(rep["source_id"])
        return len(saved)

    c = HttpPollCollector(cfg, on_report, {}, lambda: False)

    def fetch(params):
        calls.append(dict(params))
        start = int(params.get("moreParam.next", 0))
        page = feed[start:start + page_size]
        return {"result": {"commentList": [{"no": n, "t": f"글 {n}", "at": 1_800_000_000_000 - n * 1000, "r": "서울특별시 종로구"}
                                           for n in page],
                           "morePage": {"next": str(start + page_size) if start + page_size < len(feed) else None}}}

    c._fetch = fetch
    return c, calls, saved


def run(c):
    return asyncio.run(c.poll_once())


def test_first_page_has_known_item_no_more_fetch():
    c, calls, saved = make(list(range(1, 20)), {"3"})
    assert run(c) == 2 and saved == ["1", "2"]
    assert len(calls) == 1


def test_all_new_first_page_catches_up_until_known():
    # 1~7 이 그사이 새로 올라옴, 8 부터는 이미 받음 → 2쪽째(4~6), 3쪽째(7~9)까지 받고 멈춤
    c, calls, saved = make(list(range(1, 30)), {str(n) for n in range(8, 30)})
    assert run(c) == 7 and saved == [str(n) for n in range(1, 8)]
    assert len(calls) == 3
    assert calls[1]["moreParam.next"] == "3" and calls[1]["pageType"] == "more" and "initialize" not in calls[1]
    assert calls[2]["moreParam.next"] == "6"
    assert c.status["more_pages"] == 2 and not c.status["warning"]


def test_gap_warning_when_still_all_new_after_max_pages():
    c, calls, saved = make(list(range(1, 50)), {"40"})
    run(c)
    assert len(calls) == 1 + MORE["max_pages"] and len(saved) == 12
    assert "빠졌을 수 있음" in c.status["warning"]


def test_without_more_config_single_request():
    c, calls, saved = make(list(range(1, 30)), set(), more=None)
    assert run(c) == 3 and len(calls) == 1


def test_no_next_marker_stops():
    c, calls, saved = make([1, 2, 3, 4], set())   # 둘째 쪽(4)에서 '다음' 표시 없음
    run(c)
    assert saved == ["1", "2", "3", "4"] and len(calls) == 2


def test_second_poll_after_catch_up_is_single_request():
    feed = list(range(1, 30))
    c, calls, saved = make(feed, {str(n) for n in range(8, 30)})
    run(c)
    calls.clear()
    assert run(c) == 0 and len(calls) == 1   # 이번 실행에서 본 글(seen)에 바로 닿음
