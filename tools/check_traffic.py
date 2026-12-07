r"""도로 돌발상황 API(국토교통부 돌발상황정보)가 되는지, 그리고 사건 알림과 어떻게 이어지는지 사건 없이 시험한다.

    py -3.12 tools\check_traffic.py

1) 실제 호출: 키·이용 승인이 되어 있는지, 돌발상황이 몇 건 오는지 보여 준다 (서버가 꺼져 있어도 된다. 키는 환경변수에서만 읽고 출력하지 않는다)
2) 가상 사건: 지금 실제로 올라와 있는 돌발상황 한 건을 골라 그 부근에서 사건(가짜)이 생겼다고 치고, 사건 카드에 어떤 도로 정보가 붙는지 재연한다
   (가짜 사건은 어디에도 저장하지 않는다. 서버·DB 는 건드리지 않는다)
종료 코드: 0 정상, 1 호출 실패.
"""
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import external  # noqa: E402
from app.config import load_config  # noqa: E402

cfg = load_config()["external_check"]["traffic"]
env = cfg.get("api_key_env", "SAFETYDATA_KEY")
if not os.environ.get(env):
    print(f"환경변수 {env} 가 없습니다. 키를 설정한 창에서 실행하세요 (ops\\set_key.ps1).")
    sys.exit(1)

print("1) 실제 호출")
t0 = time.time()
try:
    ev = external.fetch_traffic(cfg)
except Exception as e:
    print(f"  호출 실패: {type(e).__name__}: {str(e)[:200]}")
    if "접근거부" in str(e):
        print("  → 재난안전데이터 공유플랫폼에서 '돌발상황정보' 이용신청·승인이 필요합니다 (자료마다 키가 따로 발급됩니다).")
    sys.exit(1)
print(f"  성공: 돌발상황 {len(ev)}건 ({time.time() - t0:.1f}초)")
print("  종류별:", dict(Counter(e["type"] for e in ev)))
usable = [e for e in ev if e["type"] not in external.TRAFFIC_SKIP_TYPES and e["sub"] not in external.TRAFFIC_SKIP_SUBS]
print(f"  사건 확인에 쓰는 것(공사·행사 제외): {len(usable)}건")

print("\n2) 가상 사건 재연")
now = time.time() * 1000
sample = None
for itype, words in external.TRAFFIC_WORDS.items():     # 사건 유형별로, 지금 실제로 있는 돌발상황이 하나라도 있으면 그걸로 재연
    for e in usable:
        if e["at"] is not None and (e["end"] is None or e["end"] >= now) and any(w in e["type"] + e["sub"] + e["text"] for w in words):
            sample = (itype, e)
            break
    if sample:
        break
if not sample:
    print("  지금은 '사고·화재·붕괴' 같은 사건과 이어 볼 만한 돌발상황이 올라와 있지 않습니다. 잠시 뒤 다시 실행해 보세요.")
    sys.exit(0)
itype, e = sample
inc = {"type": itype, "lat": e["lat"] + 0.02, "lon": e["lon"] + 0.02, "first_at": e["at"] + 30 * 60000}     # 돌발상황이 올라온 30분 뒤, 약 3km 떨어진 곳에서 제보가 시작된 가짜 사건
print(f"  가짜 사건: {itype} (위치는 실제 돌발상황에서 약 3km 떨어진 곳, 돌발상황이 올라온 30분 뒤부터 제보 시작)")
print(f"  근거가 되는 실제 돌발상황: {e['type']}/{e['sub']} · {e['road']} {e['dir']} · {e['text'][:50]}")
res = external.traffic_matches(inc, ev, now, float(cfg.get("radius_km", 20)))
if res:
    print(f"  → 사건 카드에 붙는 도로 정보 {len(res)}건:")
    for m in res:
        print(f"     · {m['road']} · {m['type']}/{m['sub']} · {m['km']}km · {m['text'][:50]}")
    print("  결과: 정상 (사건 위치 부근의 같은 종류 도로 돌발상황이 사건 카드에 '도로 정보'로 표시됩니다)")
else:
    print("  → 붙는 정보 없음 (재연 실패: 확인 필요)")
    sys.exit(1)
far = dict(inc, lat=inc["lat"] + 3.0)      # 먼 곳의 사건이라면 붙지 않아야 한다
print("  대조: 같은 사건이 300km 떨어진 곳이면 →", "붙지 않음(정상)" if not external.traffic_matches(far, ev, now, float(cfg.get("radius_km", 20))) else "붙음(이상)")
