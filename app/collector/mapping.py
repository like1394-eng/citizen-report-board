"""응답 JSON → 표준 제보 변환. 필드 위치는 config.yaml 의 collector.http.fields 로 정한다."""
import re
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
VIDEO_EXT = (".mp4", ".mov", ".m3u8", ".webm", ".avi")


def dig(obj, path: str):
    """'result.list' 또는 'data.items.0' 같은 점 경로로 값을 꺼낸다."""
    if not path:
        return obj
    cur = obj
    for key in path.split("."):
        if cur is None:
            return None
        if isinstance(cur, list):
            try:
                cur = cur[int(key)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(key)
        else:
            return None
    return cur


def parse_time(v) -> float:
    """epoch 초/밀리초, ISO 문자열, 'YYYY.MM.DD HH:MM' 등을 epoch ms 로. 시간대 표기가 없으면 KST."""
    now = time.time() * 1000
    if v is None or v == "":
        return now
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
        n = float(v)
        return n if n > 1e12 else n * 1000
    s = str(v).strip()
    m = re.match(r"(\d+)\s*(분|시간|초)\s*전", s)  # "5분 전" 같은 상대 표기
    if m:
        n = int(m.group(1)); unit = m.group(2)
        return now - n * {"초": 1000, "분": 60000, "시간": 3600000}[unit]
    s2 = s.replace(".", "-").replace("/", "-").replace("T", " ").rstrip("Z")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s2[:26].rstrip("-"), fmt)
            tz = timezone.utc if s.endswith("Z") else KST
            return dt.replace(tzinfo=tz).timestamp() * 1000
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s).timestamp() * 1000
    except ValueError:
        return now


def to_report(item: dict, fields: dict) -> dict | None:
    sid = dig(item, fields.get("id", "id"))
    if sid is None:
        return None
    media_raw = dig(item, fields.get("media", "")) if fields.get("media") else None
    media = []
    if isinstance(media_raw, str):
        media_raw = [media_raw]
    for m in media_raw or []:
        url = m if isinstance(m, str) else dig(m, fields.get("media_url", "url"))
        if not url:
            continue
        kind = (dig(m, fields.get("media_type", "type")) if isinstance(m, dict) and fields.get("media_type") else "") or ""
        is_video = "video" in str(kind).lower() or "mov" in str(kind).lower() or str(url).lower().split("?")[0].endswith(VIDEO_EXT)
        item_m = {"url": str(url), "kind": "video" if is_video else "image"}
        if is_video and isinstance(m, dict):
            # 제보톡이 영상에 대해 대표 사진 주소만 주는 경우가 있어, 실제 영상 주소가 어디 있는지 확인할 수 있게 원래 첨부 정보를 남긴다
            item_m["raw"] = {k: v for k, v in m.items() if isinstance(v, (str, int, float, bool)) or v is None}
            item_m["raw"]["commentNo"] = str(sid)       # 영상 재생 주소를 제보톡에 물을 때 필요 (제보 번호 + 첨부 번호)
        media.append(item_m)
    rep = {
        "source_id": str(sid),
        "region_raw": str(dig(item, fields.get("region", "region")) or ""),
        "text": str(dig(item, fields.get("text", "text")) or ""),
        "posted_at": parse_time(dig(item, fields.get("posted_at", "posted_at"))),
        "media": media,
    }
    if fields.get("author"):  # 작성자 식별 코드 (저장 전에 service 에서 되돌릴 수 없는 값으로 바꾼다)
        rep["author_raw"] = dig(item, fields["author"])
    return rep
