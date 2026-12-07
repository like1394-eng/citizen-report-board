r"""지금 켜져 있는 서버가 외부 API 를 정상적으로 쓰고 있는지 한 번에 점검한다 (읽기 전용, 서버를 건드리지 않는다).

    py -3.12 tools\check_apis.py [주소]        기본 주소: http://localhost:8080

서버가 스스로 기록해 둔 '마지막 성공 시각·오류'를 읽어서 표로 보여 준다. 키 값은 읽지도 출력하지도 않는다.
  정상      가장 최근 호출이 성공했고, 기대한 주기 안에 있다
  오래됨    성공은 했지만 기대한 주기보다 오래 지났다 (서버가 멈췄거나 호출이 막혔을 수 있다)
  오류      마지막 호출이 실패했다 (이유를 함께 보인다)
  대기      아직 한 번도 호출하지 않았다 (사건·도로 정보처럼 필요할 때만 확인하는 항목은 정상일 수 있다)
  꺼짐      설정에서 사용하지 않는다
끝나면 문제가 있는 항목 수를 종료 코드로 돌려준다 (0 = 모두 정상).
"""
import json
import sys
import time
import urllib.request

base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")


def get(path):
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8-sig"))


try:
    st = get("/api/state")
    wx = get("/api/weather")
except Exception as e:
    print(f"서버에 연결하지 못했습니다 ({base}): {type(e).__name__}: {e}")
    print("서버가 켜져 있는지, 주소가 맞는지 확인하세요.")
    sys.exit(2)

now = time.time() * 1000
rows = []   # (이름, 판정, 설명)
bad = 0


def ago(ms):
    if not ms:
        return "기록 없음"
    m = (now - ms) / 60000
    return f"{m:.0f}분 전" if m < 120 else f"{m / 60:.1f}시간 전"


def judge(name, ok, last_ok, err, max_min, enabled=True, note=""):
    global bad
    if not enabled:
        rows.append((name, "꺼짐", note))
        return
    if err or ok is False:
        rows.append((name, "오류", f"{err or '실패'} (마지막 성공 {ago(last_ok)})"))
        bad += 1
    elif not last_ok:
        rows.append((name, "대기", note or "아직 호출한 기록이 없습니다"))
    elif (now - last_ok) / 60000 > max_min:
        rows.append((name, "오래됨", f"마지막 성공 {ago(last_ok)} (기대 주기 {max_min}분 이내)"))
        bad += 1
    else:
        rows.append((name, "정상", f"마지막 성공 {ago(last_ok)}"))


c = st.get("collector") or {}
judge("제보톡 수집", None if c.get("last_error") is None else False, c.get("last_success"), c.get("last_error"), 5,
      enabled=c.get("mode") not in (None, "off"), note=f"방식 {c.get('mode')}")
o = st.get("official_status") or {}
judge("기상청 특보(공공데이터포털)", o.get("ok"), o.get("last_success"), o.get("last_error"), 20, enabled=o.get("source") == "kma")
if o.get("source") == "kma":
    h = o.get("hub_ok")
    rows.append(("기상청 API허브(해제 예고·예비특보)", "정상" if h else ("오류" if h is False else "대기"),
                 "" if h else (o.get("hub_error") or "아직 호출 전")))
    bad += 1 if h is False else 0
for k, label in (("radar", "레이더"), ("aws", "AWS 강수·기온")):
    s = (wx.get("status") or {}).get(k) or {}
    judge(label + "(API허브)", s.get("ok"), s.get("fetched_at"), s.get("error"), 20, enabled=wx.get("enabled", False))
for k, label in (("sms", "긴급재난문자"), ("news", "뉴스 검색"), ("traffic", "도로 돌발상황")):
    s = (st.get("external_status") or {}).get(k) or {}
    note = "사건이 생기기 전에는 호출하지 않아 대기일 수 있습니다"
    if s.get("nokey"):
        rows.append((label, "오류", "키가 없습니다"))
        bad += 1
    else:
        judge(label, s.get("ok"), s.get("last_success"), s.get("last_error"), 24 * 60, enabled=s.get("enabled", False), note=note)
hz = (st.get("hazards") or {}).get("status") or {}
for k, label in (("typhoon", "태풍"), ("quake", "지진"), ("landslide", "산사태 예보"), ("snow", "적설"), ("wildfire", "산불 감시")):
    s = hz.get(k)
    if s is None:
        continue
    if s.get("nokey"):
        rows.append((label, "오류", "키가 없습니다"))
        bad += 1
    else:
        judge(label, s.get("ok"), s.get("last_success"), s.get("last_error"), 30, enabled=s.get("enabled", False))
a = st.get("analyzer") or {}
ready = a.get("external_ready")
err = a.get("last_error") if a.get("last_error_at") and (now - a["last_error_at"]) < 30 * 60000 else None
if a.get("mode") in ("external", "hybrid"):
    if not ready:
        rows.append(("AI 판독(Claude)", "오류", "AI 키가 없거나 연결되지 않았습니다 (규칙 판독으로만 동작 중)"))
        bad += 1
    elif err:
        rows.append(("AI 판독(Claude)", "오류", "최근 30분 안에 AI 호출 실패: " + str(err)[:80]))
        bad += 1
    else:
        t = a.get("tokens") or {}
        rows.append(("AI 판독(Claude)", "정상", f"키 확인됨 · 서버를 켠 뒤 AI 판독 {a.get('external', 0)}건 · 오류 {a.get('errors', 0)}건 · 토큰 입력 {t.get('input', 0):,} / 출력 {t.get('output', 0):,}"))
else:
    rows.append(("AI 판독(Claude)", "꺼짐", f"판독 방식: {a.get('mode')}"))

w = max(len(r[0]) for r in rows)
print(f"점검 대상: {base}  ({time.strftime('%Y-%m-%d %H:%M:%S')})\n")
for name, verdict, desc in rows:
    print(f"  [{verdict}] {name.ljust(w)}  {desc}")
# 지금 발효 중인 특보를 종류별로 (0건인 종류도 보여, 황사처럼 '받고는 있는데 지금은 없는' 경우와 '안 받고 있는' 경우를 구분한다)
if o.get("source") == "kma" and o.get("ok") is not False:
    kinds = ["호우", "강풍", "태풍", "대설", "폭염", "한파", "건조", "풍랑", "황사", "폭풍해일", "지진해일"]
    det, pre = st.get("official_detail") or [], st.get("official_prelim") or []
    cnt = {k: sum(1 for d in det if d.get("kind") == k) for k in kinds}
    other = len(det) - sum(cnt.values())
    line = " · ".join(f"{k} {n}" for k, n in cnt.items()) + (f" · 기타 {other}" if other else "")
    print(f"\n지금 발효 중인 특보 (구역 건수, 합계 {len(det)}건): {line}")
    if pre or o.get("hub_ok"):
        pk = {}
        for x in pre:
            pk[x.get("kind")] = pk.get(x.get("kind"), 0) + 1
        print(f"예비특보 (아직 발효 전, 합계 {len(pre)}건): " + (" · ".join(f"{k} {n}" for k, n in pk.items()) or "없음"))
print(f"\n문제 {bad}건" if bad else "\n모두 정상입니다.")
sys.exit(1 if bad else 0)
