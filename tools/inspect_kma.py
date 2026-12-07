"""기상청 특보 API 실제 응답을 저장해 보여 준다. 키는 환경변수 KMA_API_KEY 로만 읽고 파일·화면에 남기지 않는다.

    python tools/inspect_kma.py                          # config.yaml 의 official.kma 설정으로 호출
    python tools/inspect_kma.py getPwnStatus             # 같은 서비스의 다른 기능(오퍼레이션) 이름으로 호출

응답은 kma_response_<기능>.json 으로 저장된다(키는 들어 있지 않다). 이 파일 내용을 알려 주면
app/official.py 의 _parse_kma() 를 그 형식에 맞춰 완성할 수 있다.
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def main():
    key = os.environ.get("KMA_API_KEY")
    if not key:
        sys.exit("환경변수 KMA_API_KEY 가 없습니다. 공공데이터포털에서 받은 인증키를 먼저 설정하세요.")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")).get("official", {}).get("kma", {})
    url = cfg.get("url", "https://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnList")
    if len(sys.argv) > 1:
        url = url.rsplit("/", 1)[0] + "/" + sys.argv[1]
    from datetime import datetime, timedelta
    today = datetime.now()
    params = {"pageNo": 1, "numOfRows": 20, "fromTmFc": (today - timedelta(days=3)).strftime("%Y%m%d"),
              "toTmFc": today.strftime("%Y%m%d"), **(cfg.get("params") or {}),
              "serviceKey": urllib.parse.unquote(key), "dataType": "JSON"}
    shown = url + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if k != "serviceKey"})
    print("요청:", shown, "(serviceKey 생략)")
    try:
        with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=20) as r:
            raw = r.read().decode("utf-8")
    except Exception as e:
        sys.exit(f"호출 실패: {type(e).__name__}: {e}")
    out = ROOT / f"kma_response_{url.rsplit('/', 1)[1]}.json"
    try:
        out.write_text(json.dumps(json.loads(raw), ensure_ascii=False, indent=2), encoding="utf-8")
    except json.JSONDecodeError:
        out = out.with_suffix(".txt")
        out.write_text(raw, encoding="utf-8")
    print("저장:", out)
    print(raw[:1500])


if __name__ == "__main__":
    main()
