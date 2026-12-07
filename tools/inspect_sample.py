"""저장한 제보톡 응답(JSON)을 분석해 config.yaml 의 list_path / fields 값을 제안한다.

사용법:
  1) 크롬 개발자도구 Network 탭에서 제보 목록 요청을 찾아 Response 내용을 sample.json 으로 저장
  2) python tools/inspect_sample.py sample.json
  3) 출력된 collector.http 블록을 config.yaml 에 붙여 넣고, url/params 를 채운다
"""
import json
import re
import sys

HINTS = {
    "id": ["id", "seq", "no", "reportid", "articleid", "postid", "talkid", "key"],
    "text": ["content", "contents", "text", "message", "msg", "body", "comment", "desc"],
    "posted_at": ["regdate", "createdat", "created", "date", "time", "regdt", "writedate", "timestamp", "ymdt"],
    "region": ["areaname", "region", "regionname", "location", "addr", "address", "area", "locname", "admname"],
    "media": ["images", "image", "photos", "photo", "media", "attachments", "files", "thumbnail", "img"],
}


def find_arrays(obj, path=""):
    """객체 배열이 있는 경로를 모두 찾는다."""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj[:5]):
            yield path, obj
        for i, x in enumerate(obj[:1]):
            yield from find_arrays(x, f"{path}.{i}" if path else str(i))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from find_arrays(v, f"{path}.{k}" if path else k)


def flatten(d, prefix=""):
    out = {}
    for k, v in d.items():
        p = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(flatten(v, p))
        else:
            out[p] = v
    return out


def norm(k):
    return re.sub(r"[^a-z]", "", k.split(".")[-1].lower())


def guess(items):
    flat = [flatten(x) for x in items[:20]]
    keys = {k for f in flat for k in f}
    pick = {}
    for field, hints in HINTS.items():
        best, best_score = None, 0
        for k in keys:
            n = norm(k)
            s = 0
            for i, h in enumerate(hints):
                if n == h:
                    s = max(s, 100 - i)
                elif h in n:
                    s = max(s, 50 - i)
            vals = [f.get(k) for f in flat if f.get(k) not in (None, "")]
            if not vals:
                continue
            if field == "text" and all(isinstance(v, str) for v in vals):
                s += min(30, sum(len(v) for v in vals) / len(vals) / 3)  # 긴 문자열일수록 본문일 가능성
            if field == "media" and not any(isinstance(v, (list, str)) for v in vals):
                s = 0
            if field == "id" and len(set(map(str, vals))) < len(vals):
                s -= 40  # ID는 겹치지 않아야 함
            if s > best_score:
                best, best_score = k, s
        if best:
            pick[field] = best
    # 첨부 원소 안의 주소 필드
    media_url = ""
    if "media" in pick:
        for f in flat:
            v = f.get(pick["media"])
            if isinstance(v, list) and v and isinstance(v[0], dict):
                for k, val in flatten(v[0]).items():
                    if isinstance(val, str) and val.startswith("http"):
                        media_url = k
                        break
                break
    return pick, media_url


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    arrays = sorted(find_arrays(data), key=lambda x: -len(x[1]))
    if not arrays:
        print("객체 배열을 찾지 못했습니다. 제보 목록 요청의 응답이 맞는지 확인하세요.")
        sys.exit(2)
    print("■ 찾은 배열 후보 (항목 수 많은 순)")
    for p, arr in arrays[:5]:
        print(f"  - '{p or '(최상위)'}' : {len(arr)}건, 필드 {list(arr[0].keys())[:10]}")
    path, items = arrays[0]
    pick, media_url = guess(items)
    print("\n■ 첫 번째 항목 예시")
    print(json.dumps(items[0], ensure_ascii=False, indent=2)[:1500])
    print("\n■ config.yaml 에 넣을 값 (반드시 눈으로 확인하세요)\n")
    print("collector:\n  http:")
    print(f"    list_path: \"{path}\"")
    print("    fields:")
    for f in ("id", "text", "posted_at", "region", "media"):
        print(f"      {f}: {pick.get(f, '')}" + ("" if f in pick else "        # 찾지 못함: 직접 지정"))
    print(f"      media_url: {media_url}")
    missing = [f for f in ("id", "text", "posted_at", "region") if f not in pick]
    if missing:
        print(f"\n※ {', '.join(missing)} 필드를 자동으로 찾지 못했습니다. 위 예시에서 해당 값을 찾아 직접 적으세요.")
    if "region" not in pick:
        print("※ 응답에 지역 필드가 없다면 요청 파라미터의 지역 코드로 구분하는 방식일 수 있습니다 (region_param 사용).")


if __name__ == "__main__":
    main()
