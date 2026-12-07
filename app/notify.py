"""휴대폰 알림 (사용 중지 — 보안 지침상 외부 메신저 금지).

지금은 어떤 곳으로도 전송하지 않는다. 아래의 '새로 생긴 일 찾기'(scan)만 남겨 두었고, 기관이 승인한 수단이 정해지면 send 만 구현하면 된다.
원래 구상: 화면을 보고 있지 않아도 중요한 일을 휴대폰으로 받도록, 서버가 직접 메시지를 보낸다.
알리는 일: 새 경계 이상 경보 후보 · 새 심각 사건 · 지진 통보 · 새 태풍 · 산불 재난문자/속보 기사 · 제보 수집 중단과 복구.
처음 켤 때(서버를 다시 켠 직후)는 이미 있던 일을 기준으로만 잡고 알리지 않는다 (재시작할 때마다 알림이 쏟아지지 않게).
메시지에는 지역·유형·요약만 담고, 제보 원문·작성자는 보내지 않는다.

"""
import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger("notify")
KST = timezone(timedelta(hours=9))
LEVEL_NAME = ["경보기준미만", "관심", "주의", "경계", "심각"]


def hm(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, KST).strftime("%H:%M")


class Notifier:
    def __init__(self, cfg: dict):
        self.cfg = cfg.get("notify", {}) or {}
        self.enabled = False                       # 설정에서 켜도 켜지지 않는다 (보안 지침상 금지)
        self.min_level = int(self.cfg.get("min_level", 3))
        self.min_severity = int(self.cfg.get("incident_min_severity", 4))
        self.quake_min = float(self.cfg.get("quake_min_mag", 3.0))
        self.stall_sec = int(self.cfg.get("collector_stall_sec", 300))
        self.max_per_scan = int(self.cfg.get("max_per_scan", 5))
        self.status = {"enabled": self.enabled, "ok": None, "last_success": None, "last_error": None, "nokey": False, "sent": 0}
        self._init = False
        self._levels: dict = {}
        self._inc: set = set()
        self._quakes: set = set()
        self._typh: set = set()
        self._fire_sms: set = set()
        self._fire_news: set = set()
        self._stalled = False

    # ── 보내기: 보안 지침상 외부 메신저(텔레그램 등)로는 내보내지 않는다. 승인된 수단이 정해지면 여기에 구현한다 ──
    def send(self, text: str) -> None:
        raise NotImplementedError("휴대폰 알림은 보안 지침상 사용하지 않습니다")

    # ── 새로 생긴 일 찾기 (순수 계산: 네트워크 없음) ──
    def scan(self, st: dict, now: float) -> list[str]:
        out: list[str] = []
        first = not self._init
        self._init = True

        for s in st.get("scores", []):
            prev = self._levels.get(s["name"], 0)
            self._levels[s["name"]] = s["level"]
            if not first and s["level"] >= self.min_level and s["level"] > prev and not s.get("decision"):
                out.append(f"🚨 [{LEVEL_NAME[s['level']]}] {s['name']} · {s['type']}\n같은 유형 제보자 {s.get('same', 0)}명 · 점수 {s['score']:.2f}\n상황판에서 제보 내용을 확인하세요.")

        for i in st.get("incidents", []):
            if i["key"] in self._inc:
                continue
            self._inc.add(i["key"])
            if not first and i["severity"] >= self.min_severity and not i.get("status"):
                out.append(f"🔴 [사건] {i['type']} · {i['region']}\n심각도 {i['severity']} · 제보자 {i['people']}명 · 확인 정도 {i['credibility']}" + ("\n산불로 보이는 제보입니다." if i.get("wildfire") else "") + f"\n{i['summary']}")

        hz = st.get("hazards", {})
        for q in hz.get("quakes", []):
            if q["key"] in self._quakes:
                continue
            self._quakes.add(q["key"])
            if not first and not q.get("foreign") and (q.get("mag") or 0) >= self.quake_min and now - q["at"] < 3600000:
                out.append(f"▲ [지진] {q['loc']} 규모 {q.get('mag')}\n{hm(q['at'])} 발생 (기상청 통보). 재난문자 발송 여부와 피해 제보를 확인하세요.")

        for t in hz.get("typhoons", []):
            k = (t.get("no"), t.get("name"))
            if k in self._typh:
                continue
            self._typh.add(k)
            if not first:
                out.append(f"🌀 [태풍] 제{t.get('no')}호 {t.get('name')} 발표\n{t.get('loc', '')}")

        wf = hz.get("wildfire") or {}
        for m in wf.get("sms", []):
            k = (m["at"], m["regions"])
            if k in self._fire_sms:
                continue
            self._fire_sms.add(k)
            if not first and now - m["at"] < 3600000:
                out.append(f"🔥 [산불 재난문자] {m['regions']} {hm(m['at'])}\n{m['text'][:120]}")
        for n in wf.get("news", []):
            if n["title"] in self._fire_news:
                continue
            self._fire_news.add(n["title"])
            if not first and "속보" in n["title"] and now - n["at"] < 3600000:
                out.append(f"📰 [산불 속보 기사] {n['title']}" + (f" · {n['source']}" if n.get("source") else ""))

        c = st.get("collector") or {}
        if c.get("mode") in ("http", "browser"):
            since = c.get("last_success")
            stalled = bool(since) and now - since > self.stall_sec * 1000
            if stalled and not self._stalled and not first:
                err = f"\n오류: {c['last_error']}" if c.get("last_error") else ""
                out.append(f"⚠️ [제보 수집 중단] {round((now - since) / 60000)}분째 새 제보를 받지 못했습니다.{err}\n제보톡 접속·로그인 상태를 확인하세요.")
            elif self._stalled and not stalled:
                out.append("✅ [제보 수집 복구] 제보를 다시 받고 있습니다.")
            self._stalled = stalled
        return out

    def pack(self, msgs: list[str]) -> list[str]:
        """한 번에 너무 많이 보내지 않는다: 앞에서부터 max_per_scan 건만 따로 보내고 나머지는 한 줄로 알린다."""
        if len(msgs) <= self.max_per_scan:
            return msgs
        return msgs[: self.max_per_scan] + [f"…그 밖에 새 알림 {len(msgs) - self.max_per_scan}건이 더 있습니다. 상황판을 확인하세요."]
