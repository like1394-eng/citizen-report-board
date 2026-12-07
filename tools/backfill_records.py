r"""통계 보고서용 기록을 지난 날짜까지 소급해서 채운다 (서버가 켜져 있어도 된다).

    py -3.12 tools\backfill_records.py                       # 이번 달 1일부터 특보·재난문자
    py -3.12 tools\backfill_records.py --since 2026-11-01    # 날짜 지정
    py -3.12 tools\backfill_records.py --what warn           # 특보만 (warn / sms)
    py -3.12 tools\backfill_records.py --max-calls 60        # 재난문자 호출 수 상한 (기본 100)
    py -3.12 tools\backfill_records.py --status              # 지금 쌓인 기록만 보기

서버가 평소에 쌓는 기록(app/records.py)과 같은 표에 넣고, 이미 있는 것은 건너뛴다.
  - 특보: 기상청 특보코드조회를 7일씩 나눠 받는다. 기상청이 오래된 기간을 주지 않으면 그 구간은 '못 받음'으로 알려 준다.
  - 재난문자: 재난안전데이터 플랫폼은 하루 1,000회 한도가 있다(서버와 같은 키를 쓰면 한도를 나눠 쓴다).
    문자 100건이 1회 호출이라 11월 한 달이 보통 수십 회다. --max-calls 를 넘기면 거기서 멈추고, 다시 실행하면 이어서 채운다.
키는 서버와 같은 환경변수(KMA_API_KEY, SAFETYDATA_KEY)에서 읽는다.
"""
import argparse
import sys
import time
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import load_config  # noqa: E402
from app.db import DB  # noqa: E402
from app.external import KST, _find, _http_json, parse_sms  # noqa: E402
from app.official import fetch_kma_items  # noqa: E402
from app.records import sms_rows, warn_rows  # noqa: E402


def backfill_warn(db: DB, cfg: dict, since: date, today: date, chunk: int = 7) -> None:
    kma = (cfg.get("official") or {}).get("kma", {})
    d = since
    total = 0
    while d <= today:
        e = min(d + timedelta(days=chunk - 1), today)
        try:
            items = fetch_kma_items(kma, d, e)
        except NotImplementedError as err:
            print(f"  특보: {err}")
            return
        except Exception as err:
            print(f"  특보 {d}~{e}: 못 받음 ({type(err).__name__}: {err})")
        else:
            n = db.log_warnings(warn_rows(items, time.time() * 1000, "backfill"))
            total += n
            print(f"  특보 {d}~{e}: 받은 {len(items)}줄, 새로 넣은 {n}줄")
        d = e + timedelta(days=1)
    print(f"  특보 새로 넣은 합계 {total}줄")


def backfill_sms(db: DB, cfg: dict, since: date, max_calls: int) -> None:
    import os
    sc = ((cfg.get("external_check") or {}).get("sms") or {})
    key = os.environ.get(sc.get("api_key_env", "SAFETYDATA_KEY"), "")
    if not key:
        print("  재난문자: 환경변수 SAFETYDATA_KEY 가 없습니다")
        return
    key = urllib.parse.unquote(key)
    url = sc.get("url", "https://www.safetydata.go.kr/V2/api/DSSP-IF-00247")
    per, page, calls, total, got_all = 100, 1, 0, 0, 0
    pages, last_at = None, None
    while calls < max_calls and (pages is None or page <= pages):
        q = {"serviceKey": key, "returnType": "json", "numOfRows": per, "pageNo": page, "crtDt": since.strftime("%Y%m%d")}
        try:
            body = _http_json(url + "?" + urllib.parse.urlencode(q), timeout=30)
        except Exception as err:
            print(f"  재난문자 {page}쪽: 못 받음 ({type(err).__name__}: {err})")
            break
        calls += 1
        rows = parse_sms(body)
        if pages is None:
            try:
                tc = int(_find(body, ("totalCount", "TOTAL_COUNT")) or 0)
            except (TypeError, ValueError):
                tc = 0
            if not rows:
                code = _find(body, ("resultCode", "RESULT_CODE", "errorCode", "code"))
                msg = _find(body, ("resultMsg", "RESULT_MSG", "errorMessage", "message", "msg"))
                print(f"  재난문자: 문자 없음 (응답 {code}: {msg})")
                break
            pages = -(-tc // per) if tc else 9999
            print(f"  재난문자: {since} 이후 전체 {tc}건, {pages}쪽 (이번 실행 호출 상한 {max_calls}회)")
        if not rows:
            break
        got_all += len(rows)
        total += db.log_sms(sms_rows(rows, time.time() * 1000, "backfill"))
        last_at = max([last_at or 0] + [r["at"] for r in rows])
        page += 1
    print(f"  재난문자: 호출 {calls}회, 받은 {got_all}건, 새로 넣은 {total}건")
    if pages and page <= pages and last_at:          # 문자는 오래된 것부터 온다: 받은 마지막 날짜부터 다시 시작하면 이어진다
        d = datetime.fromtimestamp(last_at / 1000, KST).date()
        print(f"  ※ 호출 상한에 걸려 멈췄습니다. 이어서 받으려면: --what sms --since {d}")


def show_status(db: DB) -> None:
    names = {"warn_log": "특보 발표·해제", "sms_log": "재난문자", "hazard_log": "지진·태풍·산사태", "obs_daily": "관측 일 최댓값", "uptime": "가동 구간"}
    fmt = lambda ms: datetime.fromtimestamp(ms / 1000, KST).strftime("%Y-%m-%d %H:%M") if ms else "-"
    print("지금 쌓인 기록:")
    for t, r in db.record_counts().items():
        print(f"  {names[t]:<14} {r['n']:>7}건   {fmt(r['first'])} ~ {fmt(r['last'])}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    today = datetime.now(KST).date()
    ap.add_argument("--since", default=today.replace(day=1).isoformat())
    ap.add_argument("--what", default="warn,sms")
    ap.add_argument("--max-calls", type=int, default=100)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--db", default=None)
    a = ap.parse_args()
    cfg = load_config()
    db = DB(a.db or cfg["database"])
    if not a.status:
        since = date.fromisoformat(a.since)
        what = {w.strip() for w in a.what.split(",")}
        print(f"{since} 부터 소급합니다 ({', '.join(sorted(what))})")
        if "warn" in what:
            backfill_warn(db, cfg, since, today)
        if "sms" in what:
            backfill_sms(db, cfg, since, a.max_calls)
    show_status(db)


if __name__ == "__main__":
    main()
