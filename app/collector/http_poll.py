"""1순위 수집기: 제보톡 페이지가 내부적으로 부르는 데이터 요청(JSON)을 주기적으로 직접 호출한다."""
import asyncio
import json
import logging
import time
import urllib.parse
import urllib.request

from .mapping import dig, to_report

log = logging.getLogger("collector.http")


class HttpPollCollector:
    def __init__(self, cfg, on_report, status, fast_mode):
        self.cfg = cfg["collector"]
        self.h = self.cfg["http"]
        self.on_report = on_report
        self.status = status
        self.fast_mode = fast_mode
        self.seen: set[str] = set()  # 이번 실행에서 본 ID (DB의 UNIQUE 제약이 최종 중복 방지)
        self.gap_at = None  # 이어 받기를 끝까지 했는데도 모두 새 글이었던 때 (그보다 앞 제보가 빠졌을 수 있음)
        if not self.h.get("url"):
            raise ValueError("collector.http.url 이 비어 있습니다. README 1단계로 요청 주소를 확인해 넣으세요.")

    def _fetch(self, params: dict) -> dict:
        url = self.h["url"]
        method = self.h.get("method", "GET").upper()
        data = None
        if method == "GET":
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        else:
            data = json.dumps(params).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Accept": "application/json", **({"Content-Type": "application/json"} if data else {}),
            **self.h.get("headers", {})})
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8").strip()
        if text and text[0] not in "{[":  # JSONP: callback({...}); → {...}
            text = text[text.index("(") + 1:text.rindex(")")]
        return json.loads(text)

    def _next_params(self, params: dict, body) -> dict | None:
        """이어 받기: 앞 응답의 '다음(더 예전 글)' 표시로 다음 쪽을 부를 파라미터. 설정(http.more)이 없거나 표시가 없으면 None.
        제보톡(네이버 댓글 목록)은 page 번호를 바꿔도 같은 100건을 주고, result.morePage.next 를 moreParam.next 로 넘겨야 다음 100건을 준다."""
        m = self.h.get("more") or {}
        cur = dig(body, m["next_path"]) if m.get("next_path") else None
        if not cur:
            return None
        p = {k: v for k, v in params.items() if k not in (m.get("drop") or [])}
        for k, v in (m.get("params") or {}).items():
            p[k] = cur if v == "{next}" else v
        return p

    async def poll_once(self):
        regions = self.h.get("regions") or [None]
        max_more = int((self.h.get("more") or {}).get("max_pages", 0) or 0)
        new, warn = 0, []
        for entry in regions:
            # regions 원소: "코드" 또는 {"code": "...", "name": "서울특별시 강남구"}
            code, label = (entry.get("code"), entry.get("name", "")) if isinstance(entry, dict) else (entry, "")
            params = dict(self.h.get("params") or {})
            if code is not None and self.h.get("region_param"):
                params[self.h["region_param"]] = code
            # 첫 쪽(최신 100건)이 모두 처음 보는 글이면, 그 사이 더 많이 올라와 못 받은 글이 있을 수 있다
            # (제보가 한꺼번에 몰릴 때·서버가 꺼졌다 켜졌을 때) → 이미 받은 글에 닿을 때까지 더 예전 쪽을 이어 받는다 (최대 max_pages 쪽)
            for k in range(max_more + 1):
                body = await asyncio.to_thread(self._fetch, params)
                items = dig(body, self.h.get("list_path", ""))
                if not isinstance(items, list):
                    raise ValueError(f"응답에서 list_path='{self.h.get('list_path')}' 위치에 배열이 없습니다. tools/inspect_sample.py 로 확인하세요.")
                missing = known = 0
                for item in items:
                    rep = to_report(item, self.h.get("fields", {}))
                    if not rep:
                        missing += 1
                        continue
                    if rep["source_id"] in self.seen:
                        known += 1
                        continue
                    if not rep["region_raw"]:
                        rep["region_raw"] = label  # 응답에 지역이 없으면 요청한 지역 이름을 쓴다
                    self.seen.add(rep["source_id"])
                    if await self.on_report(rep, origin="collector"):
                        new += 1
                    else:
                        known += 1  # 이미 저장된 글 (서버를 다시 켠 뒤 첫 수집)
                # 응답 형식이 바뀌었는지 감시: 필수 필드 누락이 5%를 넘으면 경고
                if items and missing / len(items) > 0.05:
                    warn.append(f"필수 필드 누락 {missing}/{len(items)}건: 응답 형식이 바뀌었을 수 있습니다")
                if known or not items or len(items) - missing <= 0:
                    break  # 이미 받은 글에 닿음 → 빈틈 없음
                if k == max_more:
                    if max_more:  # 끝까지 이어 받았는데도 모두 새 글 → 그보다 앞은 빠졌을 수 있음
                        self.gap_at = time.time() * 1000
                        log.warning("제보가 몰려 앞 %d쪽까지 이어 받았지만 더 앞 제보는 빠졌을 수 있음", max_more)
                    break
                nxt = self._next_params(params, body)
                if not nxt:
                    break
                params = nxt
                self.status["more_pages"] = self.status.get("more_pages", 0) + 1   # 이어 받은 쪽 수 (서버 켠 뒤 누적)
                self.status["last_more_at"] = time.time() * 1000
                log.info("첫 쪽이 모두 새 글 → 더 예전 쪽 이어 받기 (%d쪽째)", k + 2)
        gap_at = self.gap_at
        if gap_at and time.time() * 1000 - gap_at < 30 * 60000:   # 빠졌을 수 있다는 경고는 30분 동안 보여 준다
            warn.append(f"{time.strftime('%H:%M', time.localtime(gap_at / 1000))} 제보가 몰려 앞 {max_more}쪽까지 이어 받음, 그보다 앞 제보는 빠졌을 수 있음")
        self.status["warning"] = " · ".join(warn) or None
        return new

    async def run(self):
        self.status.update(mode="http", running=True)
        while True:
            try:
                n = await self.poll_once()
                self.status.update(last_success=time.time() * 1000, last_error=None, last_new=n)
            except Exception as e:  # 네트워크·형식 오류는 기록하고 계속
                log.warning("수집 실패: %s", e)
                self.status.update(last_error=f"{type(e).__name__}: {e}", last_error_at=time.time() * 1000)
            await asyncio.sleep(self.cfg["fast_interval_sec"] if self.fast_mode() else self.cfg["interval_sec"])
