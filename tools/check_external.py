"""사건 알림 외부 확인(긴급재난문자·뉴스 검색)이 실제로 되는지 점검한다. 키는 환경변수로만 읽고 화면·파일에 남기지 않는다.

    python tools/check_external.py            # 둘 다 점검
    python tools/check_external.py sms        # 긴급재난문자만
    python tools/check_external.py news       # 뉴스 검색만

받은 응답은 data/external_sample_sms.json, data/external_sample_news.json 으로 저장된다(키는 들어 있지 않다).
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import yaml  # noqa: E402

from app import external as ex  # noqa: E402


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")).get("external_check", {})
    if which in ("all", "sms"):
        print("== 긴급재난문자 (재난안전데이터 공유플랫폼)")
        try:
            since = datetime.now() - timedelta(days=1)
            msgs = ex.fetch_sms(cfg.get("sms", {}), "서울특별시", since)
            print(f"서울특별시 어제부터 {len(msgs)}건")
            for m in sorted(msgs, key=lambda m: -m["at"])[:5]:
                print(" ", datetime.fromtimestamp(m["at"] / 1000).strftime("%m-%d %H:%M"), m["kind"], m["step"], "|", m["regions"][:40], "|", m["text"][:50])
            (ROOT / "data").mkdir(exist_ok=True)
            (ROOT / "data" / "external_sample_sms.json").write_text(json.dumps(msgs[:30], ensure_ascii=False, indent=1), encoding="utf-8")
            if msgs:
                print("최신순으로 오는지:", "예" if msgs[0]["at"] >= msgs[-1]["at"] else "아니오(오래된 것부터)")
        except NotImplementedError as e:
            print("건너뜀:", e)
        except Exception as e:
            print("실패:", type(e).__name__, e)
    if which in ("all", "news"):
        print("== 뉴스 검색 (네이버)")
        try:
            items = ex.fetch_news(cfg.get("news", {}), "서울 화재")
            print(f"'서울 화재' {len(items)}건")
            for i in items[:5]:
                print(" ", datetime.fromtimestamp(i["at"] / 1000).strftime("%m-%d %H:%M"), i["title"][:60])
            (ROOT / "data").mkdir(exist_ok=True)
            (ROOT / "data" / "external_sample_news.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        except NotImplementedError as e:
            print("건너뜀:", e)
        except Exception as e:
            print("실패:", type(e).__name__, e)


if __name__ == "__main__":
    main()
